"""Run against an empty disposable archive by setting ALBO_TEST_POSTGRES=1."""
import json
import os
from pathlib import Path

import pytest

from albo.llm import classify_all
from albo.output.postgres_archive import archive, publish
from conftest import FakeClient
from test_pipeline import build, confirm_all, fake_model


def test_log_last_file_json_command_prints_json(monkeypatch, capsys):
    from albo.cli import main

    expected = {"file_originali": {"id": 12}, "documenti": {"id": 8}}
    monkeypatch.setattr("albo.output.postgres_archive.last_file_json", lambda: expected)

    main(["log-last-file-json"])

    assert json.loads(capsys.readouterr().out) == expected


@pytest.mark.skipif(os.getenv("ALBO_TEST_POSTGRES") != "1", reason="requires disposable PostgreSQL")
def test_archive_twice(env, tmp_path, monkeypatch):
    import psycopg
    from albo.cli import main
    from albo.ingestion.ingest import ingest_bytes
    from test_p7m import wrap

    settings, db, ids = build(env, tmp_path)
    target = db.get_document(ids["d1"])
    envelope = wrap(Path(target["raw_path"]).read_bytes())
    for _ in range(2):
        assert ingest_bytes(
            db, settings, envelope, municipality="", original_name="d1.pdf.p7m",
        ) == (ids["d1"], False)
    with monkeypatch.context() as patch:
        patch.setattr("albo.llm.client.create_client", lambda settings: FakeClient(lambda user: {}))
        with pytest.raises(SystemExit) as exc:
            main(["process-file", target["raw_path"]])
        assert exc.value.code == 1
    with psycopg.connect() as conn:
        assert conn.execute(
            "SELECT da_revisionare, documento_id FROM archivio_comunale.file_originali WHERE sha256=%s",
            (bytes.fromhex(target["sha256"]),),
        ).fetchone() == (True, None)
    archive(db)
    with psycopg.connect() as conn:
        assert conn.execute("SELECT count(*) FROM archivio_comunale.file_originali WHERE documento_id IS NULL AND da_revisionare").fetchone()[0] == 5
    classify_all(db, settings, FakeClient(fake_model))
    assert archive(db) is False  # proposals of the model are not published before a human review
    with psycopg.connect() as conn:
        assert conn.execute("SELECT count(*) FROM archivio_comunale.documenti").fetchone()[0] == 0
    confirm_all(db)
    archive(db)
    archive(db)
    with psycopg.connect() as conn:
        conn.execute("SET search_path TO archivio_comunale, pg_catalog")
        for table, count in (("documenti", 5), ("file_originali", 5), ("delibere", 0),
                             ("determinazioni", 0), ("ordinanze", 0), ("altro", 0)):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == count
        assert conn.execute(
            "SELECT categoria, count(*) FROM documenti WHERE ente IS NULL AND data_atto IS NULL"
            " AND oggetto IS NULL GROUP BY categoria ORDER BY categoria"
        ).fetchall() == [("Altro", 1), ("delibera", 2), ("determinazione", 1), ("ordinanza", 1)]
        signed, = conn.execute(
            "SELECT b.contenuto, b.nome_originale "
            "FROM buste_firmate b JOIN file_originali f ON f.id=b.file_pdf_id"
        ).fetchall()
        assert signed == (envelope, "d1.pdf.p7m")
        assert conn.execute("SELECT count(*) FROM file_originali WHERE da_revisionare").fetchone()[0] == 0
        assert conn.execute("SELECT count(DISTINCT documento_id) FROM file_originali").fetchone()[0] == 5
        file_id = conn.execute("SELECT id FROM file_originali WHERE encode(sha256,'hex') LIKE %s",
                               (ids["d1"] + "%",)).fetchone()[0]
        # The same file proposed with another category is reported, never overwritten.
        other = {"record_json": json.dumps({"doc_type": "ORDINANCE"})}
        assert "conflitto" in publish(conn, file_id, other)
        assert conn.execute("SELECT d.categoria FROM documenti d JOIN file_originali f ON f.documento_id=d.id"
                            " WHERE f.id=%s", (file_id,)).fetchone() == ("delibera",)


def _mock_conn(*rows):
    from unittest.mock import MagicMock

    conn = MagicMock()
    conn.execute.return_value.fetchone.side_effect = list(rows)
    return conn


def _sql(conn):
    return [call.args for call in conn.execute.call_args_list]


def test_publish_creates_document_with_category_only():
    conn = _mock_conn((None,), (42,))
    prediction = {"record_json": json.dumps({"doc_type": "DETERMINATION", "type_evidence": "DETERMINA"})}
    assert publish(conn, 7, prediction, "Pesaro") == "scheda archiviata, documento 42"
    calls = _sql(conn)
    assert ("INSERT INTO documenti(categoria, ente) VALUES (%s, %s) RETURNING id",
            ("determinazione", "Comune di Pesaro")) in calls
    assert ("UPDATE file_originali SET documento_id=%s WHERE id=%s", (42, 7)) in calls
    for table in ("determinazioni", "delibere", "ordinanze", "altro"):
        assert not any(f"INSERT INTO {table}" in call[0] for call in calls)


@pytest.mark.parametrize("doc_type, category", [
    ("DELIBERATION", "delibera"), ("DETERMINATION", "determinazione"),
    ("ORDINANCE", "ordinanza"), ("OTHER", "Altro"),
])
def test_publish_maps_categories_without_issuer(doc_type, category):
    conn = _mock_conn((None,), (1,))
    assert publish(conn, 3, {"record_json": json.dumps({"doc_type": doc_type})}).startswith("scheda archiviata")
    assert ("INSERT INTO documenti(categoria, ente) VALUES (%s, %s) RETURNING id", (category, None)) in _sql(conn)


def test_publish_already_linked_file():
    prediction = {"record_json": json.dumps({"doc_type": "DETERMINATION"})}
    same = _mock_conn((42,), ("determinazione",))
    assert publish(same, 1, prediction) == "già archiviato"
    different = _mock_conn((42,), ("delibera",))
    assert publish(different, 1, prediction) == (
        "conflitto con la scheda archiviata: categoria delibera, proposta determinazione")
    for conn in (same, different):
        assert not any(call[0].startswith(("INSERT", "UPDATE")) for call in _sql(conn))


def test_publish_leaves_unknown_category_unlinked():
    conn = _mock_conn()
    assert publish(conn, 1, {"record_json": json.dumps({"doc_type": "CIRCOLARE"})}) == "categoria fuori archivio"
    assert _sql(conn) == []
