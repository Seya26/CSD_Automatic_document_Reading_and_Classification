"""Export local pipeline PDFs and their category to the municipal archive."""
from __future__ import annotations

import hashlib
import json
import os
from getpass import getpass
from sqlite3 import Row
from typing import TYPE_CHECKING

from ..config import get_settings, resolve_raw_pdf
from ..core.db import Database
from ..core.values import canonical_municipality

if TYPE_CHECKING:
    from psycopg import Connection
    from psycopg.rows import TupleRow


PENDING_REVIEW = "in attesa di revisione umana"

TYPES = {
    "DELIBERATION": "delibera",
    "DETERMINATION": "determinazione",
    "ORDINANCE": "ordinanza",
    "OTHER": "Altro",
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


def publish(conn, file_id, prediction, explicit_municipality=None):
    """Link the archived file to a document holding only its category (and the issuer set by hand)."""
    record = json.loads(prediction["record_json"])
    if record["doc_type"] not in TYPES:
        return "categoria incerta" if record["doc_type"] == "UNCERTAIN" else "categoria fuori archivio"
    category = TYPES[record["doc_type"]]
    # Serialize the lookup and insertion across simultaneous exports.
    conn.execute("LOCK TABLE documenti IN SHARE ROW EXCLUSIVE MODE")
    linked = conn.execute(
        "SELECT documento_id FROM file_originali WHERE id=%s FOR NO KEY UPDATE", (file_id,)
    ).fetchone()[0]
    if linked is not None:
        # Same file (SHA-256) already linked: never overwrite a different category.
        previous = conn.execute("SELECT categoria FROM documenti WHERE id=%s", (linked,)).fetchone()
        if previous is None or previous[0] != category:
            found = previous[0] if previous else "assente"
            return f"conflitto con la scheda archiviata: categoria {found}, proposta {category}"
        return "già archiviato"
    document_id = conn.execute(
        "INSERT INTO documenti(categoria, ente) VALUES (%s, %s) RETURNING id",
        (category, canonical_municipality(explicit_municipality)),
    ).fetchone()[0]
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

    from ..llm.prompts import PROMPT_VERSION

    dbname = os.getenv("PGDATABASE", "adrc")
    user = os.getenv("PGUSER", "postgres")
    host = os.getenv("PGHOST", "localhost")
    active_doc = doc_id
    db.log(doc_id, "archive", "started", f"database={dbname}")
    try:
        with _connect(psycopg, dbname, user, host) as conn:
            conn.execute("SET search_path TO archivio_comunale, pg_catalog")
            expected = {"documenti", "file_originali", "email", "email_allegati"}
            actual = conn.execute(
                "SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname='archivio_comunale'"
            ).fetchall()
            missing = expected.difference(row[0] for row in actual)
            if missing:
                raise ValueError("Tabelle mancanti: " + ", ".join(sorted(missing)))
            conn.execute("SELECT 'archivio_comunale.acquisisci_file(bytea,text,text)'::regprocedure")
            if "buste_firmate" not in {row[0] for row in actual}:
                raise ValueError("Applicare database/migrations/migra_provenienza.sql")
            if conn.execute(
                "SELECT 1 FROM information_schema.columns WHERE table_schema='archivio_comunale'"
                " AND table_name='file_originali' AND column_name='da_revisionare'"
            ).fetchone() is None:
                raise ValueError("Applicare database/migrations/migra_revisione.sql")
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
                    review = db.latest_review(doc["doc_id"])
                    pdf_status = "PDF presente" if present else "PDF acquisito"
                    if envelope_count:
                        pdf_status += f", buste firmate conservate: {envelope_count}"
                    # Only the category chosen by a person is published. Until then (and for UNCERTAIN
                    # or failed classifications) the file is archived and stays to be reviewed.
                    if review:
                        decision = {"record_json": json.dumps({"doc_type": review["doc_type"]})}
                        outcome = publish(conn, file_id, decision, doc["explicit_municipality"])
                    elif doc["needs_review"]:
                        outcome = "classificazione da verificare"
                    elif prediction is None:
                        outcome = "classificazione assente"
                    elif prediction["prompt_version"] != PROMPT_VERSION:
                        outcome = "classificazione da aggiornare"
                    else:
                        outcome = PENDING_REVIEW
                    published = outcome.startswith("scheda archiviata") or outcome == "già archiviato"
                    conn.execute(
                        "UPDATE file_originali SET da_revisionare=%s WHERE id=%s"
                        " AND da_revisionare IS DISTINCT FROM %s",
                        (not published, file_id, not published),
                    )
                if not published:
                    all_published = False
                    if outcome != PENDING_REVIEW:  # needs_review flags problems, not the ordinary review
                        db.run("UPDATE documents SET needs_review=1 WHERE doc_id=?", (active_doc,))
                sheet_status = "Scheda pubblicata" if published else "Scheda da verificare"
                status = f"{pdf_status} | {sheet_status} ({outcome})"
                db.log(active_doc, "archive", "completed" if published else "warning",
                       f"file_id={file_id} {status}")
            return all_published
    except (psycopg.Error, OSError, ValueError) as exc:
        db.log(active_doc, "archive", "error", str(exc))
        raise RuntimeError(f"Archivio PostgreSQL: {exc}") from exc
