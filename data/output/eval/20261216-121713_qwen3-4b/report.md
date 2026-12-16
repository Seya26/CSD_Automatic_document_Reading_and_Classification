# Valutazione della classificazione

- Esecuzione: `241d540758434ab396db79f1276b1acb` del 2026-12-16T11:17:11+00:00
- Modello: ollama / qwen3:4b, prompt cls-v1
- Ground truth: Ground_truth_documenti_comunali.csv
- Documenti valutati: 20
- Latenza media / mediana: 1655 ms / 1014 ms
- Documenti riletti per intero: 0
- Previsioni riutilizzate (senza --force): 20
- Token in ingresso / in uscita: 27485 / 1574

## Classificazione (LLM)

| Misura | Valore |
|---|---|
| Accuracy su tutti i documenti | 100.0% (20/20) |
| Copertura (documenti decisi) | 100.0% (20/20) |
| Accuracy sui decisi | 100.0% |
| Macro-F1 | 100.0% |
| UNCERTAIN | 0 (0.0%) |
| NO_RESPONSE | 0 (0.0%) |

| Categoria | Precision | Recall | F1 | Documenti veri | Previsti |
|---|---|---|---|---|---|
| DELIBERATION | 100.0% | 100.0% | 100.0% | 5 | 5 |
| DETERMINATION | 100.0% | 100.0% | 100.0% | 5 | 5 |
| ORDINANCE | 100.0% | 100.0% | 100.0% | 5 | 5 |
| OTHER | 100.0% | 100.0% | 100.0% | 5 | 5 |

Matrice di confusione (righe = categoria vera, colonne = categoria prevista):

| Vero \ Previsto | DELIBERATION | DETERMINATION | ORDINANCE | OTHER | UNCERTAIN | NO_RESPONSE |
|---|---|---|---|---|---|---|
| DELIBERATION | 5 | 0 | 0 | 0 | 0 | 0 |
| DETERMINATION | 0 | 5 | 0 | 0 | 0 | 0 |
| ORDINANCE | 0 | 0 | 5 | 0 | 0 | 0 |
| OTHER | 0 | 0 | 0 | 5 | 0 | 0 |
