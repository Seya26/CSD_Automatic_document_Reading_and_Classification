"""Streamlit app: human review queue (Gantt task 35) and ground-truth annotation (tasks 20-22)."""
from __future__ import annotations

import html
import json

import pymupdf
import pandas as pd
import streamlit as st

from albo.config import get_settings
from albo.db import Database
from albo.evaluation import evaluate
from albo.review_queue import apply_review, final_records
from albo.taxonomy import FIELDS, DocType

import style as ui

st.set_page_config(page_title="Albo pretorio · revisione", page_icon="📄", layout="wide")

LABELS = {"municipality": "Comune", "number": "Numero", "date": "Data dell'atto", "subject": "Oggetto"}
TYPES = [t.value for t in DocType]
LABELS["doc_type"] = "Tipo di atto"

# Plain-language explanation of each validator code (the validator's own message is the fallback).
ISSUE_TEXT = {
    "uncertain_type": "Il modello non è riuscito a decidere il tipo di atto.",
    "low_confidence": "Il modello non è abbastanza sicuro di questo valore.",
    "missing_evidence": "Manca il passaggio del testo che giustifica il valore.",
    "evidence_not_found": "Il passaggio citato non compare nel testo: il valore potrebbe essere inventato.",
    "value_not_in_evidence": "Il valore non è contenuto nel passaggio che lo giustifica.",
    "missing_value": "Valore obbligatorio per questo tipo di atto, ma non trovato.",
    "bad_format": "Il valore non ha un formato valido.",
    "bad_length": "La lunghezza dell'oggetto non è plausibile.",
    "date_in_future": "La data dell'atto è nel futuro.",
    "date_after_publication": "La data dell'atto è successiva alla data di pubblicazione.",
    "date_from_cited_act": "La data sembra riferita a un altro atto citato nel testo.",
    "declared_type_mismatch": "Il tipo trovato è diverso da quello dichiarato dall'albo.",
    "municipality_mismatch": "Il comune nel testo è diverso da quello dell'albo.",
}
STAT_LABELS = {"documents": "Documenti", "with_text": "Con testo estratto", "predicted": "Classificati",
               "to_review": "Da rivedere", "ground_truth": "Annotati"}
FIELD_COLUMNS = {"predicted": "Estratti", "correct": "Corretti", "ground_truth_present": "Presenti nel testo",
                 "precision": "Precisione", "recall": "Copertura"}


@st.cache_resource
def get_db() -> Database:
    return Database(get_settings().db_path)


# ---------------------------------------------------------------- helpers
def show_pdf(path: str, key: str) -> None:
    with pymupdf.open(path) as pdf:
        page_no = st.number_input("Pagina", 1, len(pdf), 1, key=f"page_{key}") if len(pdf) > 1 else 1
        st.image(pdf[page_no - 1].get_pixmap(dpi=110).tobytes("png"))


def document_view(db: Database, doc_id: str, snippets: list[str | None] = ()) -> None:
    doc = db.get_document(doc_id)
    ui.meta(doc)
    ui.sheet(db.current_text(doc_id)["text"], snippets)
    with st.expander("Mostra il PDF originale"):
        show_pdf(doc["raw_path"], doc_id)


# ---------------------------------------------------------------- review
def page_review(db: Database, reviewer: str) -> None:
    queue = db.review_queue()
    if not queue:
        ui.empty_state("Coda vuota", "Tutti i documenti classificati sono stati accettati o rivisti. "
                       "Quando lanci una nuova classificazione, quelli dubbi compaiono qui.")
        return
    municipalities = sorted({r["municipality"] for r in queue})
    chosen = st.sidebar.multiselect("Filtra per comune", municipalities, default=municipalities)
    queue = [r for r in queue if r["municipality"] in chosen]
    if not queue:
        ui.empty_state("Nessun documento per questi filtri", "Aggiungi un comune dal filtro nella barra laterale.")
        return
    labels = {
        r["doc_id"]: f"{r['doc_id']} · {r['municipality']} · {json.loads(r['record_json'])['doc_type']}"
        for r in queue
    }
    ui.counter(len(queue), "documenti da rivedere" if len(queue) != 1 else "documento da rivedere")
    doc_id = st.selectbox("Documento", list(labels), format_func=labels.get, label_visibility="collapsed")
    row = next(r for r in queue if r["doc_id"] == doc_id)
    record, issues = json.loads(row["record_json"]), json.loads(row["issues_json"])

    left, right = st.columns([3, 2], gap="large")
    with left:
        evidence = [record.get("type_evidence")] + [record[f]["evidence"] for f in FIELDS]
        document_view(db, doc_id, evidence)
    with right:
        fixing = st.session_state.get(f"fix_{doc_id}", False)
        if issues:
            st.markdown('<p class="panel-title">Cosa controllare</p>', unsafe_allow_html=True)
            for issue in issues:
                name = LABELS.get(issue["field"], issue["field"])
                st.markdown(f'<div class="issue"><span><b>{name}</b>: {ISSUE_TEXT.get(issue["code"], issue["message"])}</span></div>',
                            unsafe_allow_html=True)
        if not fixing:
            st.markdown('<p class="panel-title" style="margin-top:1rem">Il sistema ha letto</p>', unsafe_allow_html=True)
            ui.proposal("Tipo di atto", ui.TYPE_NAMES.get(record["doc_type"], record["doc_type"]),
                        record.get("type_evidence"))
            for name in FIELDS:
                field = record[name]
                ui.proposal(LABELS[name], field["value"], field["evidence"], flagged=name in record["fields_to_review"])
            ok, no = st.columns(2)
            if ok.button("OK, è corretto", type="primary", width="stretch", key=f"ok_{doc_id}"):
                if not reviewer:
                    st.error("Inserisci il tuo nome nella barra laterale.")
                else:
                    apply_review(db, doc_id=doc_id, prediction_id=row["id"], reviewer=reviewer, action="approve")
                    st.rerun()
            if no.button("No, correggi", width="stretch", key=f"no_{doc_id}"):
                st.session_state[f"fix_{doc_id}"] = True
                st.rerun()
        else:
            st.markdown('<p class="panel-title" style="margin-top:1rem">Correggi i campi</p>', unsafe_allow_html=True)
            with st.form(f"review_{doc_id}"):
                doc_type = st.selectbox("Tipo di atto", TYPES, index=TYPES.index(record["doc_type"]), key=f"{doc_id}_type")
                values: dict[str, str] = {}
                for name in FIELDS:
                    label = LABELS[name] + ("  (da controllare)" if name in record["fields_to_review"] else "")
                    widget = st.text_area if name == "subject" else st.text_input
                    values[name] = widget(label, record[name]["value"] or "", key=f"{doc_id}_{name}")
                save, discard = st.columns(2)
                do_save = save.form_submit_button("Salva correzione", type="primary", width="stretch")
                do_discard = discard.form_submit_button("Scarta documento", width="stretch")
            if st.button("Torna indietro", key=f"back_{doc_id}"):
                st.session_state[f"fix_{doc_id}"] = False
                st.rerun()
            if do_save or do_discard:
                if not reviewer:
                    st.error("Inserisci il tuo nome nella barra laterale.")
                    return
                if do_discard:
                    action = "discard"
                else:
                    changed = doc_type != record["doc_type"] or any(
                        (values[f].strip() or None) != record[f]["value"] for f in FIELDS
                    )
                    action = "correct" if changed else "approve"
                apply_review(db, doc_id=doc_id, prediction_id=row["id"], reviewer=reviewer, action=action,
                             doc_type=doc_type, values=values)
                st.rerun()


# ---------------------------------------------------------------- annotation
def page_annotate(db: Database, annotator: str) -> None:
    only_todo = st.sidebar.checkbox("Solo documenti da annotare", value=True)
    docs = db.documents_to_annotate() if only_todo else [d for d in db.list_documents() if db.current_text(d["doc_id"])]
    if not docs:
        ui.empty_state("Tutto annotato", "Non ci sono documenti in attesa di annotazione. "
                       "Togli il filtro nella barra laterale per rivedere quelli già annotati.")
        return
    done = {g["doc_id"] for g in db.all_ground_truth()}
    labels = {d["doc_id"]: f"{'Annotato · ' if d['doc_id'] in done else ''}{d['doc_id']} · {d['municipality']}" for d in docs}
    ui.counter(len(done), f"annotati · {len(docs)} nella lista")
    doc_id = st.selectbox("Documento", list(labels), format_func=labels.get, label_visibility="collapsed")
    existing = db.get_ground_truth(doc_id)
    evidence_old = json.loads(existing["evidence_json"]) if existing and existing["evidence_json"] else {}

    left, right = st.columns([3, 2], gap="large")
    with left:
        document_view(db, doc_id)
    with right:
        st.markdown('<p class="panel-title">Annotazione</p>', unsafe_allow_html=True)
        with st.form(f"annotate_{doc_id}"):
            current_type = existing["doc_type"] if existing else DocType.OTHER.value
            doc_type = st.selectbox("Tipo di atto", TYPES[:-1], index=TYPES[:-1].index(current_type), key=f"a_{doc_id}_type")
            st.caption("Il tipo \"incerto\" non è ammesso nella ground truth: se il dubbio è reale, decidete insieme.")
            values, evidence = {}, {}
            for name in FIELDS:
                widget = st.text_area if name == "subject" else st.text_input
                values[name] = widget(LABELS[name], (existing[name] if existing else "") or "", key=f"a_{doc_id}_{name}")
                evidence[name] = st.text_input(f"Evidenza · {LABELS[name].lower()}", evidence_old.get(name, ""),
                                               key=f"a_{doc_id}_{name}_ev")
            submitted = st.form_submit_button("Salva annotazione", type="primary", width="stretch")
        if submitted:
            if not annotator:
                st.error("Inserisci il tuo nome nella barra laterale.")
                return
            if DocType(doc_type) in (DocType.DELIBERATION, DocType.DETERMINATION, DocType.ORDINANCE):
                missing = [LABELS[f] for f in FIELDS if not values[f].strip()]
                if missing:
                    st.warning("Campi vuoti: " + ", ".join(missing) + " (salvati come assenti).")
            db.upsert_ground_truth(
                doc_id=doc_id, doc_type=doc_type, annotator=annotator,
                evidence={k: v.strip() for k, v in evidence.items() if v.strip()},
                **{f: values[f].strip() or None for f in FIELDS},
            )
            st.rerun()


# ---------------------------------------------------------------- metrics
def page_metrics(db: Database) -> None:
    st.markdown('<p class="panel-title">Stato della pipeline</p>', unsafe_allow_html=True)
    stats = db.stats()
    cols = st.columns(len(stats))
    for col, (name, value) in zip(cols, stats.items()):
        col.metric(STAT_LABELS.get(name, name.replace("_", " ")), value)

    st.markdown('<p class="panel-title" style="margin-top:1.8rem">Valutazione sulla ground truth</p>', unsafe_allow_html=True)
    municipalities = db.municipalities()
    c1, c2 = st.columns(2)
    only = c1.selectbox("Solo questo comune (test held-out)", [None] + municipalities, format_func=lambda x: x or "—")
    exclude = c2.selectbox("Escludi questo comune (sviluppo)", [None] + municipalities, format_func=lambda x: x or "—")
    report = evaluate(db, only=only, exclude=exclude)
    overall = report["overall"]
    if not overall.get("n"):
        ui.empty_state("Ancora niente da misurare", "Servono documenti con annotazione e con una previsione del modello.")
    else:
        fmt = lambda x: "n/d" if x is None else f"{x:.1%}"
        m = st.columns(4)
        m[0].metric("Accuratezza tipo", fmt(overall["classification_accuracy"]))
        m[1].metric("Precisione campi", fmt(overall["field_precision_micro"]))
        m[2].metric("Accettati senza revisione", fmt(overall["straight_through_rate"]))
        m[3].metric("Corretti tra gli accettati", fmt(overall["straight_through_precision"]))
        st.dataframe(pd.DataFrame(overall["fields"]).T.rename(index=LABELS, columns=FIELD_COLUMNS), width="stretch")
        st.caption("Matrice di confusione (righe = ground truth, colonne = predizione)")
        st.dataframe(pd.DataFrame(report["confusion_matrix"]).T, width="stretch")
        for title, key in (("Per comune", "by_municipality"), ("Per tipo di documento", "by_document_type")):
            st.caption(title)
            frame = pd.DataFrame(
                {k: {c: v[c] for c in ("n", "classification_accuracy", "field_precision_micro", "straight_through_rate")}
                 for k, v in report[key].items()}
            ).T
            st.dataframe(frame, width="stretch")

    st.markdown('<p class="panel-title" style="margin-top:1.8rem">Esporta</p>', unsafe_allow_html=True)
    records = final_records(db)
    payload = "\n".join(json.dumps(r, ensure_ascii=False) for r in records)
    st.download_button(f"Record finali ({len(records)}) · JSON Lines", payload, "final_records.jsonl", "application/jsonl", type="primary")


# ---------------------------------------------------------------- main
PAGES = {
    "Coda di revisione": ("Coda di revisione",
                          "Controlla i documenti su cui il sistema non è sicuro. Il testo evidenziato è quello che ha usato per decidere."),
    "Annotazione": ("Annotazione ground truth",
                    "Annota guardando solo il documento. La previsione del modello non è visibile, per non influenzarti."),
    "Metriche": ("Metriche", "Quanto lavoro risparmia il sistema e quanto sono corrette le sue risposte."),
}


def main() -> None:
    ui.inject()
    db = get_db()
    st.sidebar.markdown('<div class="brand">Albo pretorio<small>Lettura e classificazione degli atti</small></div>',
                        unsafe_allow_html=True)
    st.sidebar.write("")
    mode = st.sidebar.radio("Sezione", list(PAGES), label_visibility="collapsed")
    st.sidebar.write("")
    person = st.sidebar.text_input("Il tuo nome", key="person", placeholder="Nome e cognome",
                                   help="Serve per registrare chi ha rivisto o annotato ogni documento.")
    ui.page_head(*PAGES[mode])
    if mode == "Coda di revisione":
        page_review(db, person.strip())
    elif mode == "Annotazione":
        page_annotate(db, person.strip())
    else:
        page_metrics(db)


main()
