"""SQLite storage for the document pipeline."""
from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Any, Iterator

from .pipeline_log import current_run, format_event
from .schema import OutputRecord, SCHEMA_VERSION

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE,
    municipality TEXT NOT NULL,
    explicit_municipality TEXT,
    needs_review INTEGER NOT NULL DEFAULT 0,
    declared_type TEXT,
    published_at TEXT,
    raw_path TEXT NOT NULL,
    original_name TEXT,
    ingested_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS signed_envelopes (
    sha256 TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id),
    original_name TEXT NOT NULL,
    content BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_signed_envelopes_doc ON signed_envelopes(doc_id);
CREATE TABLE IF NOT EXISTS page_texts (
    doc_id TEXT NOT NULL REFERENCES documents(doc_id),
    settings_key TEXT NOT NULL,
    page_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    method TEXT NOT NULL,
    PRIMARY KEY (doc_id, settings_key, page_index)
);
CREATE TABLE IF NOT EXISTS text_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id),
    version INTEGER NOT NULL,
    extractor TEXT NOT NULL,
    extraction_method TEXT NOT NULL,
    normalizer_version TEXT NOT NULL,
    pseudonymised INTEGER NOT NULL,
    n_pages INTEGER NOT NULL,
    scope TEXT NOT NULL DEFAULT 'legacy',
    n_chars INTEGER NOT NULL,
    text_sha256 TEXT NOT NULL,
    text TEXT NOT NULL,
    is_current INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    UNIQUE (doc_id, version)
);
CREATE TABLE IF NOT EXISTS processing_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT,
    stage TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS extractions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id),
    text_version INTEGER NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    record_json TEXT NOT NULL,
    usage_json TEXT,
    latency_ms INTEGER,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_extractions_doc ON extractions(doc_id, id);
CREATE INDEX IF NOT EXISTS idx_text_current ON text_versions(doc_id, is_current);
CREATE TABLE IF NOT EXISTS ground_truth (
    doc_id              TEXT PRIMARY KEY REFERENCES documents(doc_id),
    file_code           TEXT NOT NULL,
    filename            TEXT NOT NULL,
    doc_type            TEXT NOT NULL CHECK (doc_type IN ('DELIBERATION','DETERMINATION','ORDINANCE','OTHER')),
    source_municipality TEXT,
    split               TEXT CHECK (split IN ('dev','test')),
    notes               TEXT,
    labelled_at         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS eval_results (
    run_id         TEXT NOT NULL,
    started_at     TEXT NOT NULL,
    provider       TEXT,
    model          TEXT,
    prompt_version TEXT,
    doc_id         TEXT NOT NULL REFERENCES ground_truth(doc_id),
    extraction_id  INTEGER REFERENCES extractions(id),   -- NULL = nessuna risposta salvata
    gold           TEXT NOT NULL,
    predicted      TEXT NOT NULL,                        -- categoria, 'UNCERTAIN' o 'NO_RESPONSE'
    PRIMARY KEY (run_id, doc_id)
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            new_table = not c.execute("SELECT 1 FROM sqlite_schema WHERE name='extractions'").fetchone()
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    c.execute(statement)
            if new_table and c.execute("SELECT 1 FROM sqlite_schema WHERE name='predictions'").fetchone():
                columns = "id,doc_id,text_version,model,prompt_version,record_json,usage_json,latency_ms,created_at"
                c.execute(f"INSERT INTO extractions ({columns}) SELECT {columns} FROM predictions")
            if not any(row["name"] == "original_name" for row in c.execute("PRAGMA table_info(documents)")):
                c.execute("ALTER TABLE documents ADD COLUMN original_name TEXT")

            log_columns = {r["name"] for r in c.execute("PRAGMA table_info(processing_log)")}
            for column in ("run_id", "details_json"):
                if column not in log_columns:
                    c.execute(f"ALTER TABLE processing_log ADD COLUMN {column} TEXT")

            columns = {r["name"] for r in c.execute("PRAGMA table_info(documents)")}
            if "scope" not in {r["name"] for r in c.execute("PRAGMA table_info(text_versions)")}:
                c.execute("ALTER TABLE text_versions ADD COLUMN scope TEXT NOT NULL DEFAULT 'legacy'")
            if "explicit_municipality" not in columns:
                c.execute("ALTER TABLE documents ADD COLUMN explicit_municipality TEXT")
                for row in c.execute("SELECT doc_id, raw_path, municipality FROM documents WHERE municipality != ''"):
                    if PureWindowsPath(row["raw_path"]).parent.name != "unknown":
                        c.execute("UPDATE documents SET explicit_municipality=? WHERE doc_id=?",
                                  (row["municipality"], row["doc_id"]))
            if "needs_review" not in columns:
                c.execute("ALTER TABLE documents ADD COLUMN needs_review INTEGER NOT NULL DEFAULT 0")

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    def q(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute(sql, params).fetchall()

    def one(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        rows = self.q(sql, params)
        return rows[0] if rows else None

    def run(self, sql: str, params: tuple = ()) -> int:
        with self.conn() as c:
            return c.execute(sql, params).lastrowid or 0

    # ---- documents -------------------------------------------------
    def add_document(self, c: sqlite3.Connection, *, doc_id: str, sha256: str, municipality: str, raw_path: str,
                     declared_type: str | None = None, published_at: str | None = None,
                     original_name: str | None = None) -> bool:
        """Insert a document; return False if the same file (sha256) is already stored."""
        result = c.execute(
            "INSERT INTO documents (doc_id, sha256, municipality, declared_type, published_at,"
            " raw_path, ingested_at, original_name, explicit_municipality)"
            " VALUES (?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(sha256) DO NOTHING",
            (doc_id, sha256, municipality, declared_type, published_at, raw_path, now(), original_name, municipality.strip() or None),
        )
        if result.rowcount:
            return True
        if original_name:
            c.execute("UPDATE documents SET original_name=? WHERE sha256=? AND original_name IS NULL",
                      (original_name, sha256))
        return False

    def get_document(self, doc_id: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM documents WHERE doc_id = ?", (doc_id,))

    def list_documents(self, municipality: str | None = None) -> list[sqlite3.Row]:
        if municipality:
            return self.q("SELECT * FROM documents WHERE municipality = ? ORDER BY doc_id", (municipality,))
        return self.q("SELECT * FROM documents ORDER BY doc_id")

    def municipalities(self) -> list[str]:
        return [r[0] for r in self.q("SELECT DISTINCT municipality FROM documents ORDER BY 1")]

    # ---- text versions ---------------------------------------------
    def current_text(self, doc_id: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM text_versions WHERE doc_id = ? AND is_current = 1", (doc_id,))

    def add_text_version(self, doc_id: str, **kw: Any) -> int:
        with self.conn() as c:
            row = c.execute("SELECT COALESCE(MAX(version), 0) FROM text_versions WHERE doc_id = ?", (doc_id,)).fetchone()
            version = row[0] + 1
            c.execute("UPDATE text_versions SET is_current = 0 WHERE doc_id = ?", (doc_id,))
            c.execute(
                "INSERT INTO text_versions (doc_id, version, extractor, extraction_method, normalizer_version,"
                " pseudonymised, n_pages, n_chars, text_sha256, text, scope, is_current, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?)",
                (doc_id, version, kw["extractor"], kw["extraction_method"], kw["normalizer_version"],
                 int(kw["pseudonymised"]), kw["n_pages"], kw["n_chars"], kw["text_sha256"], kw["text"], kw.get("scope", "full"), now()),
            )
        return version

    def documents_to_preprocess(self, force: bool = False) -> list[sqlite3.Row]:
        if force:
            return self.list_documents()
        return self.q(
            "SELECT d.* FROM documents d WHERE NOT EXISTS"
            " (SELECT 1 FROM text_versions t WHERE t.doc_id = d.doc_id) ORDER BY d.doc_id"
        )

    # ---- log -------------------------------------------------------
    def log(self, doc_id: str | None, stage: str, status: str, message: str = "", *, details: dict | None = None) -> None:
        timestamp = now()
        level = {"error": logging.ERROR, "warning": logging.WARNING}.get(status, logging.INFO)
        with self.conn() as conn:
            conn.execute(
                "INSERT INTO processing_log (doc_id, stage, status, message, created_at, run_id, details_json) VALUES (?,?,?,?,?,?,?)",
                (doc_id, stage, status, message, timestamp, current_run.get(), dumps(details) if details else None),
            )
            # An UNCERTAIN category is saved but stays to be checked by an operator.
            if (stage in ("preprocess", "classify") and status == "error") or (stage, status) == ("classify", "uncertain"):
                conn.execute("UPDATE documents SET needs_review=1 WHERE doc_id=?", (doc_id,))
            elif stage == "classify" and status == "classified":
                conn.execute("UPDATE documents SET needs_review=0 WHERE doc_id=?", (doc_id,))
            doc = conn.execute("SELECT original_name FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
        logging.getLogger("albo").log(level, "%s", format_event(timestamp, doc_id, doc[0] if doc else None,
                                                               stage, status, message, details))

    # ---- predictions -----------------------------------------------
    def add_prediction(self, *, doc_id: str, text_version: int, model: str, prompt_version: str,
                       record: dict, usage: dict | None, latency_ms: int | None) -> int:
        return self.run(
            "INSERT INTO extractions (doc_id,text_version,model,prompt_version,record_json,usage_json,latency_ms,created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (doc_id, text_version, model, prompt_version, dumps(record), dumps(usage) if usage else None, latency_ms, now()),
        )

    def latest_prediction(self, doc_id: str) -> sqlite3.Row | None:
        return self.one(
            "SELECT e.* FROM extractions e JOIN text_versions t ON t.doc_id=e.doc_id"
            " AND t.version=e.text_version AND t.is_current=1 WHERE e.doc_id=? ORDER BY e.id DESC LIMIT 1",
            (doc_id,),
        )

    def final_records(self) -> list[dict]:
        records = []
        for doc in self.list_documents():
            prediction = self.latest_prediction(doc["doc_id"])
            if prediction and not doc["needs_review"]:
                record = OutputRecord.model_validate_json(prediction["record_json"])
                records.append(record.model_copy(update={"schema_version": SCHEMA_VERSION}).model_dump(mode="json"))
        return records

    def documents_to_classify(self, model: str, prompt_version: str, force: bool = False) -> list[sqlite3.Row]:
        """Documents without a saved prediction for their current text, model and prompt.
        An UNCERTAIN prediction counts as saved: it is repeated only with force."""
        if force:
            return self.q(
                "SELECT d.* FROM documents d JOIN text_versions t ON t.doc_id = d.doc_id AND t.is_current = 1"
                " ORDER BY d.doc_id"
            )
        return self.q(
            "SELECT d.* FROM documents d JOIN text_versions t ON t.doc_id = d.doc_id AND t.is_current = 1"
            " WHERE NOT EXISTS (SELECT 1 FROM extractions p WHERE p.doc_id = d.doc_id"
            " AND p.text_version = t.version AND p.model = ? AND p.prompt_version = ?) ORDER BY d.doc_id",
            (model, prompt_version),
        )

    # ---- stats -----------------------------------------------------
    def stats(self) -> dict[str, int]:
        def n(sql: str) -> int:
            return self.q(sql)[0][0]
        return {
            "documents": n("SELECT COUNT(*) FROM documents"),
            "with_text": n("SELECT COUNT(DISTINCT doc_id) FROM text_versions"),
            "predicted": n("SELECT COUNT(DISTINCT doc_id) FROM extractions"),
        }
