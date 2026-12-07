"""Classification and extraction with the LLM (Gantt task 33)."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from pydantic import ValidationError

from ..config import Settings, resolve_raw_pdf
from ..db import Database
from ..pipeline_log import proposal_details
from ..preprocessing.extract import first_page_native_text
from ..preprocessing.normalize import normalize_text
from ..preprocessing.store import preprocess_document
from ..schema import FieldValue, EXTRACTION_TOOL, LLMExtraction, OutputRecord, Provenance, canonicalize
from ..taxonomy import CORE_TYPES, FIELDS, ORDINANCE_FIELDS, DocType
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
        if not quote:
            issues.append(f"{key}: il modello non ha fornito una citazione")
        elif quote not in normalized:
            issues.append(f"{key}: citazione non trovata nel testo esaminato")
        elif key == "municipality" and quote not in outside_subject:
            issues.append(f"{key}: citazione presente soltanto nell'oggetto")
        elif key == "number":
            number = _NUMBER_SEPARATOR.sub(r"\1", _quote_text(field.value))
            quoted = _NUMBER_SEPARATOR.sub(r"\1", quote)
            if not re.search(rf"(?<![\w/]){re.escape(number)}(?![\w/])", quoted):
                issues.append(f"{key}: numero non presente nella citazione")
        elif key == "date":
            found = all_dates(quote)
            if field.value not in found:
                detail = "date riconosciute: " + ", ".join(found) if found else "nessuna data riconosciuta"
                issues.append(f"{key}: data non presente nella citazione ({detail})")

    if extraction.doc_type == DocType.ORDINANCE and extraction.prescrizioni.value:
        # Distinct operative passages may be separated by a blank line. Every
        # passage must occur literally, in order, ignoring only PDF whitespace.
        source = " ".join(text.split())
        offset = 0
        for index, passage in enumerate(extraction.prescrizioni.value.split("\n\n"), start=1):
            passage = " ".join(passage.split())
            position = source.find(passage, offset)
            if position < 0:
                issues.append(f"prescrizioni: passaggio {index} non trovato testualmente nell'ordine indicato")
                break
            offset = position + len(passage)

    # A number followed by "del <date>" in the heading ties that date to the act.
    number_quote = _evidence_quote(extraction.number.evidence)
    if extraction.date.value and number_quote and number_quote in normalized:
        marked_date = re.search(r"\bdel\s+(?=\d)(.*)", number_quote)
        if marked_date and (dates := all_dates(marked_date[1])) and extraction.date.value != dates[0]:
            issues.append("date: diversa dalla data indicata accanto al numero dell'atto")
    return issues


def document_evidence_issues(extraction, text, doc, settings) -> list[str]:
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
    return evidence_issues(
        extraction, text, manual_issuer=manual_issuer, native_issuer_header=native_issuer_header,
    )


def _assess(extraction, text, doc, settings, preview):
    """Return the decision reason and the evidence checks, if performed."""
    if extraction.doc_type == DocType.UNCERTAIN:
        return "Categoria incerta: supervisione tecnica richiesta", None
    if preview and extraction.doc_type == DocType.DELIBERATION and not extraction.esito_votazione.value:
        return "Delibera: cercare il voto sulla proposta principale nelle pagine interne", None
    missing = [key for key in FIELDS if not getattr(extraction, key).value]
    if extraction.doc_type in CORE_TYPES and (missing or not parse_date(extraction.date.value)):
        return "Supervisione tecnica richiesta: campi mancanti o illeggibili: " + ", ".join(missing or ["date"]), None
    issues = document_evidence_issues(extraction, text, doc, settings)
    reasons = []
    if preview and extraction.doc_type == DocType.ORDINANCE:
        absent = [key for key in ORDINANCE_FIELDS if not getattr(extraction, key).value]
        if absent:
            reasons.append("Campi da cercare nelle pagine interne: " + ", ".join(absent))
    if issues:
        reasons.append("Citazioni da verificare: " + "; ".join(issues))
    return " | ".join(reasons) or None, issues


def classify_document(db: Database, settings: Settings, client: LLMClient, doc_id: str,
                      system_prompt: str | None = None) -> str:
    """Returns 'extracted' or 'error'."""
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
        text = current["text"]
        prompt = system_prompt
        if preview:
            text = smart_truncate(text, settings.llm_max_chars)
            prompt += ("\nOnly the first and last pages are provided. If the category cannot be determined,"
                       " return UNCERTAIN to request the remaining pages.")
        pages = f"1 e {current['n_pages']}" if preview else f"tutte ({current['n_pages']})"
        db.log(doc_id, "classify", "started",
               f"Pagine: {pages} | Caratteri inviati: {len(text)}/{len(current['text'])} | "
               f"{settings.llm_provider} / {client.model} | Prompt {PROMPT_VERSION} | Testo v{current['version']}",
               details={"attempt": attempt})
        try:
            result = client.extract(prompt, build_user_message(text), EXTRACTION_TOOL)
            extraction = canonicalize(LLMExtraction.model_validate(result.data))
        except ValidationError as exc:
            fields = ", ".join(".".join(map(str, err["loc"])) for err in exc.errors(include_input=False))
            reason = f"Malformed model response: {fields}"
            if not preview:
                db.log(doc_id, "classify", "error", reason, details={"attempt": attempt})
                return "error"
        except Exception as exc:
            db.log(doc_id, "classify", "error", f"{type(exc).__name__}: {exc}", details={"attempt": attempt})
            return "error"
        else:
            if doc["explicit_municipality"]:
                extraction.municipality = FieldValue(value=canonical_municipality(doc["explicit_municipality"]))
            else:
                extraction.municipality.value = canonical_municipality(extraction.municipality.value)
            reason, issues = _assess(extraction, text, doc, settings, preview)
            db.log(doc_id, "classify", "proposal", f"Risposta ricevuta in {result.latency_ms} ms",
                   details=proposal_details(attempt, result, extraction, issues, doc["explicit_municipality"]))
            if not reason or (not preview and issues):
                break
            if not preview:
                db.log(doc_id, "classify", "error", reason, details={"attempt": attempt})
                return "error"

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
    if issues:
        db.log(doc_id, "classify", "error", reason, details={"attempt": attempt})
        return "error"
    db.update_inferred_municipality(doc_id, extraction.municipality.value)
    db.log(doc_id, "classify", "extracted", f"Categoria confermata: {record.doc_type.value}",
           details={"attempt": attempt})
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
