"""End to end on synthetic documents: ingest -> preprocess -> classify (fake LLM)."""
import json

import pytest

from albo.ingestion import ingest_local
from albo.llm import classify_all
from albo.preprocessing import preprocess_all
from albo.schema import OutputRecord

from conftest import FakeClient, field, make_pdf

CAMERINO, MATELICA = "Comune di Camerino", "Comune di Matelica"

DOCS = {
    "d1": (CAMERINO, "Deliberazione di Giunta",
           "COMUNE DI CAMERINO\nDELIBERAZIONE DELLA GIUNTA COMUNALE\nN. 45 del 12/03/2025\n"
           "OGGETTO: Approvazione del piano triennale delle opere pubbliche 2025-2027.\n"
           "Vista la deliberazione n. 12 del 21/02/2025. LA GIUNTA COMUNALE DELIBERA di approvare il piano."),
    "d2": (CAMERINO, "Determinazione",
           "COMUNE DI CAMERINO\nDETERMINAZIONE DEL RESPONSABILE DEL SERVIZIO\nN. 210 del 03/04/2025\n"
           "OGGETTO: Affidamento del servizio di manutenzione del verde pubblico.\nIL RESPONSABILE DETERMINA di affidare il servizio."),
    "d3": (MATELICA, "Ordinanza",
           "COMUNE DI MATELICA\nORDINANZA SINDACALE\nN. 18 del 20/05/2025\n"
           "OGGETTO: Divieto di transito in via Roma per lavori di asfaltatura.\nIL SINDACO ORDINA il divieto di transito."),
    "d4": (MATELICA, "Avvisi",
           "COMUNE DI MATELICA\nAVVISO PUBBLICO\nSi comunica la chiusura degli uffici comunali il giorno 2 giugno per la festa nazionale."),
    "d5": (MATELICA, "Deliberazione di Consiglio",
           "COMUNE DI MATELICA\nDELIBERAZIONE DEL CONSIGLIO COMUNALE\nN. 7 del 10/01/2025\n"
           "OGGETTO: Approvazione del bilancio di previsione 2025.\nIl 15/01/2025 il bilancio è stato pubblicato. IL CONSIGLIO DELIBERA."),
}


def fake_model(user: str, *, misleading: bool = False) -> dict:
    if "N. 45 del 12/03/2025" in user:        # d1: all correct, high confidence
        return {"doc_type": "DELIBERATION", "type_evidence": "DELIBERAZIONE DELLA GIUNTA COMUNALE", "type_confidence": 0.98,
                "municipality": field("Comune di Camerino", r"COMUNE DI\nCAMERINO"),
                "number": field("45", "N. 45 del 12/03/2025"), "date": field("12/03/2025", "N. 45 del 12/03/2025"),
                "subject": field("Approvazione del piano triennale delle opere pubbliche 2025-2027.",
                                 "OGGETTO: Approvazione del piano triennale delle opere pubbliche 2025-2027.")}
    if "N. 210 del 03/04/2025" in user:       # d2: low confidence with a matching citation
        return {"doc_type": "DETERMINATION", "type_evidence": "DETERMINAZIONE DEL RESPONSABILE DEL SERVIZIO", "type_confidence": 0.96,
                "municipality": field("Comune di Camerino", "COMUNE DI CAMERINO"),
                "number": field("210", "N. 210 del 03/04/2025", 0.55), "date": field("03/04/2025", "N. 210 del 03/04/2025"),
                "subject": field("Affidamento del servizio di manutenzione del verde pubblico.",
                                 "OGGETTO: Affidamento del servizio di manutenzione del verde pubblico.")}
    if "N. 18 del 20/05/2025" in user:        # d3: optional invented evidence
        return {"doc_type": "ORDINANCE", "type_evidence": "ORDINANZA SINDACALE", "type_confidence": 0.97,
                "municipality": field("Comune di Matelica", "COMUNE DI MATELICA"),
                "number": field("18", "N. 18 del 20/05/2025"), "date": field("20/05/2025", "N. 18 del 20/05/2025"),
                "subject": (field("Chiusura del parco comunale", "OGGETTO: Chiusura del parco comunale per manutenzione")
                            if misleading else field("Divieto di transito in via Roma per lavori di asfaltatura.",
                                                      "OGGETTO: Divieto di transito in via Roma per lavori di asfaltatura."))}
    if "AVVISO PUBBLICO" in user:             # d4: OTHER, no fields
        none = field(None, None, 0.0)
        return {"doc_type": "OTHER", "type_evidence": "AVVISO PUBBLICO", "type_confidence": 0.95,
                "municipality": none, "number": none, "date": none, "subject": none,
                "sottocategoria": field("Chiusura uffici", "chiusura degli uffici comunali")}
    # d5: optionally propose the publication date despite a valid citation.
    return {"doc_type": "DELIBERATION", "type_evidence": "DELIBERAZIONE DEL CONSIGLIO COMUNALE", "type_confidence": 0.97,
            "municipality": field("Comune di Matelica", "COMUNE DI MATELICA"),
            "number": field("7", "N. 7 del 10/01/2025"), "date": (
                field("15/01/2025", "Il 15/01/2025 il bilancio") if misleading else
                field("10/01/2025", "N. 7 del 10/01/2025")
            ),
            "subject": field("Approvazione del bilancio di previsione 2025.", "OGGETTO: Approvazione del bilancio di previsione 2025.")}


def test_process_file_limits_work_to_selected_pdf(env, tmp_path, monkeypatch):
    from albo.cli import main

    settings, db = env
    folder = tmp_path / "uploads"
    folder.mkdir()
    path = make_pdf(folder / "delibera.pdf", DOCS["d1"][2])
    make_pdf(folder / "altro.pdf", DOCS["d2"][2])
    ingest_local(db, settings, folder, CAMERINO)
    assert {doc["original_name"] for doc in db.list_documents()} == {"delibera.pdf", "altro.pdf"}
    db.run("UPDATE documents SET original_name=NULL")  # previously imported PDFs
    archived = []
    monkeypatch.setattr("albo.llm.client.OllamaClient", lambda *args: FakeClient(fake_model))
    monkeypatch.setattr("albo.postgres_archive.archive", lambda db, *, doc_id: archived.append(doc_id))
    main(["process-file", str(path)])
    assert len(archived) == 1
    assert db.get_document(archived[0])["original_name"] == "delibera.pdf"
    assert db.latest_prediction(archived[0])["model"] == "fake-model"
    assert len(db.q("SELECT id FROM extractions")) == 1
    assert len(db.q("SELECT id FROM text_versions")) == 1


def test_ingest_local_infers_municipality_without_override(env, tmp_path):
    from albo.cli import main

    settings, db = env
    folder = tmp_path / "uploads"
    folder.mkdir()
    make_pdf(folder / "delibera.pdf", DOCS["d1"][2])

    main(["ingest-local", "--dir", str(folder)])

    document = db.list_documents()[0]
    assert document["municipality"] == ""
    assert preprocess_all(db, settings)["new"] == 1
    assert classify_all(db, settings, FakeClient(fake_model)) == {"extracted": 1, "error": 0}
    assert db.get_document(document["doc_id"])["municipality"] == "Comune di Camerino"


def build(env, tmp_path):
    settings, db = env
    ids = {}
    for key, (muni, declared, text) in DOCS.items():
        folder = tmp_path / "in" / muni
        folder.mkdir(parents=True, exist_ok=True)
        make_pdf(folder / f"{key}.pdf", text)
    for muni in (CAMERINO, MATELICA):
        folder = tmp_path / "in" / muni
        rows = ["filename,declared_type,published_at"]
        rows += [f"{k}.pdf,{d},2025-06-01" for k, (m, d, _) in DOCS.items() if m == muni]
        (folder / "metadata.csv").write_text("\n".join(rows), encoding="utf-8")
        ingest_local(db, settings, folder, muni)
    assert preprocess_all(db, settings)["new"] == 5
    for doc in db.list_documents():
        text = db.current_text(doc["doc_id"])["text"]
        key = next(k for k, v in DOCS.items() if v[2].splitlines()[1] in text and v[0] == doc["municipality"]
                   and v[2].splitlines()[-1][:25] in text.replace("\n", " ") or v[2][:60] in text)
        ids[key] = doc["doc_id"]
    return settings, db, ids


def test_full_flow(env, tmp_path):
    settings, db, ids = build(env, tmp_path)
    assert classify_all(db, settings, FakeClient(fake_model)) == {"extracted": 5, "error": 0}
    assert classify_all(db, settings, FakeClient(fake_model)) == {"extracted": 0, "error": 0}
    assert {record["doc_id"] for record in db.final_records()} == set(ids.values())
    for record in db.final_records():
        OutputRecord.model_validate(record)
        assert "status" not in record
    assert db.q("SELECT id FROM processing_log WHERE stage='classify' AND status='started'")
    assert db.q("SELECT id FROM processing_log WHERE stage='classify' AND status='extracted'")


def test_previous_predictions_imported_once(env, tmp_path):
    from albo.db import Database
    settings, db, ids = build(env, tmp_path)
    classify_all(db, settings, FakeClient(fake_model))
    with db.conn() as conn:
        conn.execute("ALTER TABLE extractions RENAME TO predictions")
        conn.execute("DROP INDEX idx_extractions_doc")
        conn.execute("ALTER TABLE predictions ADD COLUMN status TEXT DEFAULT 'needs_review'")
    for _ in range(2):
        upgraded = Database(settings.db_path)
        assert len(upgraded.final_records()) == len(ids)
        assert len(upgraded.q("SELECT id FROM extractions")) == len(ids)
        assert len(upgraded.q("SELECT id FROM predictions")) == len(ids)


def test_ingest_retry_restores_pdf(env, monkeypatch):
    from pathlib import Path
    from albo.ingestion.ingest import ingest_bytes
    import pytest

    settings, db = env
    data = b"%PDF-1.7\n"
    def fail_replace(*args):
        raise OSError("simulated write failure")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_replace)
        with pytest.raises(OSError):
            ingest_bytes(db, settings, data, municipality="Pesaro")
    assert db.list_documents() == []
    doc_id, created = ingest_bytes(db, settings, data, municipality="Pesaro")
    assert created
    stored = Path(db.get_document(doc_id)["raw_path"])
    for damaged in (None, b"partial"):
        if damaged is None:
            stored.unlink()
        else:
            stored.write_bytes(damaged)
        assert ingest_bytes(db, settings, data, municipality="") == (doc_id, False)
        assert stored.read_bytes() == data


def test_new_text_requires_new_prediction(env, tmp_path):
    settings, db, ids = build(env, tmp_path)
    client = FakeClient(fake_model)
    classify_all(db, settings, client)
    doc_id = next(iter(ids.values()))
    current = dict(db.current_text(doc_id))
    db.add_text_version(doc_id, **{k: current[k] for k in (
        "extractor", "extraction_method", "normalizer_version", "pseudonymised",
        "n_pages", "n_chars", "text_sha256", "text",
    )})
    assert db.latest_prediction(doc_id) is None
    assert doc_id not in {record["doc_id"] for record in db.final_records()}
    assert classify_all(db, settings, client)["extracted"] == 1
    assert db.latest_prediction(doc_id)["text_version"] == current["version"] + 1


def test_reimport_reclassifies_when_prompt_changes(env, tmp_path, monkeypatch):
    from albo.cli import main
    from albo.llm.prompts import PROMPT_VERSION

    _, db = env
    monkeypatch.setenv("OLLAMA_MODEL", "fake-model")
    path = make_pdf(tmp_path / "duplicate.pdf", DOCS["d1"][2])
    monkeypatch.setattr("albo.llm.client.create_client", lambda settings: FakeClient(fake_model))
    archived = []
    monkeypatch.setattr("albo.postgres_archive.archive", lambda db, *, doc_id: archived.append(doc_id))
    main(["process-file", str(path)])
    doc_id = archived[0]
    db.run("UPDATE extractions SET prompt_version='old'")
    main(["process-file", str(path)])
    main(["process-file", str(path)])
    assert archived == [doc_id] * 3
    assert db.latest_prediction(doc_id)["prompt_version"] == PROMPT_VERSION
    assert len(db.q("SELECT id FROM extractions")) == 2


def test_rejects_invented_subject_and_publication_date(env, tmp_path):
    settings, db, ids = build(env, tmp_path)
    assert classify_all(db, settings, FakeClient(lambda user: fake_model(user, misleading=True))) == {
        "extracted": 3, "error": 2,
    }
    assert {record["doc_id"] for record in db.final_records()} == {ids[key] for key in ("d1", "d2", "d4")}
    for key in ("d3", "d5"):
        assert db.get_document(ids[key])["needs_review"]
        assert db.latest_prediction(ids[key]) is not None


def test_partial_ocr_and_explicit_municipality(env, tmp_path, monkeypatch):
    import pymupdf
    from albo.ingestion.ingest import ingest_bytes
    settings, db = env
    path = tmp_path / "mixed.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.new_page()
        pdf.save(path)
    def ocr(page, lang):
        if page.number == 0:
            raise OSError("unreadable")
        return DOCS["d1"][2]
    monkeypatch.setattr("albo.preprocessing.extract.ocr_page", ocr)
    doc_id, _ = ingest_bytes(db, settings, path.read_bytes(), municipality="Pesaro")
    assert preprocess_all(db, settings)["new"] == 1
    assert classify_all(db, settings, FakeClient(fake_model))["extracted"] == 1
    assert db.final_records()[0]["municipality"]["value"] == "Comune di Pesaro"
    assert db.get_document(doc_id)["needs_review"] == 0
    assert db.one("SELECT 1 FROM processing_log WHERE message LIKE 'Page 1: OCR unavailable%'")


def test_failed_classification_archives_original_and_requests_review(env, tmp_path, monkeypatch):
    import pytest
    from albo.cli import main
    _, db = env
    path = make_pdf(tmp_path / "incomplete.pdf", DOCS["d1"][2])
    def incomplete(user):
        return {**fake_model(user), "date": field(None)}
    archived = []
    monkeypatch.setattr("albo.llm.client.create_client", lambda settings: FakeClient(incomplete))
    monkeypatch.setattr("albo.postgres_archive.archive", lambda db, doc_id: archived.append(doc_id))
    with pytest.raises(SystemExit) as exc:
        main(["process-file", str(path)])
    assert exc.value.code == 1
    doc, = db.list_documents()
    assert archived == [doc["doc_id"]]
    assert doc["needs_review"] == 1
    assert db.final_records() == []


def test_remote_portal_is_not_the_issuer(env, tmp_path, monkeypatch):
    from albo.ingestion.base import RemoteDoc
    from albo.ingestion.ingest import run_ingest

    settings, db = env
    data = make_pdf(tmp_path / "atto.pdf", DOCS["d1"][2]).read_bytes()
    remote = RemoteDoc("https://example.test/atto.pdf")

    class Portal:
        name = "Comune di Pesaro"

        def list_documents(self, limit):
            return [remote]

        def download(self, document):
            return data

    monkeypatch.setattr("albo.ingestion.ingest.build_adapter", lambda *args: Portal())
    assert run_ingest(db, settings, "pesaro")["added"] == 1
    assert preprocess_all(db, settings)["new"] == 1
    assert classify_all(db, settings, FakeClient(fake_model))["extracted"] == 1
    doc, = db.list_documents()
    assert doc["explicit_municipality"] is None
    assert doc["municipality"] == CAMERINO


def test_issuer_citation_only_in_subject_requires_review(env, tmp_path):
    from albo.ingestion.ingest import ingest_bytes

    settings, db = env
    text = DOCS["d1"][2].replace("COMUNE DI CAMERINO", "PROVINCIA DI PESARO E URBINO")
    text = text.replace("OGGETTO: ", "OGGETTO: Comune di Camerino. ")
    path = make_pdf(tmp_path / "provincia.pdf", text)
    doc_id, _ = ingest_bytes(db, settings, path.read_bytes(), municipality="")
    preprocess_all(db, settings)
    assert classify_all(db, settings, FakeClient(fake_model))["error"] == 1
    assert db.one("SELECT 1 FROM processing_log WHERE doc_id=? AND message LIKE ?",
                  (doc_id, "%citazione presente soltanto nell%oggetto%"))


def test_native_letterhead_can_corroborate_issuer_citation(env, tmp_path, monkeypatch):
    from albo.ingestion.ingest import ingest_bytes

    settings, db = env
    native = DOCS["d1"][2].replace("COMUNE DI CAMERINO", "REGIONE\nMARCHE")
    sorted_text = native.replace("REGIONE\nMARCHE", "REGIONE\nSETTORE GENIO CIVILE MARCHE NORD MARCHE")
    path = make_pdf(tmp_path / "regione.pdf", sorted_text)
    doc_id, _ = ingest_bytes(db, settings, path.read_bytes(), municipality="")
    preprocess_all(db, settings)
    monkeypatch.setattr("albo.llm.classify.first_page_native_text", lambda path: native)

    def model(user):
        return {**fake_model(user), "municipality": field("Regione Marche", "REGIONE MARCHE")}

    assert classify_all(db, settings, FakeClient(model)) == {"extracted": 1, "error": 0}
    assert db.get_document(doc_id)["municipality"] == "Regione Marche"

@pytest.mark.parametrize("kind", ["ordinary", "ordinance", "uncertain", "still_uncertain", "missing", "wrong_quote",
                                  "vote_inside", "vote_absent"])
def test_progressive_extraction(env, tmp_path, monkeypatch, kind):
    import pymupdf
    from albo.ingestion.ingest import ingest_bytes
    from albo.preprocessing import store
    from albo.pipeline_log import pipeline_run

    settings, db = env
    path = tmp_path / "progressivo.pdf"
    header = DOCS["d3" if kind == "ordinance" else "d1"][2]
    pages = [header, "LUOGO: ponte sul fiume", "FIRMA FINALE"]
    vote = "Proposta approvata con 7 voti favorevoli e 2 contrari"
    if kind == "vote_inside":
        pages[1] += "\n" + vote
    elif kind not in ("vote_absent", "ordinance"):
        pages[0] += "\n" + vote
    if kind in ("vote_inside", "vote_absent"):
        pages[-1] += "\nImmediata eseguibilita approvata con voti unanimi"
    with pymupdf.open() as pdf:
        for content in pages:
            pdf.new_page().insert_textbox(pymupdf.Rect(30, 30, 540, 800), content)
        pdf.save(path)
    extracted = []
    real_extract_page = store.extract_page

    def track_page(page, config):
        extracted.append(page.number)
        return real_extract_page(page, config)

    monkeypatch.setattr(store, "extract_page", track_page)
    monkeypatch.setattr("albo.preprocessing.extract.ocr_page", lambda page, lang: "")
    doc_id, _ = ingest_bytes(db, settings, path.read_bytes(), municipality="")
    assert preprocess_all(db, settings)["new"] == 1
    assert extracted == [0, 2]
    requests = []

    def respond(message):
        requests.append(message)
        proposal = fake_model(message)
        if vote in message:
            proposal["esito_votazione"] = field(vote, vote)
        if kind == "still_uncertain" or (kind == "uncertain" and len(requests) == 1):
            proposal["doc_type"] = "UNCERTAIN"
        if kind == "wrong_quote" and len(requests) == 1:
            proposal["date"] = field("12/03/2025", "FIRMA FINALE")
        if kind == "missing" and len(requests) == 1:
            proposal["number"] = field(None)
        if kind == "ordinance" and "ponte sul fiume" in message:
            proposal["luoghi"] = field("ponte sul fiume", "LUOGO: ponte sul fiume")
        return proposal

    with pipeline_run():
        status = classify_all(db, settings, FakeClient(respond))
    assert status["error"] == int(kind == "still_uncertain")
    assert "FIRMA FINALE" in requests[0] and "ponte sul fiume" not in requests[0]
    if kind == "ordinary":
        assert len(requests) == 1 and extracted == [0, 2]
    else:
        assert len(requests) == 2 and "ponte sul fiume" in requests[1]
        assert extracted == [0, 2, 1]
    if kind in ("vote_inside", "vote_absent"):
        assert db.one("SELECT 1 FROM processing_log WHERE doc_id=? AND status='expanded' AND message LIKE ?",
                      (doc_id, "%voto sulla proposta principale%"))
        expected_vote = vote if kind == "vote_inside" else None
        assert db.final_records()[0]["esito_votazione"]["value"] == expected_vote
    if kind == "ordinance":
        assert db.final_records()[0]["luoghi"]["value"] == "ponte sul fiume"
    assert bool(db.get_document(doc_id)["needs_review"]) == (kind == "still_uncertain")

    if kind == "wrong_quote":
        from contextlib import redirect_stdout
        from io import StringIO
        from albo.cli import main

        events = db.q("SELECT run_id, details_json FROM processing_log WHERE status='proposal' ORDER BY id")
        assert events[0]["run_id"] == events[1]["run_id"] and events[0]["run_id"]
        first, second = [json.loads(row["details_json"]) for row in events]
        assert first["attempt"] == 1 and second["attempt"] == 2
        date = first["fields"]["date"]
        assert (date["proposed"], date["value"], date["quote"]) == ("12/03/2025", "2025-03-12", "FIRMA FINALE")
        assert "nessuna data riconosciuta" in date["check"]
        assert second["fields"]["date"]["check"] == "Controllo superato"
        output = StringIO()
        with redirect_stdout(output):
            main(["logs", "--doc-id", doc_id, "--last-run"])
        history = output.getvalue()
        assert history.index("FIRMA FINALE") < history.index("Passaggio al testo completo") < history.index("Tentativo 2")
        assert "1/4 Acquisizione" not in history


def test_ordinance_expands_only_for_missing_fields_or_failed_checks(env):
    from albo.llm.classify import _assess
    from albo.schema import LLMExtraction, canonicalize

    settings, _ = env
    doc = {"explicit_municipality": None}
    text = DOCS["d3"][2] + "\nIl cantiere rimane chiuso.\nAltre disposizioni.\nSono esclusi i mezzi di soccorso."
    raw = fake_model(text)
    for key, value in {
        "organo_emittente": "IL SINDACO", "luoghi": "via Roma", "valida_dal": "20/05/2025",
        "valida_al": "21/05/2025", "firmatario": "Mario Rossi", "responsabile_procedimento": "Anna Verdi",
        "prescrizioni": "Il cantiere rimane chiuso.\n\nSono esclusi i mezzi di soccorso.",
    }.items():
        raw[key] = field(value, value)
    extraction = canonicalize(LLMExtraction.model_validate(raw))
    assert _assess(extraction, text, doc, settings, True) == (None, [])
    extraction.responsabile_procedimento.value = None
    reason, issues = _assess(extraction, text, doc, settings, True)
    assert reason == "Campi da cercare nelle pagine interne: responsabile_procedimento"
    assert issues == []
    assert _assess(extraction, text, doc, settings, False) == (None, [])

    # A genuine short evidence quote cannot validate a paraphrased field value.
    extraction.prescrizioni.value = "Il cantiere resta chiuso."
    extraction.prescrizioni.evidence = "Il cantiere rimane chiuso."
    reason, issues = _assess(extraction, text, doc, settings, True)
    assert "responsabile_procedimento" in reason and "prescrizioni" in reason
    assert issues == ["prescrizioni: passaggio 1 non trovato testualmente nell'ordine indicato"]
    assert _assess(extraction, text, doc, settings, False)[1] == issues


@pytest.mark.parametrize("spurious_number", [False, True])
def test_other_does_not_need_or_report_a_number(spurious_number):
    from albo.llm.client import LLMResult
    from albo.pipeline_log import proposal_details
    from albo.schema import LLMExtraction, canonicalize

    raw = fake_model(DOCS["d4"][2])
    if spurious_number:
        raw["number"] = field("233", "circolare 233")
    else:
        raw.pop("number")
    extraction = canonicalize(LLMExtraction.model_validate(raw))
    assert extraction.number.value is None and extraction.number.evidence is None
    details = proposal_details(1, LLMResult(raw), extraction, [], None)
    assert "number" not in details["fields"]
