# CSD_Automatic_document_Reading_and_Classification
Complex Systems Design project exam — Università di Camerino, A.Y. 2026/2027
_Developed by: Pietro La Riccia, Alessandro Scagnetti, Seya Andronache_

Classifies documents from Italian municipal notice boards (albo pretorio, PDF or signed P7M)
with an LLM (Ollama locally, or Gemini). A person confirms or corrects every proposal.

| Category | Meaning |
|---|---|
| `DELIBERATION` | council or executive resolution (delibera) |
| `DETERMINATION` | manager's decision (determina) |
| `ORDINANCE` | ordinance of the mayor or a manager |
| `OTHER` | anything else (notices, tenders, competitions, ...) |

For each document the model returns `doc_type`, `type_evidence` (a sentence quoted from the text,
max 200 chars) and `type_confidence`.

## How it works

1. **Ingest**: the file is copied to `data/work/raw`. The PDF is extracted from a P7M, and identical PDFs (same SHA-256) are stored once.
2. **Text**: the PDF's text is read, with OCR (Tesseract) for scans. Tax codes, IBANs, emails and phone numbers are replaced by tags. For PDFs of 3+ pages, only the first and last page are read at first.
3. **Classify**: if the model's answer is invalid, the whole document is read again. The quote is checked against the text, and the result is logged without blocking.
4. **Human review**: the model only *proposes*. The final category comes from the person reviewing it in the web UI. It decides the folder in `data/output/classified/`, `export-final` and PostgreSQL.
5. **PostgreSQL** (`process-file`, `archive-postgres`): the original goes into `file_originali`. A row in `documenti` is created only after human review; until then the file stays `da_revisionare = true`.

## Install (Windows)

Needs Python 3.11 or later and [Ollama](https://ollama.com).

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[ui,postgres,dev]"
ollama pull qwen3:4b
```

Configuration goes in `.env` (copy `.env.example`). PowerShell variables override it.

| Variable | Purpose | Default |
|---|---|---|
| `ALBO_LLM_PROVIDER` | `ollama` or `gemini` | `ollama` |
| `OLLAMA_MODEL` | Ollama model | `qwen3:4b` |
| `GEMINI_MODEL` | Gemini model | `gemini-3.5-flash-lite` |
| `GEMINI_API_KEY` | Gemini key (only in `.env`, never in git) | — |
| `ALBO_INBOX_DIR` | inbox folder | `data/input/inbox` |
| `ALBO_CLASSIFIED_DIR` | category folders | `data/output/classified` |

## Usage

Commands are run as `.\.venv\Scripts\python.exe -m albo <command>`; `python -m albo -h` lists them all.

**Web UI** (`albo ui`, at http://localhost:8501):
- **Inbox page**: upload PDF/P7M files (or copy them into `data/input/inbox`), then press **Classify all**.
- **Category pages**: open each document next to the model's proposal, then confirm it or pick another category. A decision can be reopened, and the reviewer name is set in the sidebar.

**Command line**:

```powershell
python -m albo ingest-local --dir data\input\inbox   # or any folder
python -m albo preprocess
python -m albo classify                              # --force to call the model again
python -m albo process-file path\to\file.pdf         # one file, including PostgreSQL
python -m albo export-final                          # reviewed documents -> data/output/final_records.jsonl
python -m albo logs --last-run                       # details of the last run
```

- Classified files are copied to `data/output/classified/<CATEGORY>/`.
- Inbox files are removed once their copy is there. Files that fail stay in the inbox and are retried on the next run. Other folders are never emptied.
- Predictions are cached per text, model and prompt version, so changing the model or prompt reclassifies. `--force` always calls the model.

## Evaluation

```powershell
python -m albo evaluate        # --split dev|test, --dir, --gold, --out, --force
```

- It reads the files in `data/input/eval/eval_pdf` and the labels in `data/input/eval/ground_truth.csv`.
- The CSV can use `,` or `;` as separator. It needs a `file` column and a `document_type` column (`delibera`, `determinazione`/`determina`, `ordinanza`, `altro`, or the English names). The `comune` and `split` columns are optional.
- Results go to `data/output/eval/<datetime>_<model>/`:
  - `report.md`: accuracy, per-class precision/recall/F1, macro-F1, confusion matrix, latency and tokens.
  - `predictions.csv`: one row per document. It is not committed, because it quotes the documents.
  - `metrics.json`
- Documents without a valid answer are left out of the metrics and listed in the report.

## Data layout

| Path | Content |
|---|---|
| `data/input/inbox/` | new documents to classify |
| `data/input/eval/` | evaluation PDFs and ground truth (contains personal data, not in git) |
| `data/work/albo.db` | SQLite: documents, text, predictions, reviews, log |
| `data/work/raw/` | internal copies of ingested PDFs |
| `data/output/` | category folders, evaluation results, final records |

## Code

```
src/albo/
  cli.py          commands (python -m albo ...)
  pipeline.py     one file end to end (process-file)
  review.py       human review
  core/           SQLite, record schema, categories, logging
  ingestion/      local folders, inbox, online notice boards, P7M
  preprocessing/  text extraction, OCR, pseudonymisation
  llm/            prompts and Ollama/Gemini clients
  output/         category folders, PostgreSQL archive
  ui/             Streamlit interface
  evaluation/     metrics and report
database/         PostgreSQL schema and migrations
config/           notice boards and few-shot examples
tests/            pytest
```

## Docker

```powershell
docker compose run --rm --build pipeline process-file /app/data/input/eval/eval_pdf/CM_0001.pdf
docker compose run --rm pipeline evaluate
```

- `data/` is mounted at `/app/data`, and the provider and model come from `.env`.
- Compose starts PostgreSQL 18 (database `adrc`) and, with Ollama, pulls `OLLAMA_MODEL`.

## PostgreSQL without Docker

```sh
psql -X -h localhost -U postgres -d postgres -f database/crea_adrc.psql
python -m albo archive-postgres --check   # then without --check to archive
```

- The connection uses `PGHOST`, `PGPORT`, `PGUSER` and `PGDATABASE` (default `localhost:5432`, user `postgres`, database `adrc`). The password is asked for in the terminal.
- Only `file_originali`, `buste_firmate` and `documenti` are written.

## Tests

```powershell
python -m pytest                       # $env:ALBO_TEST_POSTGRES = "1" to include PostgreSQL tests
```
