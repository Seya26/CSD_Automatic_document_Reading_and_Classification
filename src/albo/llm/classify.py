"""Classification and extraction with the LLM (Gantt task 33)."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from pydantic import ValidationError

from ..config import Settings, resolve_raw_pdf
from ..db import Database
from ..preprocessing.extract import first_page_native_text
from ..preprocessing.normalize import normalize_text
from ..schema import FieldValue, EXTRACTION_TOOL, LLMExtraction, OutputRecord, Provenance, canonicalize
from ..taxonomy import CORE_TYPES, FIELDS, DocType
from ..values import all_dates, canonical_municipality, parse_date
from .client import LLMClient
from .prompts import PROMPT_VERSION, build_system_prompt, build_user_message, load_fewshot, smart_truncate


_SUBJECT = re.compile(
    r"(?ims)^[ \t]*oggetto\s*:.*?(?=\n\s*\n|\n[ \t]*(?:il |la )?(?:dirigente|sindaco|"
    r"responsabile|premesso|visto|considerato|determina|ordina|delibera)\b|\Z)"
)
_NUMBER_SEPARATOR = re.compile(r"\s*([/\-])\s*")


def _quote_text(value: str) -> str:
    return " ".join(value.casefold().split())


def _evidence_quote(value: str | None) -> str:
    # Some model outputs spell out a line break instead of returning a newline.
    return _quote_text(re.sub(r"\\[nrt]", " ", value or ""))


def evidence_issues(extraction: LLMExtraction, text: str, *, manual_issuer: bool = False,
                    native_issuer_header: str = "") -> list[str]:
    """Check that the primary fields are supported by the text sent to the model."""
    normalized = _quote_text(text)
    outside_subject = _quote_text(_SUBJECT.sub("\n\n", text))
    issues = []
    for key in FIELDS:
        if key == "municipality" and manual_issuer:
            continue
        field = getattr(extraction, key)
        if not field.value:
            continue
        quote = _evidence_quote(field.evidence)
        if key == "municipality" and quote and quote not in normalized and quote in native_issuer_header:
            continue
        if not quote or quote not in normalized:
            issues.append(f"{key}: citazione assente o non trovata")
        elif key == "municipality" and quote not in outside_subject:
            issues.append(f"{key}: citazione presente soltanto nell'oggetto")
        elif key == "number":
            number = _NUMBER_SEPARATOR.sub(r"\1", _quote_text(field.value))
            quoted = _NUMBER_SEPARATOR.sub(r"\1", quote)
            if not re.search(rf"(?<![\w/]){re.escape(number)}(?![\w/])", quoted):
                issues.append(f"{key}: numero non presente nella citazione")
        elif key == "date" and field.value not in all_dates(quote):
            issues.append(f"{key}: data non presente nella citazione")

    # A number followed by "del <date>" in the heading ties that date to the act.
    number_quote = _evidence_quote(extraction.number.evidence)
    if extraction.date.value and number_quote and number_quote in normalized:
        marked_date = re.search(r"\bdel\s+(?=\d)(.*)", number_quote)
        if marked_date and (dates := all_dates(marked_date[1])) and extraction.date.value != dates[0]:
            issues.append("date: diversa dalla data indicata accanto al numero dell'atto")
    return issues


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
        else:
            extraction.municipality.value = canonical_municipality(extraction.municipality.value)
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
    text = smart_truncate(current["text"], settings.llm_max_chars)
    manual_issuer = bool(doc["explicit_municipality"])
    native_issuer_header = ""
    quote = _evidence_quote(extraction.municipality.evidence)
    if not manual_issuer and extraction.municipality.value and quote and quote not in _quote_text(text):
        try:
            native_text = normalize_text(first_page_native_text(resolve_raw_pdf(doc["raw_path"], settings.raw_dir)))
            # The first page may interleave adjacent columns in the model's reading order.
            # Only the native text before the subject can corroborate an issuer citation.
            native_issuer_header = _quote_text(re.split(r"(?im)^oggetto\s*:", native_text, maxsplit=1)[0])
        except (OSError, RuntimeError, ValueError):
            pass
    issues = evidence_issues(
        extraction, text, manual_issuer=manual_issuer, native_issuer_header=native_issuer_header,
    )
    if issues:
        db.log(doc_id, "classify", "error", "Citazioni da verificare: " + "; ".join(issues))
        return "error"
    db.update_inferred_municipality(doc_id, extraction.municipality.value)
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
