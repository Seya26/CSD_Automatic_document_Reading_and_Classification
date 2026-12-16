"""One PDF through the whole pipeline: ingest, preprocess, classify, category folder, PostgreSQL archive."""
from __future__ import annotations

import json
from pathlib import Path

from .config import Settings
from .core.db import Database


def process_file(db: Database, settings: Settings, path: Path, *, municipality: str | None = None,
                 force: bool = False) -> None:
    """Raise RuntimeError when the document needs a technical check or an operator review."""
    # Imported here so that tests can replace the archive and the LLM client.
    from .ingestion.inbox import register_inbox_file
    from .ingestion.ingest import ingest_bytes
    from .llm.client import create_client
    from .llm.classify import classify_document
    from .llm.prompts import PROMPT_VERSION
    from .output.filing import file_document
    from .output.postgres_archive import archive
    from .preprocessing.store import preprocess_document

    data = path.read_bytes()
    doc_id, _ = ingest_bytes(
        db, settings, data, municipality=municipality or "", original_name=path.name
    )
    register_inbox_file(db, settings, path, data, doc_id)
    override = (municipality or "").strip()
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
    if (not force and prediction and prediction["text_version"] == current["version"]
            and prediction["model"] == settings.classification_model and prediction["prompt_version"] == PROMPT_VERSION):
        db.log(doc_id, "classify", "cached", f"Riutilizzata proposta {prediction['id']} ({prediction['model']}) | Categoria: "
               f"{json.loads(prediction['record_json'])['doc_type']}")
        file_document(db, settings, doc_id, json.loads(prediction["record_json"])["doc_type"])
    else:
        try:
            client = create_client(settings)
        except (RuntimeError, ValueError) as exc:
            db.log(doc_id, "classify", "error", str(exc))
            raise_stage_error("classify")
        if classify_document(db, settings, client, doc_id) == "error":
            raise_stage_error("classify")
    archived = archive(db, doc_id=doc_id)
    category = json.loads(db.latest_prediction(doc_id)["record_json"])["doc_type"]
    review = db.latest_review(doc_id)
    if archived is False:
        if category == "UNCERTAIN" and not review:
            raise RuntimeError("Categoria incerta: PDF archiviato, da verificare da parte dell'operatore")
        if review:
            raise RuntimeError("Scheda da verificare nell'archivio PostgreSQL")
    if review:
        print(f"Categoria {review['doc_type']}, confermata dalla revisione umana")
    else:
        # Not an error: every proposal is checked by a person (web interface) before it is final.
        print(f"Categoria proposta {category}: in attesa di revisione umana")
