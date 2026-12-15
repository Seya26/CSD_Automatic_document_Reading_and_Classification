"""Classification metrics with the standard library only."""
from __future__ import annotations

import statistics

from .ground_truth import LABELS

UNCERTAIN, NO_RESPONSE = "UNCERTAIN", "NO_RESPONSE"
COLUMNS = (*LABELS, UNCERTAIN, NO_RESPONSE)

def _ratio(num: int, den: int) -> float | None:
    return num / den if den else None


def classification_metrics(gold: list[str], predicted: list[str]) -> dict:
    """UNCERTAIN and NO_RESPONSE count as errors. Precision and recall are 0 when undefined (0/0)."""
    n = len(gold)
    correct = sum(g == p for g, p in zip(gold, predicted))
    decided = sum(p in LABELS for p in predicted)
    decided_correct = sum(g == p for g, p in zip(gold, predicted) if p in LABELS)
    confusion = {g: {column: 0 for column in COLUMNS} for g in LABELS}
    for g, p in zip(gold, predicted):
        confusion[g][p] += 1
    per_class = {}
    for label in LABELS:
        tp = confusion[label][label]
        support = sum(confusion[label].values())
        predicted_as = sum(confusion[g][label] for g in LABELS)
        precision = tp / predicted_as if predicted_as else 0.0
        recall = tp / support if support else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per_class[label] = {"precision": precision, "recall": recall, "f1": f1,
                            "support": support, "predicted": predicted_as}
    # Macro-F1 averages the categories present in the gold labels or in the predictions.
    used = [label for label in LABELS if per_class[label]["support"] or per_class[label]["predicted"]]
    return {
        "n": n,
        "correct": correct,
        "accuracy": _ratio(correct, n),
        "decided": decided,
        "coverage": _ratio(decided, n),
        "accuracy_on_decided": _ratio(decided_correct, decided),
        "uncertain": predicted.count(UNCERTAIN),
        "uncertain_rate": _ratio(predicted.count(UNCERTAIN), n),
        "no_response": predicted.count(NO_RESPONSE),
        "no_response_rate": _ratio(predicted.count(NO_RESPONSE), n),
        "per_class": per_class,
        "macro_f1": statistics.fmean(per_class[label]["f1"] for label in used) if used else None,
        "confusion": confusion,
    }


def runtime_metrics(rows: list[dict]) -> dict:
    latencies = [row["latency_ms"] for row in rows if row["latency_ms"] is not None]
    inputs = [row["input_tokens"] for row in rows if row["input_tokens"] is not None]
    outputs = [row["output_tokens"] for row in rows if row["output_tokens"] is not None]
    return {
        "latency_ms_mean": statistics.fmean(latencies) if latencies else None,
        "latency_ms_median": statistics.median(latencies) if latencies else None,
        "expanded_to_full_text": sum(row["expanded"] for row in rows),
        "reused_predictions": sum(row["reused"] for row in rows),
        "input_tokens": sum(inputs) if inputs else None,
        "output_tokens": sum(outputs) if outputs else None,
    }
