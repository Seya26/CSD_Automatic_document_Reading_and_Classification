"""Rendering shared by the live pipeline and the SQLite log viewer."""
from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import uuid4

current_run = ContextVar("pipeline_run", default=None)
STAGES = {"ingest": "1/4 Acquisizione", "preprocess": "2/4 Lettura PDF",
          "classify": "3/4 Analisi AI", "archive": "4/4 Archivio", "review": "Revisione umana"}
STATUSES = {"started": "Inizio", "ok": "Completato", "completed": "Completato",
            "cached": "Già disponibile", "unchanged": "Già disponibile", "expanded": "Passaggio al testo completo",
            "proposal": "Risposta AI", "classified": "Classificazione completata",
            "uncertain": "Categoria incerta, da verificare", "filed": "Copiato nella cartella", "released": "Tolto dall'inbox",
            "confirmed": "Categoria confermata", "corrected": "Categoria corretta", "reopened": "Riaperta", "extracted": "Estrazione completata", "warning": "Attenzione",
            "error": "Errore", "skipped": "Saltato", "revalidated": "Riverificato"}


@contextmanager
def pipeline_run():
    token = current_run.set(uuid4().hex)
    try:
        yield
    finally:
        current_run.reset(token)


def proposal_details(attempt, result, extraction, quote_check, pages):
    """What the model proposed and whether its quote occurs in the text it received."""
    return {"attempt": attempt, "category": extraction.doc_type.value, "type_quote": extraction.type_evidence,
            "quote_check": quote_check, "pages": pages, "latency_ms": result.latency_ms, "usage": result.usage}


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
        lines.append(f"    Categoria {info['category']}  |  Citazione {quoted(info.get('type_quote'))}")
        if "quote_check" in info:
            lines.append(f"    Citazione nel testo: {info['quote_check']}  |  Pagine lette: {info['pages']}  |  "
                         f"Latenza: {info['latency_ms']} ms")
    return "\n".join(lines)
