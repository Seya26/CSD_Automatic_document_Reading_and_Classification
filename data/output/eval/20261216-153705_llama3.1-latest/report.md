# Valutazione della classificazione

- Esecuzione: `a47e59bdc9f2437486e65c5e5c5aa987` del 2026-12-16T14:20:44+00:00
- Modello: ollama / llama3.1:latest, prompt cls-v1
- Ground truth: ground_truth.csv
- Documenti valutati: 543
- Latenza media / mediana: 1631 ms / 1473 ms
- Documenti riletti per intero: 0
- Previsioni riutilizzate (senza --force): 0
- Token in ingresso / in uscita: 774510 / 32759

## Classificazione (LLM)

| Misura | Valore |
|---|---|
| Accuracy su tutti i documenti | 97.6% (530/543) |
| Copertura (documenti decisi) | 100.0% (543/543) |
| Accuracy sui decisi | 97.6% |
| Macro-F1 | 93.8% |
| UNCERTAIN | 0 (0.0%) |
| NO_RESPONSE | 0 (0.0%) |

| Categoria | Precision | Recall | F1 | Documenti veri | Previsti |
|---|---|---|---|---|---|
| DELIBERATION | 99.2% | 100.0% | 99.6% | 124 | 125 |
| DETERMINATION | 100.0% | 100.0% | 100.0% | 200 | 200 |
| ORDINANCE | 93.8% | 100.0% | 96.8% | 182 | 194 |
| OTHER | 100.0% | 64.9% | 78.7% | 37 | 24 |

Matrice di confusione (righe = categoria vera, colonne = categoria prevista):

| Vero \ Previsto | DELIBERATION | DETERMINATION | ORDINANCE | OTHER | UNCERTAIN | NO_RESPONSE |
|---|---|---|---|---|---|---|
| DELIBERATION | 124 | 0 | 0 | 0 | 0 | 0 |
| DETERMINATION | 0 | 200 | 0 | 0 | 0 | 0 |
| ORDINANCE | 0 | 0 | 182 | 0 | 0 | 0 |
| OTHER | 1 | 0 | 12 | 24 | 0 | 0 |
