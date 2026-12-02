"""Classification and extraction with the LLM (Gantt task 33)."""
from __future__ import annotations

from datetime import datetime, timezone

from pydantic import ValidationError

from ..config import Settings
from ..db import Database
from ..schema import FieldValue, EXTRACTION_TOOL, LLMExtraction, OutputRecord, Provenance, canonicalize
from ..taxonomy import CORE_TYPES, FIELDS, DocType
from ..values import canonical_municipality, parse_date
from .client import LLMClient
from .prompts import PROMPT_VERSION, build_system_prompt, build_user_message, load_fewshot


def classify_document(db: Database, settings: Settings, client: LLMClient, doc_id: str,
                      system_prompt: str | None = None) -> str:
    """Returns 'extracted' or 'error'."""
    doc = db.get_document(doc_id)
    current = db.current_text(doc_id)
    if doc is None or current is None:
        db.log(doc_id, "classify", "error", "No document or no preprocessed text")
        return "error"
    system_prompt = system_prompt or build_system_prompt(load_fewshot(settings.fewshot_file))
    db.log(doc_id, "classify", "started",
           f"provider={settings.llm_provider} model={client.model} prompt={PROMPT_VERSION} text_version={current['version']}")
    try:
        result = client.extract(system_prompt, build_user_message(current["text"], settings.llm_max_chars), EXTRACTION_TOOL)
        extraction = canonicalize(LLMExtraction.model_validate(result.data))
        if doc["explicit_municipality"]:
            extraction.municipality = FieldValue(value=canonical_municipality(doc["explicit_municipality"]))
        if extraction.doc_type == DocType.UNCERTAIN:
            raise ValueError("Categoria incerta: supervisione tecnica richiesta")
        if extraction.doc_type in CORE_TYPES:
            missing = [key for key in FIELDS if not getattr(extraction, key).value]
            if missing or not parse_date(extraction.date.value):
                raise ValueError("Supervisione tecnica richiesta: campi mancanti o illeggibili: "
                                 + ", ".join(missing or ["date"]))
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_url=False)
        details = ", ".join(f"{'.'.join(map(str, e['loc']))}: {e['type']}" for e in errors)
        db.log(doc_id, "classify", "error", f"Malformed model response: {details}")
        return "error"
    except Exception as exc:  # API errors, missing tool call, ...
        db.log(doc_id, "classify", "error", f"{type(exc).__name__}: {exc}")
        return "error"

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
    db.update_inferred_municipality(doc_id, canonical_municipality(extraction.municipality.value))
    db.log(doc_id, "classify", "extracted", f"model={client.model} type={record.doc_type.value} latency_ms={result.latency_ms}")
    return "extracted"


def classify_all(db: Database, settings: Settings, client: LLMClient, *, force: bool = False,
                 limit: int | None = None) -> dict[str, int]:
    docs = db.documents_to_classify(client.model, PROMPT_VERSION, force=force)
    if limit:
        docs = docs[:limit]
    system_prompt = build_system_prompt(load_fewshot(settings.fewshot_file))
    results = {"extracted": 0, "error": 0}
    for doc in docs:
        results[classify_document(db, settings, client, doc["doc_id"], system_prompt)] += 1
    return results
