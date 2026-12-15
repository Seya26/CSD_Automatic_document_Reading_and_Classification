"""predictions.csv, metrics.json and report.md for one evaluation run."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from .ground_truth import LABELS
from .metrics import COLUMNS

CSV_COLUMNS = ("file_code", "filename", "doc_id", "gold", "predicted", "correct", "type_evidence",
               "citazione_trovata", "pagine_lette", "tentativi", "latency_ms", "provider", "model",
               "prompt_version")


def write_outputs(out: Path, rows: list[dict], summary: dict) -> None:
    out.mkdir(parents=True, exist_ok=True)
    # utf-8-sig and ';' so that Excel in Italian opens the file correctly.
    with (out / "predictions.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh, delimiter=";")
        writer.writerow(CSV_COLUMNS)
        for row in rows:
            values = {**row, "correct": "sì" if row["correct"] else "no"}
            writer.writerow(["" if values[column] is None else values[column] for column in CSV_COLUMNS])
    (out / "metrics.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "report.md").write_text(render_report(summary), encoding="utf-8")


def _pct(value: float | None) -> str:
    return "n.d." if value is None else f"{value:.1%}"


def _metrics_section(title: str, metrics: dict) -> list[str]:
    lines = [f"## {title}", "",
             "| Misura | Valore |", "|---|---|",
             f"| Accuracy su tutti i documenti | {_pct(metrics['accuracy'])} ({metrics['correct']}/{metrics['n']}) |",
             f"| Copertura (documenti decisi) | {_pct(metrics['coverage'])} ({metrics['decided']}/{metrics['n']}) |",
             f"| Accuracy sui decisi | {_pct(metrics['accuracy_on_decided'])} |",
             f"| Macro-F1 | {_pct(metrics['macro_f1'])} |",
             f"| UNCERTAIN | {metrics['uncertain']} ({_pct(metrics['uncertain_rate'])}) |",
             f"| NO_RESPONSE | {metrics['no_response']} ({_pct(metrics['no_response_rate'])}) |",
             "", "| Categoria | Precision | Recall | F1 | Documenti veri | Previsti |", "|---|---|---|---|---|---|"]
    for label in LABELS:
        item = metrics["per_class"][label]
        if not item["support"] and not item["predicted"]:
            lines.append(f"| {label} | n.d. | n.d. | n.d. | 0 | 0 |")
            continue
        lines.append(f"| {label} | {_pct(item['precision'])} | {_pct(item['recall'])} | {_pct(item['f1'])} "
                     f"| {item['support']} | {item['predicted']} |")
    lines += ["", "Matrice di confusione (righe = categoria vera, colonne = categoria prevista):", "",
              "| Vero \\ Previsto | " + " | ".join(COLUMNS) + " |",
              "|---|" + "---|" * len(COLUMNS)]
    for label in LABELS:
        lines.append(f"| {label} | " + " | ".join(str(metrics["confusion"][label][c]) for c in COLUMNS) + " |")
    return lines + [""]


def render_report(summary: dict) -> str:
    run, runtime = summary["run"], summary["runtime"]

    def ms(value):
        return "n.d." if value is None else f"{value:.0f} ms"

    lines = ["# Valutazione della classificazione", "",
             f"- Esecuzione: `{run['run_id']}` del {run['started_at']}",
             f"- Modello: {run['provider']} / {run['model']}, prompt {run['prompt_version']}",
             f"- Ground truth: {run['gold_file']}" + (f", split {run['split']}" if run["split"] else ""),
             f"- Documenti valutati: {summary['pipeline']['n']}",
             f"- Latenza media / mediana: {ms(runtime['latency_ms_mean'])} / {ms(runtime['latency_ms_median'])}",
             f"- Documenti riletti per intero: {runtime['expanded_to_full_text']}",
             f"- Previsioni riutilizzate (senza --force): {runtime['reused_predictions']}",
             f"- Token in ingresso / in uscita: {runtime['input_tokens'] or 'n.d.'} / "
             f"{runtime['output_tokens'] or 'n.d.'}", ""]
    lines += _metrics_section("Classificazione (LLM)", summary["pipeline"])
    if summary["problems"]:
        lines += ["## Righe non valutate", ""] + [f"- {problem}" for problem in summary["problems"]] + [""]
    return "\n".join(lines)
