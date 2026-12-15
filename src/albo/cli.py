"""Command line interface: python -m albo <command> --help"""
from __future__ import annotations

import argparse
import logging
import json
import sys
from pathlib import Path

from .config import get_settings
from .db import Database
from .pipeline_log import format_event, pipeline_run


def _db() -> tuple[Database, "object"]:
    settings = get_settings()
    return Database(settings.db_path), settings


def cmd_stats(args: argparse.Namespace) -> None:
    db, _ = _db()
    for key, value in db.stats().items():
        print(f"{key:<14}{value}")


def cmd_export_schema(args: argparse.Namespace) -> None:
    from .schema import OutputRecord

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(OutputRecord.model_json_schema(), indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"JSON Schema written to {out}")


def cmd_ingest(args: argparse.Namespace) -> None:
    from .ingestion import run_ingest

    db, settings = _db()
    print(run_ingest(db, settings, args.municipality, args.limit))


def cmd_ingest_local(args: argparse.Namespace) -> None:
    from .ingestion import ingest_local

    db, settings = _db()
    print(ingest_local(db, settings, Path(args.dir), args.municipality))


def cmd_preprocess(args: argparse.Namespace) -> None:
    from .preprocessing import preprocess_all

    db, settings = _db()
    print(preprocess_all(db, settings, force=args.force))


def cmd_classify(args: argparse.Namespace) -> None:
    from .llm import classify_all
    from .llm.client import create_client

    db, settings = _db()
    client = create_client(settings)
    print(classify_all(db, settings, client, force=args.force, limit=args.limit))


def cmd_export_final(args: argparse.Namespace) -> None:
    db, _ = _db()
    records = db.final_records()
    with Path(args.out).open("w", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(f"{len(records)} final records written to {args.out}")


def cmd_logs(args: argparse.Namespace) -> None:
    db, _ = _db()
    if args.limit is not None and args.limit < 1:
        raise ValueError("--limit deve essere positivo")
    where, params = ("WHERE l.doc_id=?", (args.doc_id,)) if args.doc_id else ("", ())
    if args.last_run:
        last = db.one("SELECT l.run_id FROM processing_log l " + where + " ORDER BY l.id DESC LIMIT 1", params)
        if not last or not last["run_id"]:
            print("Ultima esecuzione non identificabile. Usa logs senza --last-run per gli eventi storici.")
            return
        where += (" AND " if where else " WHERE ") + "l.run_id=?"
        params = (*params, last["run_id"])
    rows = db.q("SELECT l.*, d.original_name, d.raw_path FROM processing_log l "
                f"LEFT JOIN documents d ON d.doc_id=l.doc_id {where} ORDER BY l.id DESC LIMIT ?", (*params, args.limit if args.limit is not None else (-1 if args.last_run else 50)))
    for row in reversed(rows):
        details = json.loads(row["details_json"]) if row["details_json"] else None
        print(format_event(row["created_at"], row["doc_id"], row["original_name"], row["stage"],
                           row["status"], row["message"], details))


def cmd_archive(args: argparse.Namespace) -> None:
    from .postgres_archive import archive

    db, _ = _db()
    archive(db, args.check)


def cmd_log_last_file_json(_args: argparse.Namespace) -> None:
    from .postgres_archive import last_file_json

    print(json.dumps(last_file_json(), indent=2, ensure_ascii=False, default=str))


def cmd_process_file(args: argparse.Namespace) -> None:
    from .ingestion.ingest import ingest_bytes
    from .llm.client import create_client
    from .llm.classify import classify_document
    from .llm.prompts import PROMPT_VERSION
    from .postgres_archive import archive
    from .preprocessing.store import preprocess_document

    path = Path(args.pdf)
    data = path.read_bytes()
    db, settings = _db()
    doc_id, _ = ingest_bytes(
        db, settings, data, municipality=args.municipality or "", original_name=path.name
    )
    override = (args.municipality or "").strip()
    changed_override = bool(override and db.get_document(doc_id)["explicit_municipality"] != override)
    if changed_override:
        db.run("UPDATE documents SET municipality=?, explicit_municipality=? WHERE doc_id=?",
               (override, override, doc_id))

    def raise_stage_error(stage: str) -> None:
        entry = db.one("SELECT message FROM processing_log WHERE doc_id=? AND stage=? AND status='error'"
                       " ORDER BY id DESC LIMIT 1", (doc_id, stage))
        archive(db, doc_id=doc_id)
        raise RuntimeError(f"Supervisione tecnica richiesta. {stage}: {entry['message'] if entry else 'errore'}")

    if preprocess_document(db, settings, doc_id) == "error":
        raise_stage_error("preprocess")
    current = db.current_text(doc_id)
    prediction = db.latest_prediction(doc_id)
    # A saved prediction (UNCERTAIN included) for the same text, model and prompt is reused;
    # the municipality is document metadata only, so changing it does not require a new classification.
    if (not args.force and prediction and prediction["text_version"] == current["version"]
            and prediction["model"] == settings.classification_model and prediction["prompt_version"] == PROMPT_VERSION):
        db.log(doc_id, "classify", "cached", f"Riutilizzata proposta {prediction['id']} ({prediction['model']}) | Categoria: "
               f"{json.loads(prediction['record_json'])['doc_type']}")
    else:
        try:
            client = create_client(settings)
        except (RuntimeError, ValueError) as exc:
            db.log(doc_id, "classify", "error", str(exc))
            raise_stage_error("classify")
        if classify_document(db, settings, client, doc_id) == "error":
            raise_stage_error("classify")
    if archive(db, doc_id=doc_id) is False:
        category = json.loads(db.latest_prediction(doc_id)["record_json"])["doc_type"]
        if category == "UNCERTAIN":
            raise RuntimeError("Categoria incerta: PDF archiviato, da verificare da parte dell'operatore")
        raise RuntimeError("Scheda da verificare nell'archivio PostgreSQL")


def cmd_evaluate(args: argparse.Namespace) -> None:
    from .evaluation import run_evaluation
    from .llm.client import create_client

    db, settings = _db()
    run_evaluation(db, settings, Path(args.dir), Path(args.gold), split=args.split,
                   out=Path(args.out) if args.out else None, force=args.force, client=create_client(settings))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="albo", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("stats", help="counts per pipeline stage").set_defaults(func=cmd_stats)
    p = sub.add_parser("process-file", help="process and archive one local PDF")
    p.add_argument("--force", action="store_true", help="repeat classification even for a cached PDF")
    p.add_argument("pdf", type=Path)
    p.add_argument("--municipality", help="optional issuing authority, stored as document metadata")
    p.set_defaults(func=cmd_process_file)
    p = sub.add_parser("archive-postgres", help="archive originals and their category in PostgreSQL")
    p.add_argument("--check", action="store_true", help="check the connection and schema only")
    p.set_defaults(func=cmd_archive)

    sub.add_parser(
        "log-last-file-json",
        help="print the latest PostgreSQL file and its related records as JSON",
    ).set_defaults(func=cmd_log_last_file_json)

    p = sub.add_parser("export-schema", help="write the JSON Schema of the output record")
    p.add_argument("--out", default="config/output_record.schema.json")
    p.set_defaults(func=cmd_export_schema)

    p = sub.add_parser("ingest", help="download documents from a configured notice board")
    p.add_argument("--municipality", required=True, help="slug in config/municipalities.yaml")
    p.add_argument("--limit", type=int)
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("ingest-local", help="import PDFs already downloaded by hand")
    p.add_argument("--dir", required=True)
    p.add_argument("--municipality", help="optional issuing authority, stored as document metadata")
    p.set_defaults(func=cmd_ingest_local)

    p = sub.add_parser("preprocess", help="extract, normalise and store the text")
    p.add_argument("--force", action="store_true", help="reprocess documents that already have text")
    p.set_defaults(func=cmd_preprocess)

    p = sub.add_parser("classify", help="classify the document type with the LLM")
    p.add_argument("--force", action="store_true", help="also documents already predicted with this model/prompt")
    p.add_argument("--limit", type=int)
    p.set_defaults(func=cmd_classify)

    p = sub.add_parser("export-final", help="final JSON records as JSON Lines")
    p.add_argument("--out", default="data/final_records.jsonl")
    p.set_defaults(func=cmd_export_final)

    p = sub.add_parser("evaluate", help="compare the classification with a labelled CSV")
    p.add_argument("--dir", required=True, help="folder with the PDF/P7M files named after file_code")
    p.add_argument("--gold", required=True, help="ground truth CSV (file_code, doc_type, ...)")
    p.add_argument("--split", choices=("dev", "test"), help="evaluate only the rows of this split")
    p.add_argument("--out", help="output folder (default data/eval/<date-time>_<model>)")
    p.add_argument("--force", action="store_true", help="classify again even if a prediction already exists")
    p.set_defaults(func=cmd_evaluate)

    p = sub.add_parser("logs", help="show recent pipeline events in chronological order")
    p.add_argument("--doc-id")
    p.add_argument("--last-run", action="store_true", help="show events of the latest execution")
    p.add_argument("--limit", type=int, help="numero massimo di eventi")
    p.set_defaults(func=cmd_logs)

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = parser.parse_args(argv)
    try:
        with pipeline_run():
            args.func(args)
    except (RuntimeError, KeyError, OSError, ValueError) as exc:
        message = exc.args[0] if isinstance(exc, KeyError) and exc.args else exc
        print(f"error: {message}", file=sys.stderr)
        sys.exit(1)
