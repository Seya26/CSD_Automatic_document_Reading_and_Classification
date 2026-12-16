# Valutazione della classificazione

- Esecuzione: `47eca0b0404f46ba876b38b062abf42b` del 2026-12-15T17:07:44+00:00
- Modello: ollama / llama3.1:latest, prompt cls-v1
- Ground truth: Ground_truth_documenti_comunali.csv
- Documenti valutati: 20
- Latenza media / mediana: 1810 ms / 1118 ms
- Documenti riletti per intero: 0
- Previsioni riutilizzate (senza --force): 20
- Token in ingresso / in uscita: 25891 / 993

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
