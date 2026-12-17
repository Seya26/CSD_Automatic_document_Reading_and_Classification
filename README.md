# CSD_Automatic_document_Reading_and_Classification  
Complex Systems Design's project exam.  
Università di Camerino, A.Y 2026/2027  
_Developed by: Pietro La Riccia, Alessandro Scagnetti, Seya Andronache_

## Cosa fa

La pipeline legge gli atti dell'albo pretorio (PDF oppure P7M firmati) e, con un
modello linguistico (Ollama in locale oppure Gemini), ne indica la **categoria**:

| Categoria | Significato |
|---|---|
| `DELIBERATION` | delibera di Giunta o di Consiglio |
| `DETERMINATION` | determinazione (determina) di un dirigente |
| `ORDINANCE` | ordinanza del Sindaco o di un dirigente |
| `OTHER` | qualsiasi altro documento (avvisi, bandi, concorsi, pubblicazioni, ...) |

Per ogni documento il modello restituisce tre valori: la categoria (`doc_type`),
una frase copiata parola per parola dal documento che la giustifica
(`type_evidence`, massimo 200 caratteri) e quanto è sicuro (`type_confidence`).

### Come lavora, passo per passo

1. **Acquisizione**: il file viene copiato in `data/work/raw`. Da un P7M si estrae il
   PDF interno. Lo stesso PDF (stesso SHA-256) viene salvato una volta sola.
2. **Lettura del testo**: testo del PDF oppure OCR (Tesseract) per le scansioni.
   Codice fiscale, IBAN, email e telefono vengono sostituiti da tag; i nomi di
   persona no. Per i PDF di almeno tre pagine si leggono prima solo la prima e
   l'ultima pagina.
3. **Classificazione**:
   - se sulla prima e ultima pagina il modello dà una risposta non valida, la
     pipeline rilegge il documento per intero;
   - ogni risposta valida viene salvata;
   - la pipeline controlla se la frase citata compare davvero nel testo
     (`trovata`, `non trovata`, `assente`): l'esito va nel log e non blocca il
     salvataggio.
4. **Revisione umana**: il modello **propone** soltanto. Ogni documento va
   confermato o corretto da una persona dall'interfaccia web (vedi sotto):
   l'ultima parola è sempre dell'umano.
   - In `data/work/albo.db` la colonna `documents.human_reviewed` (0/1) dice se
     la decisione c'è; la tabella `reviews` conserva lo storico (proposta del
     modello, categoria scelta, revisore, nota, data, riaperture).
   - La categoria scelta decide la cartella in `data/output/classified/` (il PDF
     viene spostato se la persona corregge), `export-final` e PostgreSQL.
   - Se il modello riclassifica un documento già revisionato, la nuova proposta
     viene salvata ma non cambia la decisione.
5. **Archivio PostgreSQL** (solo con `process-file` e `archive-postgres`): il PDF
   va in `file_originali`; dopo la revisione umana viene creata una riga in
   `documenti` con la categoria scelta (`delibera`, `determinazione`,
   `ordinanza`, `Altro`). Finché la revisione manca il file resta con
   `da_revisionare = true`: basta rilanciare `archive-postgres` dopo aver
   revisionato. `process-file` su un documento non ancora revisionato non è un
   errore: stampa la categoria proposta e "in attesa di revisione umana".

### Dove stanno i file

| Percorso | Contenuto | In git? |
|---|---|---|
| `data/input/inbox/` | i documenti nuovi da classificare: si svuota da sola | no |
| `data/input/eval/eval_pdf/` | i PDF/P7M della valutazione (non vengono mai tolti) | no |
| `data/input/eval/ground_truth.csv` | le categorie corrette (contiene nomi di privati) | no |
| `data/input/eval/ground_truth_backup.csv` | il CSV prima di togliere i documenti messi da parte (ognuna delle tre cartelle sotto ha le sue righe in `ground_truth_rows.csv`) | no |
| `data/input/eval/ocr_pending/` | documenti senza testo (scansioni, immagini PNG), tolti dalla valutazione finché manca l'OCR | no |
| `data/input/eval/duplicates/` | copie identiche di un altro documento della valutazione | no |
| `data/input/eval/unsupported/` | formati che la pipeline non legge (es. `.rtf`) | no |
| `data/work/albo.db` | database SQLite: documenti, testi, classificazioni, log | no |
| `data/work/raw/` | copie interne dei PDF acquisiti | no |
| `data/output/classified/<CATEGORIA>/` | i PDF classificati, divisi per categoria | no |
| `data/output/eval/<data-ora>_<modello>/` | risultati di ogni valutazione | solo `report.md` e `metrics.json` |
| `data/output/final_records.jsonl` | record finali scritti da `export-final` | no |

In breve: `input/` contiene ciò che si dà alla pipeline, `work/` lo stato interno
(si può rigenerare rilanciando i comandi), `output/` i risultati.

Chi ha ancora la vecchia struttura (`data/work/albo.db`, `data/raw/`, `data/eval/`,
`data/classified/`) non deve fare nulla: al primo comando la pipeline sposta questi
file nelle nuove cartelle e lo segnala. I PDF dei documenti già acquisiti vengono
ritrovati anche dopo lo spostamento. I file di input invece vanno spostati a mano
in `data/input/`, oppure si indica il loro percorso con `--dir` e `--gold`.

`predictions.csv` non va in git perché riporta le frasi citate dai documenti,
che possono contenere nomi di persone.

### Dove sta il codice

```
src/albo/
  cli.py, __main__.py   comandi da terminale (python -m albo ...)
  config.py             impostazioni lette dalle variabili d'ambiente
  pipeline.py           un PDF dall'inizio alla fine (comando process-file)
  review.py             revisione umana: conferma o correzione della categoria
  core/                 database SQLite, schema del record, categorie, date e nomi degli enti, log
  ingestion/            1. acquisizione (cartella locale, albi online, buste P7M)
  preprocessing/        2. lettura del testo, OCR, pseudonimizzazione
  llm/                  3. classificazione con il modello (prompt e client Ollama/Gemini)
  output/               4. cartelle per categoria e archivio PostgreSQL
  ui/                   interfaccia web (Streamlit)
  evaluation/           confronto con la ground truth e metriche
database/
  schema.sql, crea_adrc.psql   creazione del database PostgreSQL
  migrations/                  aggiornamenti per database creati con versioni precedenti
  query/                       query di consultazione
config/                        albi da scaricare ed esempi few-shot
tests/                         test automatici (pytest)
```

## Installazione (Windows, senza Docker)

Con Python 3.11 o successivo, dalla cartella del progetto:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[postgres,dev]"
```

Installare e avviare [Ollama](https://ollama.com), poi scaricare il modello:

```powershell
ollama pull qwen3:4b
```

## Scegliere il modello

Il modello si sceglie con alcune variabili. Ci sono due modi:

- **solo per la finestra di PowerShell aperta**:

  ```powershell
  $env:ALBO_LLM_PROVIDER = "ollama"       # ollama oppure gemini
  $env:OLLAMA_MODEL = "llama3.1:latest"   # nome esatto come in "ollama list"
  ```

- **in modo stabile**, nel file `.env` nella cartella del progetto (copiarlo da
  `.env.example`). Il file è letto sia da Python sia da Docker:

  ```dotenv
  ALBO_LLM_PROVIDER=ollama
  OLLAMA_MODEL=qwen3:4b
  ```

Se una variabile è impostata in PowerShell, vale quella e non `.env`.

| Variabile | Scopo | Predefinito |
|---|---|---|
| `ALBO_LLM_PROVIDER` | `ollama` oppure `gemini` | `ollama` |
| `OLLAMA_MODEL` | modello Ollama | `qwen3:4b` |
| `GEMINI_MODEL` | modello Gemini | `gemini-3.5-flash-lite` |
| `GEMINI_API_KEY` | chiave di Gemini (solo nel `.env`, mai in git) | — |

Il modello in uso compare nel log di ogni classificazione, ad esempio
`ollama / qwen3:4b | Prompt cls-v2`.

## 1. Classificare

**Tutta la cartella** (consigliato per la demo):

```powershell
.\.venv\Scripts\python.exe -m albo ingest-local --dir data\input\eval\eval_pdf
.\.venv\Scripts\python.exe -m albo preprocess
.\.venv\Scripts\python.exe -m albo classify
```

Alla fine `classify` stampa un riepilogo come
`{'classified': 19, 'error': 1}`:

- `classified`: categoria proposta, in attesa di revisione umana;
- `error`: nessuna risposta valida; il documento viene ritentato al prossimo `classify`.

Dopo la classificazione ogni PDF viene copiato nella cartella della sua categoria,
`data/output/classified/<CATEGORIA>/` (`DELIBERATION`, `DETERMINATION`, `ORDINANCE`,
`OTHER`), con il nome del file originale (`.p7m` diventa `.pdf`). Se
il documento viene riclassificato in un'altra categoria, la copia vecchia viene
rimossa. La cartella si cambia con `ALBO_CLASSIFIED_DIR`.

**Inbox**: la cartella `data/input/inbox` è quella dove mettere i documenti nuovi.

```powershell
.\.venv\Scripts\python.exe -m albo ingest-local --dir data\input\inbox
.\.venv\Scripts\python.exe -m albo preprocess
.\.venv\Scripts\python.exe -m albo classify
```

Quando un documento è stato copiato nella cartella della sua categoria, il file
viene tolto dall'inbox. I file in errore (non leggibili,
senza testo, senza una risposta valida dal modello) restano lì e vengono ritentati
alla prossima esecuzione. Un file rimesso nell'inbox dopo essere già stato
classificato viene tolto senza richiamare il modello. Il file viene tolto solo se
è ancora identico a quello acquisito. Le altre cartelle, come `eval_pdf`, non
vengono mai svuotate. L'inbox si cambia con `ALBO_INBOX_DIR`.

**Interfaccia web**: la stessa cosa si può fare dal browser.

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[ui]"   # solo la prima volta
.\.venv\Scripts\python.exe -m albo ui
```

Si apre `http://localhost:8501`:
- la pagina principale mostra i file dell'inbox con il loro stato, e il pulsante
  **Classifica tutti** esegue acquisizione, lettura del testo e classificazione;
- nel menu a sinistra c'è una pagina per ogni categoria (Deliberations,
  Determinations, Ordinances, Other) con le anteprime dei documenti,
  ognuno con l'etichetta **To review**, **Reviewed** o **Corrected**, e il
  numero di documenti ancora da revisionare;
- **Open** mostra il documento accanto alla proposta del modello (categoria,
  confidenza, frase citata) e al pannello di revisione: si conferma la proposta
  o si sceglie un'altra categoria, con una nota facoltativa. Una decisione si
  può riaprire con **Reopen review**;
- il nome del revisore si imposta nella barra laterale (all'inizio è il nome
  utente di Windows) e viene salvato con ogni decisione.

**Un solo documento**, con archiviazione in PostgreSQL:

```powershell
.\.venv\Scripts\python.exe -m albo process-file data\input\eval\eval_pdf\CM_0001.pdf
```

Se PostgreSQL non è attivo, la classificazione resta comunque salvata in
`data/work/albo.db` e il comando termina segnalando l'errore dell'archivio.
`--municipality "Comune di Pesaro"` salva l'ente come metadato (il modello non
lo estrae).

### Quando il modello viene richiamato

Ogni classificazione viene aggiunta a `data/work/albo.db` senza cancellare le
precedenti: lo storico permette di confrontare modelli e prompt diversi. La
pipeline usa sempre l'**ultima** classificazione con lo stesso testo, lo stesso
modello e la stessa versione del prompt (`cls-v2`).

- Senza `--force` un documento già classificato non viene rimandato al modello.
- Con `--force` (`classify --force`, `process-file --force`, `evaluate --force`)
  il modello viene richiamato e si aggiunge una nuova riga allo storico.
- Cambiando modello o prompt, i documenti vengono riclassificati anche senza `--force`.

## 2. Vedere le classificazioni

**Tabella riassuntiva** (una riga per documento: file, categoria proposta,
eventuale "DA VERIFICARE", revisione umana, frase citata). Incollare tutto il blocco in PowerShell:

```powershell
@'
import json, sqlite3
c = sqlite3.connect("data/work/albo.db")
query = """SELECT d.original_name, d.needs_review, e.record_json,
                  (SELECT r.doc_type FROM reviews r WHERE r.doc_id = d.doc_id AND d.human_reviewed = 1
                   AND r.doc_type IS NOT NULL ORDER BY r.id DESC LIMIT 1)
           FROM documents d
           JOIN extractions e ON e.id = (SELECT MAX(id) FROM extractions
                                         WHERE doc_id = d.doc_id AND prompt_version = 'cls-v2')
           ORDER BY d.original_name"""
for name, review, record, human in c.execute(query):
    r = json.loads(record)
    print(f"{name:<25} {r['doc_type']:<14} {'DA VERIFICARE' if review else '':<14} "
          f"{('umano: ' + human) if human else 'non revisionato':<24} {r['type_evidence']}")
'@ | .\.venv\Scripts\python.exe -
```

**Dettaglio di ogni passaggio** (pagine lette, categoria, citazione, esito del
controllo della citazione, latenza):

```powershell
.\.venv\Scripts\python.exe -m albo logs --last-run
.\.venv\Scripts\python.exe -m albo logs --doc-id fe108ba88cb8 --limit 25
```

`expanded` indica il passaggio al testo completo, `cached` il riuso di una
classificazione già salvata.

**File da consegnare**: `export-final` scrive `data/output/final_records.jsonl`, una riga
JSON per **documento revisionato da una persona** (gli altri non sono ancora finali).
`doc_type` è la categoria scelta dalla persona; la proposta del modello è in
`review.proposed_doc_type`, insieme a revisore, data e nota (schema `3.1`).
`stats` riporta quanti documenti sono stati revisionati (`reviewed`).

```powershell
.\.venv\Scripts\python.exe -m albo export-final
```

## 3. Valutare

La valutazione confronta le categorie del modello con quelle corrette della
ground truth:

```powershell
.\.venv\Scripts\python.exe -m albo evaluate
```

Senza opzioni usa `data/input/eval/eval_pdf` e `data/input/eval/ground_truth.csv`;
per un'altra cartella o un altro CSV si usano `--dir` e `--gold`.

Per ogni riga del CSV il comando trova il file corrispondente, lo classifica con
la pipeline vera (riutilizzando le classificazioni già salvate, salvo `--force`)
e alla fine stampa un riepilogo con la cartella dei risultati.

| Opzione | Effetto |
|---|---|
| `--split dev` / `--split test` | valuta solo le righe con quel valore nella colonna `split` |
| `--out <cartella>` | cartella dei risultati (predefinita `data/output/eval/<data-ora>_<modello>`) |
| `--force` | richiama il modello per tutti i documenti |

### Formato della ground truth

CSV esportato da Excel (UTF-8, con o senza BOM), separatore `;` oppure `,`.
Intestazione attuale:

```
id,comune,file,file_originale,document_type,etichetta_originale,issuing_authority,act_number,adoption_date,subject,estensione,url_fonte
```

La valutazione misura solo la classificazione, quindi legge poche colonne:

- `file` (es. `CM_0001.pdf`): il nome del file in `--dir`; l'estensione
  (`.pdf`, `.p7m` o `.pdf.p7m`) e maiuscole/minuscole non contano. Se manca si
  usa `id`. File mancanti o presenti due volte vengono segnalati e la riga viene saltata.
- `document_type`: la categoria corretta, `delibera`, `determinazione` o
  `determina`, `ordinanza`, `altro` (oppure `DELIBERATION`, `DETERMINATION`,
  `ORDINANCE`, `OTHER`). Un valore sconosciuto ferma il comando indicando la riga.
- `comune` (facoltativa) e `split` (facoltativa, `dev` o `test`). Tutte le
  altre colonne vengono ignorate.
- Il vecchio formato (`file_code`, `doc_type`, `source_municipality`) è ancora accettato.
- Righe vuote ignorate, spazi rimossi, cella vuota = valore assente.

## 4. Leggere le metriche

Ogni valutazione crea una cartella `data/output/eval/<data-ora>_<modello>/` con:

- `report.md`: tabelle e matrice di confusione (aprirlo con l'anteprima Markdown di PyCharm);
- `predictions.csv`: una riga per documento, apribile in Excel (categoria vera,
  prevista, corretto sì/no, citazione, pagine lette, latenza);
- `metrics.json`: le stesse misure per altri programmi.

Per aprire i risultati dell'ultima valutazione:

```powershell
$ultima = Get-ChildItem data\output\eval -Directory | Sort-Object LastWriteTime | Select-Object -Last 1
notepad "$($ultima.FullName)\report.md"
start "$($ultima.FullName)\predictions.csv"
```

### Significato delle misure

Un documento per cui non si ottiene una categoria valida (testo non leggibile o
risposta del modello non valida) non entra nelle metriche: viene segnalato con
`ATTENZIONE` alla fine e nella sezione "Righe non valutate" del report, e viene
ritentato alla valutazione successiva.

- **Accuracy**: quanti documenti hanno la categoria giusta.
- **Precision** di una categoria: tra i documenti messi in quella categoria,
  quanti lo erano davvero. **Recall**: tra i documenti veri di quella categoria,
  quanti sono stati trovati. **F1**: media armonica delle due (0 se non definita).
- **Macro-F1**: media degli F1 delle categorie presenti, così le categorie rare
  pesano quanto quelle frequenti.
- **Matrice di confusione**: righe = categoria vera, colonne = categoria
  prevista; i numeri sulla diagonale sono i successi.
- **Latenza** media e mediana per documento (somma dei tentativi) e **token**
  totali, se il provider li fornisce.

## Con Docker Compose

Con Docker Desktop avviato, dalla cartella del progetto. La cartella `data` è
montata nel container come `/app/data`; provider e modello si impostano nel `.env`.

```powershell
docker compose run --rm --build pipeline process-file /app/data/input/eval/eval_pdf/CM_0001.pdf
docker compose run --rm pipeline evaluate
```

Compose avvia PostgreSQL 18 (database `adrc` nel volume `postgres-data`) e, con
Ollama, scarica il modello indicato in `OLLAMA_MODEL`. Per vedere gli atti archiviati:

```powershell
docker compose exec postgres psql -U postgres -d adrc -c "SELECT d.id, d.categoria, d.ente, f.nome_originale, f.da_revisionare FROM archivio_comunale.file_originali f LEFT JOIN archivio_comunale.documenti d ON d.id=f.documento_id ORDER BY f.id DESC LIMIT 5;"
```

## PostgreSQL senza Docker

Per creare il database `adrc`, con PostgreSQL 18 avviato e `psql` nel PATH (su
Windows, altrimenti, usare il percorso di `bin\psql.exe`):

```sh
psql -X -h localhost -U postgres -d postgres -f database/crea_adrc.psql
```

Controllo del collegamento e archiviazione di tutti i documenti classificati:

```powershell
.\.venv\Scripts\python.exe -m albo archive-postgres --check
.\.venv\Scripts\python.exe -m albo archive-postgres
.\.venv\Scripts\python.exe -m albo log-last-file-json
```

La connessione usa localhost, porta 5432, utente `postgres`, database `adrc`
(modificabili con `PGHOST`, `PGPORT`, `PGUSER`, `PGDATABASE`); la password viene
chiesta nel terminale. La pipeline scrive solo `file_originali`, `buste_firmate`
e `documenti` (categoria ed eventuale ente): le tabelle di dettaglio dello schema
(`delibere`, `determinazioni`, `ordinanze`, `altro`) restano vuote. Se un file è
già collegato a un documento di categoria diversa, il conflitto viene segnalato
senza sovrascrivere.

## Test

```powershell
.\.venv\Scripts\python.exe -m pytest
```

I test che richiedono un PostgreSQL usa-e-getta si attivano con
`$env:ALBO_TEST_POSTGRES = "1"`.
