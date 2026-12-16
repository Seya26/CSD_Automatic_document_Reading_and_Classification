"""`python -m albo evaluate`: run the real pipeline on labelled files and measure it."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from ..config import Settings
from ..core.db import Database, now
from ..ingestion.ingest import ingest_bytes
from ..llm.classify import classify_document, pages_read, quote_check, sent_text
from ..llm.client import LLMClient
from ..llm.prompts import PROMPT_VERSION, build_system_prompt, load_fewshot
from ..core.pipeline_log import current_run
from ..preprocessing.store import preprocess_document
from .ground_truth import GoldRow, index_files, read_ground_truth
from .metrics import NO_RESPONSE, classification_metrics, runtime_metrics
from .report import write_outputs


def _store_gold(db: Database, doc_id: str, row: GoldRow, filename: str) -> None:
    db.run(
        "INSERT INTO ground_truth (doc_id, file_code, filename, doc_type, source_municipality, split, notes,"
        " labelled_at) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(doc_id) DO UPDATE SET"
        " file_code=excluded.file_code, filename=excluded.filename, doc_type=excluded.doc_type,"
        " source_municipality=excluded.source_municipality, split=excluded.split, notes=excluded.notes,"
        " labelled_at=excluded.labelled_at",
        (doc_id, row.file_code, filename, row.doc_type, row.source_municipality, row.split, row.notes, now()),
    )


def _last_id(db: Database, table: str) -> int:
    # The table name is one of two constants of this module, never user input.
    return db.one(f"SELECT COALESCE(MAX(id), 0) FROM {table}")[0]


def _evaluate_document(db: Database, settings: Settings, client: LLMClient, doc_id: str, *,
                       force: bool, system_prompt: str) -> dict:
    """Preprocess and classify one document; return what the report needs about it."""
    first_event = _last_id(db, "processing_log")
    extraction = None
    reused = False
    if preprocess_document(db, settings, doc_id) != "error":
        current = db.current_text(doc_id)
        cached = db.latest_prediction(doc_id)
        if (not force and cached and cached["text_version"] == current["version"]
                and cached["model"] == client.model and cached["prompt_version"] == PROMPT_VERSION):
            extraction, reused = cached, True
            db.log(doc_id, "classify", "cached", f"Riutilizzata proposta {cached['id']} ({cached['model']})")
        else:
            first_extraction = _last_id(db, "extractions")
            classify_document(db, settings, client, doc_id, system_prompt)
            # Only a prediction saved by this execution, with the current model and prompt, counts.
            extraction = db.one(
                "SELECT * FROM extractions WHERE id>? AND doc_id=? AND model=? AND prompt_version=?"
                " ORDER BY id DESC LIMIT 1", (first_extraction, doc_id, client.model, PROMPT_VERSION),
            )

    events = db.q("SELECT status, details_json FROM processing_log WHERE id>? AND doc_id=? AND stage='classify'",
                  (first_event, doc_id))
    details = [json.loads(event["details_json"]) for event in events if event["details_json"]]
    timed = [item for item in details if "latency_ms" in item]
    if reused:
        usage = json.loads(extraction["usage_json"]) if extraction["usage_json"] else {}
        latency, usages = extraction["latency_ms"], [usage]
    else:
        latency = sum(item["latency_ms"] for item in timed) if timed else None
        usages = [item.get("usage") or {} for item in timed]

    if extraction is not None:
        text_row = db.one("SELECT * FROM text_versions WHERE doc_id=? AND version=?",
                          (doc_id, extraction["text_version"]))
        record = json.loads(extraction["record_json"])
        predicted, evidence = record["doc_type"], record.get("type_evidence")
        check = quote_check(evidence, sent_text(text_row, settings.llm_max_chars))
    else:
        text_row = db.current_text(doc_id)
        predicted, evidence, check = NO_RESPONSE, None, ""
    if reused:
        expanded = bool(text_row["scope"] == "full" and text_row["n_pages"] > 2)
    else:
        expanded = any(event["status"] == "expanded" for event in events)

    def tokens(key: str) -> int | None:
        values = [usage[key] for usage in usages if key in usage]
        return sum(values) if values else None

    return {
        "doc_id": doc_id,
        "extraction_id": extraction["id"] if extraction is not None else None,
        "predicted": predicted,
        "type_evidence": evidence,
        "citazione_trovata": check,
        "pagine_lette": pages_read(text_row) if text_row is not None else "",
        "tentativi": 0 if reused else sum(event["status"] == "started" for event in events),
        "latency_ms": latency,
        "input_tokens": tokens("input_tokens"),
        "output_tokens": tokens("output_tokens"),
        "expanded": expanded,
        "reused": reused,
    }


def default_out_dir(settings: Settings, model: str) -> Path:
    return settings.output_dir / "eval" / f"{datetime.now():%Y%m%d-%H%M%S}_{re.sub(r'[^\w.-]+', '-', model)}"


def run_evaluation(db: Database, settings: Settings, folder: Path, gold_path: Path, *, client: LLMClient,
                   split: str | None = None, out: Path | None = None, force: bool = False) -> dict:
    gold_rows = read_ground_truth(gold_path)
    if split:
        gold_rows = [row for row in gold_rows if row.split == split]
    if not gold_rows:
        raise ValueError("Nessuna riga da valutare" + (f" per lo split {split}" if split else ""))
    files = index_files(folder)
    run_id = current_run.get() or uuid4().hex
    started_at = now()
    system_prompt = build_system_prompt(load_fewshot(settings.fewshot_file))
    problems: list[str] = []
    seen_codes: set[str] = set()
    seen_docs: dict[str, str] = {}
    results: list[dict] = []

    for index, row in enumerate(gold_rows, start=1):
        key = row.file_code.casefold()
        if key in seen_codes:
            problems.append(f"Riga {row.line}: file_code {row.file_code} ripetuto, riga ignorata")
            continue
        seen_codes.add(key)
        matches = files.get(key, [])
        if len(matches) != 1:
            found = "nessun file" if not matches else "più file: " + ", ".join(p.name for p in matches)
            problems.append(f"Riga {row.line}: {row.file_code}: {found}, riga ignorata")
            continue
        path = matches[0]
        try:
            doc_id, _ = ingest_bytes(db, settings, path.read_bytes(), municipality=row.source_municipality or "",
                                     original_name=path.name)
        except (OSError, ValueError) as exc:
            problems.append(f"Riga {row.line}: {path.name}: {exc}, riga ignorata")
            continue
        if doc_id in seen_docs:
            problems.append(f"Riga {row.line}: {path.name} ha lo stesso contenuto di {seen_docs[doc_id]}, riga ignorata")
            continue
        seen_docs[doc_id] = row.file_code
        _store_gold(db, doc_id, row, path.name)
        print(f"[{index}/{len(gold_rows)}] {path.name}", flush=True)
        result = _evaluate_document(db, settings, client, doc_id, force=force, system_prompt=system_prompt)
        result.update(file_code=row.file_code, filename=path.name, gold=row.doc_type,
                      correct=result["predicted"] == row.doc_type, provider=settings.llm_provider,
                      model=client.model, prompt_version=PROMPT_VERSION)
        db.run(
            "INSERT OR REPLACE INTO eval_results (run_id, started_at, provider, model, prompt_version, doc_id,"
            " extraction_id, gold, predicted) VALUES (?,?,?,?,?,?,?,?,?)",
            (run_id, started_at, settings.llm_provider, client.model, PROMPT_VERSION, doc_id,
             result["extraction_id"], row.doc_type, result["predicted"]),
        )
        results.append(result)

    if not results:
        raise ValueError("Nessun documento valutato:\n" + "\n".join(problems))
    gold = [row["gold"] for row in results]
    summary = {
        "run": {"run_id": run_id, "started_at": started_at, "provider": settings.llm_provider,
                "model": client.model, "prompt_version": PROMPT_VERSION, "split": split,
                "gold_file": gold_path.name, "folder": str(folder), "force": force},
        "pipeline": classification_metrics(gold, [row["predicted"] for row in results]),
        "runtime": runtime_metrics(results),
        "problems": problems,
    }
    out = out or default_out_dir(settings, client.model)
    write_outputs(out, results, summary)
    _print_summary(summary, out)
    return summary


def _pct(value: float | None) -> str:
    return "n.d." if value is None else f"{value:.1%}"


def _print_summary(summary: dict, out: Path) -> None:
    pipeline, runtime = summary["pipeline"], summary["runtime"]
    print(f"\nValutazione {summary['run']['model']} / prompt {summary['run']['prompt_version']}: "
          f"{pipeline['n']} documenti")
    print(f"  Accuracy (tutti)        {_pct(pipeline['accuracy'])}  ({pipeline['correct']}/{pipeline['n']})")
    print(f"  Macro-F1                {_pct(pipeline['macro_f1'])}")
    print(f"  Copertura               {_pct(pipeline['coverage'])}  (accuracy sui decisi {_pct(pipeline['accuracy_on_decided'])})")
    print(f"  UNCERTAIN / NO_RESPONSE {pipeline['uncertain']} / {pipeline['no_response']}")
    print(f"  Riletti per intero      {runtime['expanded_to_full_text']}")
    if runtime["latency_ms_mean"] is not None:
        print(f"  Latenza media/mediana   {runtime['latency_ms_mean']:.0f} / {runtime['latency_ms_median']:.0f} ms")
    for problem in summary["problems"]:
        print(f"  ATTENZIONE: {problem}")
    print(f"Risultati in {out}")
