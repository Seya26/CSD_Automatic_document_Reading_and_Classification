"""Classification of the document type with the LLM (Gantt task 33)."""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Callable

from pydantic import ValidationError

from ..config import Settings
from ..core.db import Database
from ..output.filing import file_document
from ..core.pipeline_log import proposal_details
from ..ingestion.inbox import pending_inbox_documents
from ..preprocessing.store import preprocess_document
from ..core.schema import EXTRACTION_TOOL, LLMExtraction, OutputRecord, Provenance
from ..core.taxonomy import DocType
from .client import LLMClient
from .prompts import PROMPT_VERSION, build_system_prompt, build_user_message, load_fewshot, smart_truncate

QUOTE_FOUND, QUOTE_NOT_FOUND, QUOTE_MISSING = "trovata", "non trovata", "assente"


def _quote_text(value: str) -> str:
    return " ".join(value.casefold().split())


def _evidence_quote(value: str | None) -> str:
    # Some model outputs spell out a line break instead of returning a newline.
    return _quote_text(re.sub(r"\\[nrt]", " ", value or ""))


def quote_check(evidence: str | None, text: str) -> str:
    """Whether the type quote occurs in the text sent to the model (case and spacing ignored)."""
    quote = _evidence_quote(evidence)
    if not quote:
        return QUOTE_MISSING
    return QUOTE_FOUND if quote in _quote_text(text) else QUOTE_NOT_FOUND


def sent_text(text_row: sqlite3.Row | dict, max_chars: int) -> str:
    """The text the model receives for a stored text version."""
    if text_row["scope"] == "edges":
        return smart_truncate(text_row["text"], max_chars)
    return text_row["text"]


def pages_read(text_row: sqlite3.Row | dict) -> str:
    return f"1 e {text_row['n_pages']}" if text_row["scope"] == "edges" else f"tutte ({text_row['n_pages']})"


def classify_document(db: Database, settings: Settings, client: LLMClient, doc_id: str,
                      system_prompt: str | None = None) -> str:
    """Returns 'classified', 'uncertain' (saved, to be checked by an operator) or 'error'."""
    doc = db.get_document(doc_id)
    current = db.current_text(doc_id)
    if doc is None or current is None:
        db.log(doc_id, "classify", "error", "No document or no preprocessed text")
        return "error"
    if current["scope"] == "legacy" or (current["scope"] == "full" and current["n_pages"] > 2):
        if preprocess_document(db, settings, doc_id, restart=True) == "error":
            return "error"
        current = db.current_text(doc_id)
    system_prompt = system_prompt or build_system_prompt(load_fewshot(settings.fewshot_file))
    attempt = 0
    while True:
        attempt += 1
        preview = current["scope"] == "edges"
        text = sent_text(current, settings.llm_max_chars)
        prompt = system_prompt
        if preview:
            prompt += ("\nOnly the first and last pages are provided. If the category cannot be determined,"
                       " return UNCERTAIN to request the remaining pages.")
        pages = pages_read(current)
        db.log(doc_id, "classify", "started",
               f"Pagine: {pages} | Caratteri inviati: {len(text)}/{len(current['text'])} | "
               f"{settings.llm_provider} / {client.model} | Prompt {PROMPT_VERSION} | Testo v{current['version']}",
               details={"attempt": attempt})
        try:
            result = client.extract(prompt, build_user_message(text), EXTRACTION_TOOL)
        except Exception as exc:
            db.log(doc_id, "classify", "error", f"{type(exc).__name__}: {exc}", details={"attempt": attempt})
            return "error"
        try:
            extraction = LLMExtraction.model_validate(result.data)
        except ValidationError as exc:
            fields = ", ".join(".".join(map(str, err["loc"])) or "risposta" for err in exc.errors(include_input=False))
            reason = f"Malformed model response: {fields}"
            # Latency and tokens are kept so that the evaluation can sum every attempt.
            details = {"attempt": attempt, "latency_ms": result.latency_ms, "usage": result.usage}
            if not preview:
                db.log(doc_id, "classify", "error", reason, details=details)
                return "error"
            db.log(doc_id, "classify", "warning", reason, details=details)
        else:
            extraction.type_evidence = (extraction.type_evidence or "").strip() or None
            check = quote_check(extraction.type_evidence, text)
            db.log(doc_id, "classify", "proposal", f"Risposta ricevuta in {result.latency_ms} ms",
                   details=proposal_details(attempt, result, extraction, check, pages))
            if not (preview and extraction.doc_type == DocType.UNCERTAIN):
                break
            reason = "Categoria incerta sulla prima e ultima pagina"

        db.log(doc_id, "classify", "expanded", reason, details={"attempt": attempt})
        if preprocess_document(db, settings, doc_id, full=True) == "error":
            return "error"
        current = db.current_text(doc_id)

    record = OutputRecord(
        **extraction.model_dump(), doc_id=doc_id,
        provenance=Provenance(
            model=client.model, prompt_version=PROMPT_VERSION, text_version=current["version"],
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        ),
    )
    db.add_prediction(
        doc_id=doc_id, text_version=current["version"], model=client.model, prompt_version=PROMPT_VERSION,
        record=record.model_dump(mode="json"),
        usage=result.usage, latency_ms=result.latency_ms,
    )
    file_document(db, settings, doc_id, record.doc_type)
    if record.doc_type == DocType.UNCERTAIN:
        db.log(doc_id, "classify", "uncertain", "Categoria incerta: da verificare da parte dell'operatore",
               details={"attempt": attempt})
        return "uncertain"
    db.log(doc_id, "classify", "classified", f"Categoria proposta: {record.doc_type.value}",
           details={"attempt": attempt})
    return "classified"


def classify_all(db: Database, settings: Settings, client: LLMClient, *, force: bool = False,
                 limit: int | None = None, progress: Callable[[int, int, str], None] | None = None) -> dict[str, int]:
    """progress(done, total, doc_id) is called before each document, e.g. to update a progress bar."""
    docs = db.documents_to_classify(client.model, PROMPT_VERSION, force=force)
    if limit:
        docs = docs[:limit]
    system_prompt = build_system_prompt(load_fewshot(settings.fewshot_file))
    results = {"classified": 0, "uncertain": 0, "error": 0}
    for done, doc in enumerate(docs):
        if progress:
            progress(done, len(docs), doc["doc_id"])
        results[classify_document(db, settings, client, doc["doc_id"], system_prompt)] += 1
    # Files put again in the inbox after their document was already classified.
    for doc_id in pending_inbox_documents(db):
        prediction = db.latest_prediction(doc_id)
        if prediction and prediction["model"] == client.model and prediction["prompt_version"] == PROMPT_VERSION:
            file_document(db, settings, doc_id, json.loads(prediction["record_json"])["doc_type"])
    return results
