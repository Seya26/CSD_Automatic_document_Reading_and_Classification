"""Rendering shared by the live pipeline and the SQLite log viewer."""
from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import uuid4

from .taxonomy import FIELDS, record_fields

current_run = ContextVar("pipeline_run", default=None)
STAGES = {"ingest": "1/4 Acquisizione", "preprocess": "2/4 Lettura PDF",
          "classify": "3/4 Analisi AI", "archive": "4/4 Archivio"}
STATUSES = {"started": "Inizio", "ok": "Completato", "completed": "Completato",
            "cached": "Già disponibile", "unchanged": "Già disponibile", "expanded": "Passaggio al testo completo",
            "proposal": "Risposta AI", "extracted": "Estrazione completata", "warning": "Attenzione",
            "error": "Errore", "skipped": "Saltato", "revalidated": "Riverificato"}
LABELS = {"municipality": "Ente emittente", "number": "Numero", "date": "Data", "subject": "Oggetto"}


@contextmanager
def pipeline_run():
    token = current_run.set(uuid4().hex)
    try:
        yield
    finally:
        current_run.reset(token)


def proposal_details(attempt, result, extraction, issues, manual_issuer):
    """Keep the original model wording alongside the value used by the pipeline."""
    fields = {}
    for key in record_fields(extraction.doc_type):
        raw = result.data.get(key) or {}
        value = getattr(extraction, key).value
        if key == "municipality" and manual_issuer:
            check = "Ente impostato manualmente"
        elif not value:
            check = "Campo assente"
        elif issues is None or key not in (*FIELDS, "prescrizioni"):
            check = "Citazione non verificata"
        else:
            failures = [reason.partition(": ")[2] for reason in issues if reason.startswith(key + ": ")]
            check = "; ".join(failures) if failures else "Controllo superato"
            if key == "prescrizioni" and not failures:
                check = "Testo delle prescrizioni verificato"
        fields[key] = {"proposed": raw.get("value"), "value": value, "quote": raw.get("evidence"), "check": check}
    return {"attempt": attempt, "category": extraction.doc_type.value, "type_quote": result.data.get("type_evidence"),
            "latency_ms": result.latency_ms, "fields": fields}


def quoted(value):
    return json.dumps(value, ensure_ascii=False) if value is not None else "—"


def format_event(timestamp, doc_id, name, stage, status, message, details=None):
    info = details or {}
    identity = f"{name} ({doc_id})" if name else doc_id or "Pipeline"
    title = f"{timestamp}  {identity}  |  {STAGES.get(stage, stage)}  |  {STATUSES.get(status, status)}"
    if "attempt" in info:
        title += f"  |  Tentativo {info['attempt']}"
    lines = [title]
    if message:
        lines.append("    " + message)
    if "category" in info:
        lines.append(f"    Categoria {info['category']}  |  Citazione {quoted(info['type_quote'])}")
        absent = []
        for key, field in info["fields"].items():
            label = LABELS.get(key, key.replace("_", " ").capitalize())
            if field["proposed"] is None and field["value"] is None and field["quote"] is None:
                absent.append(label)
                continue
            lines.append(f"    {label}  |  {field['check']}")
            lines.append(f"      Proposta AI  {quoted(field['proposed'])}")
            if field["proposed"] != field["value"]:
                lines.append(f"      Valore usato  {quoted(field['value'])}")
            lines.append(f"      Citazione  {quoted(field['quote'])}")
        if absent:
            lines.append("    Campi assenti  " + ", ".join(absent))
    return "\n".join(lines)
