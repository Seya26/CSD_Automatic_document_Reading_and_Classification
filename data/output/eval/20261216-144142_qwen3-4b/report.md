# Valutazione della classificazione

- Esecuzione: `1822517367604e9c98f1aa89c7bae31a` del 2026-12-16T13:41:09+00:00
- Modello: ollama / qwen3:4b, prompt cls-v1
- Ground truth: ground_truth.csv
- Documenti valutati: 543
- Latenza media / mediana: 1231 ms / 1068 ms
- Documenti riletti per intero: 0
- Previsioni riutilizzate (senza --force): 543
- Token in ingresso / in uscita: 828176 / 45723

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
| DELIBERATION | 100.0% | 100.0% | 100.0% | 124 | 124 |
| DETERMINATION | 99.5% | 100.0% | 99.8% | 200 | 201 |
| ORDINANCE | 93.8% | 100.0% | 96.8% | 182 | 194 |
| OTHER | 100.0% | 64.9% | 78.7% | 37 | 24 |

Matrice di confusione (righe = categoria vera, colonne = categoria prevista):

| Vero \ Previsto | DELIBERATION | DETERMINATION | ORDINANCE | OTHER | UNCERTAIN | NO_RESPONSE |
|---|---|---|---|---|---|---|
| DELIBERATION | 124 | 0 | 0 | 0 | 0 | 0 |
| DETERMINATION | 0 | 200 | 0 | 0 | 0 | 0 |
| ORDINANCE | 0 | 0 | 182 | 0 | 0 | 0 |
| OTHER | 0 | 1 | 12 | 24 | 0 | 0 |

## Righe non valutate

- Riga 82: PS_0082.pdf ha lo stesso contenuto di PS_0053, riga ignorata
- Riga 132: PS_0133.pdf ha lo stesso contenuto di PS_0053, riga ignorata
