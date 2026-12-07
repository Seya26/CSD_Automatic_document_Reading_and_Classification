# CSD_Automatic_document_Reading_and_Classification  
Complex Systems Design's project exam.  
Università di Camerino, A.Y 2026/2027  
_Developed by: Pietro La Riccia, Alessandro Scagnetti, Seya Andronache_

## Provare un PDF con Docker Compose

Per classificare con Gemini, impostare queste due righe nel file locale `.env`
(si può creare da `.env.example`) e inserire la propria chiave dopo il segno uguale.

```dotenv
ALBO_LLM_PROVIDER=gemini
GEMINI_API_KEY=
```

Gemini riceve il testo preprocessato dell'atto e gli esempi configurati nel prompt.
Il PDF resta locale. Il modello è configurabile con `GEMINI_MODEL`.
Per tornare a Ollama basta impostare `ALBO_LLM_PROVIDER=ollama` e ripetere il comando.

Con Docker Desktop avviato, dalla radice del repository:

```powershell
docker compose run --rm --build pipeline process-file /app/data/prova_pdf/DOC_0001.pdf --municipality "Comune di Pesaro"
```

Il PDF deve trovarsi in `data/prova_pdf`. Compose avvia PostgreSQL 18 e, solo
con il provider Ollama, prepara il modello locale. Monta la cartella `data` in
`/app/data`. Il database PostgreSQL del container si chiama `adrc` e risiede
nel volume `postgres-data`, separato da eventuali installazioni Windows.
Lo schema viene installato al primo avvio su volume vuoto.
Per verificare gli atti archiviati:

```powershell
docker compose exec postgres psql -U postgres -d adrc -c "SELECT d.id, d.categoria, coalesce(b.numero_delibera,t.numero_determinazione,o.numero_ordinanza) AS numero_atto, d.data_atto FROM archivio_comunale.documenti d LEFT JOIN archivio_comunale.delibere b ON b.documento_id=d.id LEFT JOIN archivio_comunale.determinazioni t ON t.documento_id=d.id LEFT JOIN archivio_comunale.ordinanze o ON o.documento_id=d.id ORDER BY d.id DESC LIMIT 5;"
```

Per stampare in JSON l'ultimo file acquisito e i record collegati (documento,
tabella di dettaglio, eventuali luoghi/firmatari ed email):

```powershell
docker compose run --rm --build pipeline log-last-file-json

.\.venv\Scripts\python.exe -m albo log-last-file-json
```

Le chiavi del JSON corrispondono ai nomi delle tabelle e delle colonne; il
contenuto binario del PDF è escluso.

## Creare il database ADRC

Dalla radice del repository, con PostgreSQL avviato (versione verificata: 18)
e `psql` nel PATH, eseguire:

```sh
psql -X -h localhost -U postgres -d postgres -f database/crea_adrc.psql
```

Su Windows, se PowerShell non trova `psql`, usare il percorso di
`bin\psql.exe` della propria installazione. Il ruolo deve poter creare database.
Lo script crea il database `adrc`, applica `database/schema.sql` e verifica
le tabelle di `archivio_comunale` e la funzione `acquisisci_file`.
Si può rilanciare su un archivio già inizializzato per verificarlo conservando i dati.
Le modifiche future a uno schema già installato richiederanno una migrazione.

## Collegare l'app Python

La pipeline usa SQLite per testo, estrazioni e log. Il comando esplicito
`archive-postgres` copia i PDF acquisiti in `adrc.archivio_comunale`
e pubblica le schede di delibere, determinazioni, ordinanze e documenti di categoria `Altro`.
Oggetto e data di emissione sono in `documenti.oggetto` e `documenti.data_atto`.
Per la categoria `Altro`, l'AI propone una `altro.sottocategoria` in italiano, ad esempio `Matrimonio`.
I tre valori possono essere nulli. Per aggiornare un archivio esistente eseguire `database/migra_altro.sql`.
Le schede vengono riesaminate se cambia il testo, il modello o la versione del prompt.
Il campo `documenti.ente` usa le diciture istituzionali, ad esempio `Comune di Pesaro`,
`Regione Marche` e `Provincia di Pesaro e Urbino`.
Per un archivio esistente eseguire `database/migra_provenienza.sql` e
`database/migra_revisione.sql` oppure rilanciare `database/crea_adrc.psql`.
La tabella `buste_firmate` collega ogni P7M al PDF interno.
La colonna `file_originali.da_revisionare` indica se il PDF attende una scheda
pubblicabile. La pipeline la azzera dopo una pubblicazione riuscita.
Per recuperare le buste dei documenti precedenti, reimportare i P7M originali.
Il PDF interno rimane la base della deduplicazione.

Con Python 3.11 o successivo, su Windows dalla radice del repository:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[postgres]"
.\.venv\Scripts\python.exe -m albo archive-postgres --check
```

Su Linux e macOS usare `python3 -m venv .venv` e `.venv/bin/python`
come interprete nei comandi successivi. Il controllo stampa
`PostgreSQL: adrc.archivio_comunale`.

Per usare Gemini da Python, impostare `$env:ALBO_LLM_PROVIDER = "gemini"` e
`$env:GEMINI_API_KEY` nella sessione PowerShell. Il file `.env` è letto da Docker
Compose. Per usare Ollama in locale, avviarlo e impostare il provider a `ollama`.
Il terminale mostra il testo estratto in numero
di pagine e caratteri, la categoria proposta, i campi e l'esito in PostgreSQL.

```powershell
.\.venv\Scripts\python.exe -m albo process-file "D:\esempi\atto.pdf"
```

Se `--municipality` non viene fornito, il comune viene estratto dal PDF e
registrato dopo la classificazione. È possibile specificarlo come override.

Per i PDF con almeno tre pagine il primo passaggio usa la prima e l'ultima.
La pipeline legge le pagine intermedie quando mancano campi specifici di un'ordinanza o manca l'esito del voto principale di una delibera, quando la categoria
resta incerta o quando i campi obbligatori o le citazioni richiedono altro contesto.
Il log elenca i campi dell'ordinanza mancanti nel primo tentativo. Le prescrizioni
devono corrispondere ai passaggi del testo in ordine, salvo gli spazi e gli a capo.
Una parafrasi richiede una seconda lettura o, sul testo completo, la revisione.
Per le delibere, se anche nel testo integrale manca il voto sulla proposta principale,
`esito_votazione` resta nullo. La sola votazione sull'immediata eseguibilità non lo valorizza.
Se le pagine esterne sono vuote, passa direttamente al testo integrale.
SQLite conserva il testo delle pagine elaborate per riutilizzarlo anche con OCR.
Il log `expanded` riporta il motivo del passaggio al documento completo.
Il secondo passaggio invia il testo integrale, soggetto alla finestra di contesto del modello.

Per archiviare i PDF di una cartella locale su Windows:

```powershell
.\.venv\Scripts\python.exe -m albo ingest-local --dir 'D:\cartella-dei-pdf'
.\.venv\Scripts\python.exe -m albo preprocess
.\.venv\Scripts\python.exe -m albo classify
.\.venv\Scripts\python.exe -m albo archive-postgres
```

`ingest-local` importa tutti i PDF direttamente contenuti nella cartella;
il comune viene ricavato da ciascun PDF durante la classificazione. Si può
usare `--municipality` per assegnare un valore comune a tutti i file importati.

La connessione usa localhost, porta 5432, utente postgres e database
adrc. Per cambiare i parametri usare PGHOST, PGPORT, PGUSER
e PGDATABASE. La password viene richiesta nel terminale.

Dopo `preprocess` e `classify`, ripetere
`archive-postgres`. Il comando riusa gli originali a parità di SHA-256,
segnala le schede archiviate successivamente modificate e richiede una
riconciliazione manuale per sostituire una scheda già pubblicata.

Per aggiornare un archivio esistente, eseguire nel database `adrc` lo script `database/migra_numeri_delibere.sql`. Trasferisce i numeri storici delle delibere nella tabella di dettaglio. Numero documento, classifica, organo ed esito vengono completati quando disponibili in una nuova estrazione. Con Docker lo script di inizializzazione viene eseguito solo su volumi vuoti.

## Seguire la pipeline

Gli eventi compaiono nel terminale durante il lavoro e restano in SQLite in `processing_log`.
Per leggere gli ultimi eventi di un documento:

```powershell
docker compose run --rm pipeline logs --doc-id fe108ba88cb8 --limit 25
```

Per rileggere tutti gli eventi dell'ultima esecuzione su Windows:

```powershell
.\.venv\Scripts\python.exe -m albo logs --last-run
```

Per ciascun tentativo il log mostra pagine, caratteri inviati, categoria proposta,
valore e citazione restituiti dal modello, eventuale normalizzazione ed esito
dei controlli eseguiti. Le proposte scartate si possono consultare nello stesso
modo di quelle accettate. Per le esecuzioni precedenti a questa versione
usare `logs --doc-id`: i dettagli disponibili sono quelli registrati all'epoca.

La fase `classify` registra provider, modello e versione del prompt all'inizio della richiesta,
poi categoria e latenza alla risposta. Lo stato `cached` indica il riuso di una predizione.
Per ripetere la chiamata su un singolo PDF, aggiungere `--force` a `process-file`.
La classificazione verifica le citazioni dei campi principali. Se il controllo fallisce,
la proposta resta in SQLite per la revisione e PostgreSQL acquisisce il file.
L'archivio mostra separatamente l'esito del PDF e della scheda. `process-file`
restituisce il codice di uscita 1 se la scheda richiede revisione.

Il riferimento per il campione ADRC ? in `tests/fixtures/adrc_attesi.json`.
Le etichette riportano ente, tipo, numero e data dell'atto. Gli atti citati e
le date di pubblicazione sono esclusi dal riferimento.

Al primo avvio su un database precedente, la pipeline copia le predizioni esistenti nella tabella
`extractions`, comprese quelle segnalate dal vecchio validatore. Le esportazioni e l'archivio usano
l'ultima estrazione del documento. PostgreSQL richiede la versione corrente del prompt
per pubblicare una scheda. Le vecchie annotazioni rimangono nel database storico.
