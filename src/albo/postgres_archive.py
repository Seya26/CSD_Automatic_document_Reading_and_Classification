"""Export local pipeline PDFs and extracted records to the municipal archive."""
from __future__ import annotations

import hashlib
import json
import os
from getpass import getpass
from sqlite3 import Row
from typing import TYPE_CHECKING

from .config import get_settings, resolve_raw_pdf
from .db import Database
from .values import canonical_municipality, norm_municipality, parse_date

if TYPE_CHECKING:
    from psycopg import Connection
    from psycopg.rows import TupleRow


TYPES = {
    "DELIBERATION": ("delibera", "delibere"),
    "DETERMINATION": ("determinazione", "determinazioni"),
    "ORDINANCE": ("ordinanza", "ordinanze"),
    "OTHER": ("Altro", "altro"),
}


def store_original(conn: Connection[TupleRow], doc: Row) -> tuple[int, bool]:
    existing = conn.execute(
        "SELECT id, nome_originale FROM file_originali WHERE sha256=%s", (bytes.fromhex(doc["sha256"]),)
    ).fetchone()
    name = doc["original_name"]
    if name and name.lower().endswith(".p7m"):
        name = name[:-4]
        if not name.lower().endswith(".pdf"):
            name += ".pdf"
    fallback = f"{doc['doc_id']}.pdf"
    if existing:
        if name and existing[1] == fallback:
            conn.execute("UPDATE file_originali SET nome_originale=%s WHERE id=%s AND nome_originale=%s",
                         (name, existing[0], fallback))
        return existing[0], True

    path = resolve_raw_pdf(doc["raw_path"], get_settings().raw_dir)
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != doc["sha256"]:
        raise ValueError("Il PDF locale differisce da quello acquisito")
    acquired = conn.execute(
        "SELECT file_id, gia_presente FROM acquisisci_file(%s,%s,%s)",
        (data, name or path.name, "application/pdf"),
    ).fetchone()
    if acquired is None:
        raise RuntimeError("acquisisci_file non ha restituito il file acquisito")
    return acquired[0], acquired[1]


def store_signed_envelopes(conn, db: Database, doc_id: str, file_id: int) -> int:
    envelopes = db.q(
        "SELECT original_name, content FROM signed_envelopes WHERE doc_id=?",
        (doc_id,),
    )
    for envelope in envelopes:
        conn.execute(
            "INSERT INTO buste_firmate(file_pdf_id, nome_originale, contenuto) VALUES (%s,%s,%s)"
            " ON CONFLICT(sha256) DO NOTHING",
            (file_id, envelope["original_name"], envelope["content"]),
        )
    return len(envelopes)


def _publish_other(conn, file_id, linked, ente, data_atto, oggetto, sottocategoria):
    if linked is None:
        document_id = conn.execute(
            "INSERT INTO documenti(categoria, ente, data_atto, oggetto) "
            "VALUES ('Altro', %s, %s, %s) RETURNING id", (ente, data_atto, oggetto)
        ).fetchone()[0]
        conn.execute("INSERT INTO altro(documento_id, sottocategoria) VALUES (%s, %s)",
                     (document_id, sottocategoria))
        conn.execute("UPDATE file_originali SET documento_id=%s WHERE id=%s", (document_id, file_id))
        return f"scheda archiviata, documento {document_id}"

    previous = conn.execute(
        "SELECT d.ente, d.oggetto, to_char(d.data_atto,'YYYY-MM-DD'), a.sottocategoria "
        "FROM documenti d JOIN altro a ON a.documento_id=d.id "
        "WHERE d.id=%s AND d.categoria='Altro' FOR UPDATE OF a", (linked,)
    ).fetchone()
    if previous is None:
        return "conflitto con la scheda archiviata"
    old_ente, old_subject, old_date, old_subcategory = previous
    comparable = ((norm_municipality(old_ente), norm_municipality(ente)),
                  (old_subject, oggetto), (old_date, data_atto),
                  (old_subcategory, sottocategoria))
    if any(old and new and old != new for old, new in comparable):
        return "conflitto con la scheda archiviata"

    parent = (ente or old_ente, oggetto or old_subject, data_atto or old_date)
    if parent != previous[:3]:
        conn.execute("UPDATE documenti SET ente=%s, oggetto=%s, data_atto=%s WHERE id=%s",
                     (*parent, linked))
    if old_subcategory is None and sottocategoria:
        conn.execute("UPDATE altro SET sottocategoria=%s WHERE documento_id=%s", (sottocategoria, linked))
    return "già archiviato"


def publish(conn, file_id, prediction, explicit_municipality=None):
    record = json.loads(prediction["record_json"])
    if record["doc_type"] not in TYPES:
        return "categoria fuori archivio"
    category, table = TYPES[record["doc_type"]]
    required = ("municipality", "number", "date", "subject")
    fields = [record[key]["value"] for key in required]
    fields[0] = canonical_municipality(explicit_municipality or fields[0])
    fields[2] = parse_date(fields[2])
    missing = [key for key, value in zip(required, fields) if not value]
    if missing and category != "Altro":
        return "campi obbligatori mancanti o illeggibili: " + ", ".join(missing)

    # Serialize the candidate lookup and insertion across simultaneous exports.
    conn.execute("LOCK TABLE documenti IN SHARE ROW EXCLUSIVE MODE")
    linked = conn.execute(
        "SELECT documento_id FROM file_originali WHERE id=%s FOR NO KEY UPDATE", (file_id,)
    ).fetchone()[0]
    if category == "Altro":
        subcategory = record.get("sottocategoria", {}).get("value")
        return _publish_other(conn, file_id, linked, fields[0], fields[2], fields[3], subcategory)
    # The act number belongs to the category-specific detail table.
    number_column, detail_columns = {
        "ordinanza": ("numero_ordinanza", ("organo_emittente", "valida_dal", "valida_al", "prescrizioni",
                                         "firmatario", "responsabile_procedimento")),
        "delibera": ("numero_delibera", ("classifica", "organo_deliberante", "esito_votazione")),
        "determinazione": ("numero_determinazione", ("ufficio_responsabile", "firmatario")),
    }[category]
    # SQL identifiers are exclusively fixed constants above, not model input.
    selected = ", ".join(
        f"to_char(b.{key},'YYYY-MM-DD')" if key in ("valida_dal", "valida_al") else f"b.{key}"
        for key in detail_columns
    )
    lookup = f"""
        SELECT d.id, d.categoria, d.ente, b.{number_column} AS numero,
               to_char(d.data_atto,'YYYY-MM-DD') AS data, d.oggetto,
               {selected}
        FROM documenti d JOIN {table} b ON b.documento_id=d.id
    """
    detail_values = {key: record.get(key, {}).get("value") for key in detail_columns}
    if category == "ordinanza":
        for key in ("valida_dal", "valida_al"):
            if detail_values[key]:
                detail_values[key] = parse_date(detail_values[key])
                if detail_values[key] is None:
                    return "data di validita non valida"
        start, end = detail_values["valida_dal"], detail_values["valida_al"]
        if start and end and start > end:
            return "intervallo di validita non valido"
    details = tuple(detail_values.values())
    children = []
    child_table = child_columns = None
    if category == "ordinanza":
        child_table, child_columns = "ordinanze_luoghi", "luogo_interessato"
        children = [(line.strip(),) for line in (record.get("luoghi", {}).get("value") or "").splitlines()
                    if line.strip()]
    elif category == "delibera":
        child_table, child_columns = "delibere_firmatari", "nome, ruolo"
        for line in (record.get("firmatari", {}).get("value") or "").splitlines():
            if line.strip():
                name, _, role = line.partition("|")
                if not name.strip():
                    return "nome del firmatario mancante"
                children.append((name.strip(), role.strip() or None))

    def store_children(document_id):
        for row in children:
            params = ", ".join(["%s"] * (1 + len(row)))
            conn.execute(f"INSERT INTO {child_table}(documento_id, {child_columns}) VALUES ({params}) "
                         "ON CONFLICT DO NOTHING", (document_id, *row))

    if linked is not None:
        previous = conn.execute(lookup + " WHERE d.id=%s", (linked,)).fetchone()
        if (previous is None or previous[1] != category
                or norm_municipality(previous[2]) != norm_municipality(fields[0])
                or previous[3:6] != tuple(fields[1:])):
            return "conflitto con la scheda archiviata"
        if any(old is not None and new is not None and old != new
               for old, new in zip(previous[6:], details)):
            return "conflitto con la scheda archiviata"
        if children:
            existing = conn.execute(f"SELECT {child_columns} FROM {child_table} WHERE documento_id=%s",
                                    (linked,)).fetchall()
            if existing and not set(existing).issubset(children):
                return "conflitto con la scheda archiviata"
        if previous[2] != fields[0]:
            conn.execute("UPDATE documenti SET ente=%s WHERE id=%s", (fields[0], linked))
        if any(old is None and new is not None for old, new in zip(previous[6:], details)):
            assignments = ", ".join(f"{key}=coalesce({key},%s)" for key in detail_columns)
            conn.execute(f"UPDATE {table} SET {assignments} WHERE documento_id=%s", (*details, linked))
        store_children(linked)
        return "già archiviato"

    candidates = [
        row for row in conn.execute(
            "SELECT id, ente FROM (" + lookup + ") AS atti WHERE categoria=%s"
            " AND numero=%s AND data=%s ORDER BY id",
            (category, *fields[1:3]),
        ).fetchall()
        if norm_municipality(row[1]) == norm_municipality(fields[0])
    ]
    if candidates:
        ids = ", ".join(str(row[0]) for row in candidates)
        return f"possibile copia, verificare il collegamento con documento {ids}"

    ente, act_number, data_atto, oggetto = fields
    document_id = conn.execute(
        "INSERT INTO documenti(categoria,ente,data_atto,oggetto)"
        " VALUES (%s,%s,%s,%s) RETURNING id",
        (category, ente, data_atto, oggetto),
    ).fetchone()[0]
    columns = ", ".join(("documento_id", number_column, *detail_columns))
    placeholders = ", ".join(["%s"] * (2 + len(details)))
    conn.execute(f"INSERT INTO {table}({columns}) VALUES ({placeholders})", (document_id, act_number, *details))
    store_children(document_id)
    conn.execute("UPDATE file_originali SET documento_id=%s WHERE id=%s", (document_id, file_id))
    return f"scheda archiviata, documento {document_id}"


def _row_as_dict(cursor, row) -> dict[str, object] | None:
    if row is None:
        return None
    return dict(zip((column.name for column in cursor.description), row))


def _fetch_one_as_dict(conn, query: str, params: tuple = ()) -> dict[str, object] | None:
    cursor = conn.execute(query, params)
    return _row_as_dict(cursor, cursor.fetchone())


def _fetch_all_as_dicts(conn, query: str, params: tuple = ()) -> list[dict[str, object]]:
    cursor = conn.execute(query, params)
    return [dict(zip((column.name for column in cursor.description), row)) for row in cursor.fetchall()]


def _connect(psycopg, dbname, user, host):
    try:
        return psycopg.connect(dbname=dbname, user=user, host=host, autocommit=True)
    except psycopg.OperationalError as exc:
        if not exc.pgconn or not exc.pgconn.needs_password:
            raise
        return psycopg.connect(
            dbname=dbname, user=user, host=host,
            password=getpass("Password PostgreSQL: "), autocommit=True,
        )


def last_file_json() -> dict[str, object]:
    try:
        import psycopg
    except ModuleNotFoundError as exc:
        if exc.name != "psycopg":
            raise
        raise RuntimeError('Installa il driver con python -m pip install -e ".[postgres]"') from exc

    dbname = os.getenv("PGDATABASE", "adrc")
    user = os.getenv("PGUSER", "postgres")
    host = os.getenv("PGHOST", "localhost")
    try:
        with _connect(psycopg, dbname, user, host) as conn:
            conn.execute("SET search_path TO archivio_comunale, pg_catalog")
            file_row = _fetch_one_as_dict(
                conn,
                "SELECT id, encode(sha256, 'hex') AS sha256, nome_originale, mime_type,"
                " acquisito_il, documento_id FROM file_originali ORDER BY id DESC LIMIT 1",
            )
            if file_row is None:
                raise ValueError("Nessun file presente in archivio_comunale.file_originali")

            result: dict[str, object] = {
                "file_originali": file_row,
                "documenti": None,
                "altro": None,
                "ordinanze": None,
                "determinazioni": None,
                "delibere": None,
                "ordinanze_luoghi": [],
                "delibere_firmatari": [],
                "email_allegati": _fetch_all_as_dicts(
                    conn,
                    "SELECT * FROM email_allegati WHERE file_id=%s ORDER BY email_id, posizione",
                    (file_row["id"],),
                ),
                "email": _fetch_all_as_dicts(
                    conn,
                    "SELECT e.* FROM email e WHERE EXISTS "
                    "(SELECT 1 FROM email_allegati ea WHERE ea.email_id=e.id AND ea.file_id=%s) ORDER BY e.id",
                    (file_row["id"],),
                ),
            }
            document_id = file_row["documento_id"]
            if document_id is not None:
                result["documenti"] = _fetch_one_as_dict(
                    conn, "SELECT * FROM documenti WHERE id=%s", (document_id,)
                )
                for _, table in TYPES.values():
                    result[table] = _fetch_one_as_dict(
                        conn, f"SELECT * FROM {table} WHERE documento_id=%s", (document_id,)
                    )
                if result["ordinanze"] is not None:
                    result["ordinanze_luoghi"] = _fetch_all_as_dicts(
                        conn, "SELECT * FROM ordinanze_luoghi WHERE documento_id=%s ORDER BY id",
                        (document_id,),
                    )
                if result["delibere"] is not None:
                    result["delibere_firmatari"] = _fetch_all_as_dicts(
                        conn, "SELECT * FROM delibere_firmatari WHERE documento_id=%s ORDER BY id",
                        (document_id,),
                    )
            return result
    except (psycopg.Error, OSError, ValueError) as exc:
        raise RuntimeError(f"Archivio PostgreSQL: {exc}") from exc


def archive(db: Database, check: bool = False, *, doc_id: str | None = None) -> bool:
    try:
        import psycopg
    except ModuleNotFoundError as exc:
        if exc.name != "psycopg":
            raise
        raise RuntimeError('Installa il driver con python -m pip install -e ".[postgres]"') from exc

    from .llm.prompts import PROMPT_VERSION

    dbname = os.getenv("PGDATABASE", "adrc")
    user = os.getenv("PGUSER", "postgres")
    host = os.getenv("PGHOST", "localhost")
    active_doc = doc_id
    db.log(doc_id, "archive", "started", f"database={dbname}")
    try:
        with _connect(psycopg, dbname, user, host) as conn:
            conn.execute("SET search_path TO archivio_comunale, pg_catalog")
            expected = {"ordinanze_luoghi", "delibere_firmatari", "documenti", "file_originali", "email", "email_allegati", *[t for _, t in TYPES.values()]}
            actual = conn.execute(
                "SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname='archivio_comunale'"
            ).fetchall()
            missing = expected.difference(row[0] for row in actual)
            if missing:
                raise ValueError("Tabelle mancanti: " + ", ".join(sorted(missing)))
            conn.execute("SELECT 'archivio_comunale.acquisisci_file(bytea,text,text)'::regprocedure")
            if "buste_firmate" not in {row[0] for row in actual}:
                raise ValueError("Applicare database/migra_provenienza.sql")
            if conn.execute(
                "SELECT 1 FROM information_schema.columns WHERE table_schema='archivio_comunale'"
                " AND table_name='file_originali' AND column_name='da_revisionare'"
            ).fetchone() is None:
                raise ValueError("Applicare database/migra_revisione.sql")
            columns = conn.execute(
                "SELECT table_name, column_name FROM information_schema.columns"
                " WHERE table_schema='archivio_comunale' AND table_name IN ('altro','documenti','delibere','determinazioni','ordinanze','ordinanze_luoghi','delibere_firmatari')"
            ).fetchall()
            if not {("altro", "documento_id"), ("altro", "sottocategoria"),
                    ("ordinanze_luoghi", "luogo_interessato"), ("delibere_firmatari", "nome"),
                    ("delibere_firmatari", "ruolo"), *(("ordinanze", key) for key in (
                        "numero_ordinanza", "organo_emittente", "valida_dal", "valida_al",
                        "prescrizioni", "firmatario", "responsabile_procedimento")), ("delibere", "numero_delibera"),
                    ("delibere", "classifica"), ("determinazioni", "numero_determinazione"),
                    ("determinazioni", "ufficio_responsabile"), ("determinazioni", "firmatario")}.issubset(columns):
                raise ValueError("Schema non aggiornato alle migrazioni delle tabelle di dettaglio")
            print(f"PostgreSQL: {dbname}.archivio_comunale")
            if check:
                return True
            all_published = True
            docs = db.list_documents() if doc_id is None else [db.get_document(doc_id)]
            for doc in docs:
                if doc is None:
                    raise KeyError(doc_id)
                active_doc = doc["doc_id"]
                with conn.transaction():
                    file_id, present = store_original(conn, doc)
                    envelope_count = store_signed_envelopes(conn, db, active_doc, file_id)
                    prediction = db.latest_prediction(doc["doc_id"])
                    pdf_status = "PDF presente" if present else "PDF acquisito"
                    if envelope_count:
                        pdf_status += f", buste firmate conservate: {envelope_count}"
                    if doc["needs_review"]:
                        outcome = "estrazione da verificare"
                    elif prediction is None:
                        outcome = "estrazione assente"
                    elif prediction["prompt_version"] != PROMPT_VERSION:
                        outcome = "estrazione da aggiornare"
                    else:
                        outcome = publish(conn, file_id, prediction, doc["explicit_municipality"])
                    published = outcome.startswith("scheda archiviata") or outcome == "già archiviato"
                    conn.execute(
                        "UPDATE file_originali SET da_revisionare=%s WHERE id=%s"
                        " AND da_revisionare IS DISTINCT FROM %s",
                        (not published, file_id, not published),
                    )
                if not published:
                    all_published = False
                    db.run("UPDATE documents SET needs_review=1 WHERE doc_id=?", (active_doc,))
                sheet_status = "Scheda pubblicata" if published else "Scheda da verificare"
                status = f"{pdf_status} | {sheet_status} ({outcome})"
                print(f"{active_doc}: {status}")
                db.log(active_doc, "archive", "completed" if published else "warning",
                       f"file_id={file_id} {status}")
            return all_published
    except (psycopg.Error, OSError, ValueError) as exc:
        db.log(active_doc, "archive", "error", str(exc))
        raise RuntimeError(f"Archivio PostgreSQL: {exc}") from exc
