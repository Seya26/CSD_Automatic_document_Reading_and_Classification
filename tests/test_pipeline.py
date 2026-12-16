"""End to end on synthetic documents: ingest -> preprocess -> classify (fake LLM)."""
import json

import pytest

from albo.ingestion import ingest_local
from albo.llm import classify_all
from albo.preprocessing import preprocess_all
from albo.core.schema import OutputRecord

from conftest import FakeClient, make_pdf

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


TYPES = (("N. 45 del 12/03/2025", "DELIBERATION", "DELIBERAZIONE DELLA GIUNTA COMUNALE"),
         ("N. 210 del 03/04/2025", "DETERMINATION", "DETERMINAZIONE DEL RESPONSABILE DEL SERVIZIO"),
         ("N. 18 del 20/05/2025", "ORDINANCE", "ORDINANZA SINDACALE"),
         ("AVVISO PUBBLICO", "OTHER", "AVVISO PUBBLICO"))


def fake_model(user: str) -> dict:
    """The answer of the model: only the three classification fields."""
    for marker, doc_type, quote in TYPES:
        if marker in user:
            return {"doc_type": doc_type, "type_evidence": quote, "type_confidence": 0.97}
    return {"doc_type": "DELIBERATION", "type_evidence": "DELIBERAZIONE DEL CONSIGLIO COMUNALE",
            "type_confidence": 0.97}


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
    monkeypatch.setattr("albo.output.postgres_archive.archive", lambda db, *, doc_id: archived.append(doc_id))
    main(["process-file", str(path)])
    assert len(archived) == 1
    assert db.get_document(archived[0])["original_name"] == "delibera.pdf"
    assert db.latest_prediction(archived[0])["model"] == "fake-model"
    assert len(db.q("SELECT id FROM extractions")) == 1
    assert len(db.q("SELECT id FROM text_versions")) == 1


def test_municipality_is_not_inferred_without_override(env, tmp_path):
    from albo.cli import main

    settings, db = env
    folder = tmp_path / "uploads"
    folder.mkdir()
    make_pdf(folder / "delibera.pdf", DOCS["d1"][2])

    main(["ingest-local", "--dir", str(folder)])

    document = db.list_documents()[0]
    assert document["municipality"] == ""
    assert preprocess_all(db, settings)["new"] == 1
    assert classify_all(db, settings, FakeClient(fake_model)) == {"classified": 1, "uncertain": 0, "error": 0}
    assert db.get_document(document["doc_id"])["municipality"] == ""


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


def confirm_all(db):
    """A reviewer confirms every proposal of the model."""
    for doc in db.list_documents():
        db.add_review(doc["doc_id"], json.loads(db.latest_prediction(doc["doc_id"])["record_json"])["doc_type"])


def test_full_flow(env, tmp_path):
    settings, db, ids = build(env, tmp_path)
    assert classify_all(db, settings, FakeClient(fake_model)) == {"classified": 5, "uncertain": 0, "error": 0}
    assert classify_all(db, settings, FakeClient(fake_model)) == {"classified": 0, "uncertain": 0, "error": 0}
    assert db.final_records() == []  # nothing is final until a person has reviewed it
    confirm_all(db)
    assert {record["doc_id"] for record in db.final_records()} == set(ids.values())
    for record in db.final_records():
        OutputRecord.model_validate(record)
        assert set(record) == {"doc_type", "type_evidence", "type_confidence", "schema_version", "doc_id",
                               "provenance", "review"}
        assert record["review"]["proposed_doc_type"] == record["doc_type"]
    assert db.q("SELECT id FROM processing_log WHERE stage='classify' AND status='started'")
    assert db.q("SELECT id FROM processing_log WHERE stage='classify' AND status='classified'")


def test_previous_predictions_imported_once(env, tmp_path):
    from albo.core.db import Database
    settings, db, ids = build(env, tmp_path)
    classify_all(db, settings, FakeClient(fake_model))
    confirm_all(db)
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
    assert classify_all(db, settings, client)["classified"] == 1
    assert db.latest_prediction(doc_id)["text_version"] == current["version"] + 1


def test_reimport_reclassifies_when_prompt_changes(env, tmp_path, monkeypatch):
    from albo.cli import main
    from albo.llm.prompts import PROMPT_VERSION

    _, db = env
    monkeypatch.setenv("OLLAMA_MODEL", "fake-model")
    path = make_pdf(tmp_path / "duplicate.pdf", DOCS["d1"][2])
    monkeypatch.setattr("albo.llm.client.create_client", lambda settings: FakeClient(fake_model))
    archived = []
    monkeypatch.setattr("albo.output.postgres_archive.archive", lambda db, *, doc_id: archived.append(doc_id))
    main(["process-file", str(path)])
    doc_id = archived[0]
    db.run("UPDATE extractions SET prompt_version='old'")
    main(["process-file", str(path)])
    main(["process-file", str(path)])
    assert archived == [doc_id] * 3
    assert db.latest_prediction(doc_id)["prompt_version"] == PROMPT_VERSION
    assert len(db.q("SELECT id FROM extractions")) == 2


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
    assert classify_all(db, settings, FakeClient(fake_model))["classified"] == 1
    confirm_all(db)
    assert db.final_records()[0]["doc_type"] == "DELIBERATION"
    assert db.get_document(doc_id)["municipality"] == "Pesaro"
    assert db.get_document(doc_id)["needs_review"] == 0
    assert db.one("SELECT 1 FROM processing_log WHERE message LIKE 'Page 1: OCR unavailable%'")


def test_failed_classification_archives_original_and_requests_review(env, tmp_path, monkeypatch):
    import pytest
    from albo.cli import main
    _, db = env
    path = make_pdf(tmp_path / "malformed.pdf", DOCS["d1"][2])
    def malformed(user):
        return {"doc_type": "DELIBERA"}
    archived = []
    monkeypatch.setattr("albo.llm.client.create_client", lambda settings: FakeClient(malformed))
    monkeypatch.setattr("albo.output.postgres_archive.archive", lambda db, doc_id: archived.append(doc_id))
    with pytest.raises(SystemExit) as exc:
        main(["process-file", str(path)])
    assert exc.value.code == 1
    doc, = db.list_documents()
    assert archived == [doc["doc_id"]]
    assert doc["needs_review"] == 1
    assert db.final_records() == []


def test_remote_portal_does_not_set_the_issuer(env, tmp_path, monkeypatch):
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
    assert classify_all(db, settings, FakeClient(fake_model))["classified"] == 1
    doc, = db.list_documents()
    assert doc["explicit_municipality"] is None
    assert doc["municipality"] == ""


@pytest.mark.parametrize("kind", ["ordinary", "uncertain", "malformed", "still_uncertain"])
def test_progressive_classification(env, tmp_path, monkeypatch, kind):
    """UNCERTAIN or malformed on the first and last page -> full text; on the full text every
    valid answer is saved, UNCERTAIN included."""
    import pymupdf
    from albo.ingestion.ingest import ingest_bytes
    from albo.preprocessing import store

    settings, db = env
    path = tmp_path / "progressivo.pdf"
    with pymupdf.open() as pdf:
        for content in (DOCS["d1"][2], "PAGINA INTERNA", "FIRMA FINALE"):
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
    requests = []

    def respond(message):
        requests.append(message)
        if kind == "still_uncertain" or (kind == "uncertain" and len(requests) == 1):
            return {"doc_type": "UNCERTAIN", "type_evidence": None, "type_confidence": 0.2}
        if kind == "malformed" and len(requests) == 1:
            return {"doc_type": "DELIBERA"}
        return fake_model(message)

    status = classify_all(db, settings, FakeClient(respond))
    assert "FIRMA FINALE" in requests[0] and "PAGINA INTERNA" not in requests[0]
    if kind == "ordinary":
        assert len(requests) == 1 and extracted == [0, 2]
    else:
        assert len(requests) == 2 and "PAGINA INTERNA" in requests[1] and extracted == [0, 2, 1]
        assert db.one("SELECT 1 FROM processing_log WHERE doc_id=? AND status='expanded'", (doc_id,))
    expected = "UNCERTAIN" if kind == "still_uncertain" else "DELIBERATION"
    assert status == {"classified": int(kind != "still_uncertain"), "uncertain": int(kind == "still_uncertain"),
                      "error": 0}
    prediction = db.latest_prediction(doc_id)
    assert json.loads(prediction["record_json"])["doc_type"] == expected
    assert db.current_text(doc_id)["scope"] == ("edges" if kind == "ordinary" else "full")
    assert bool(db.get_document(doc_id)["needs_review"]) == (kind == "still_uncertain")


def test_three_field_answer_is_saved_and_quote_checked(env, tmp_path):
    from contextlib import redirect_stdout
    from io import StringIO
    from albo.cli import main
    from albo.ingestion.ingest import ingest_bytes
    from albo.core.pipeline_log import pipeline_run

    settings, db = env
    doc_id, _ = ingest_bytes(db, settings, make_pdf(tmp_path / "a.pdf", DOCS["d2"][2]).read_bytes(),
                             municipality="")
    preprocess_all(db, settings)

    def invented_quote(user):
        return {"doc_type": "DETERMINATION", "type_evidence": "DETERMINA DIRIGENZIALE N. 1", "type_confidence": 0.9}

    with pipeline_run():
        # A quote missing from the text is reported in the log but does not block the saving.
        assert classify_all(db, settings, FakeClient(invented_quote))["classified"] == 1
    record = json.loads(db.latest_prediction(doc_id)["record_json"])
    assert {key: record[key] for key in ("doc_type", "type_evidence", "type_confidence")} == {
        "doc_type": "DETERMINATION", "type_evidence": "DETERMINA DIRIGENZIALE N. 1", "type_confidence": 0.9}
    details = json.loads(db.one("SELECT details_json FROM processing_log WHERE status='proposal'")[0])
    assert details["quote_check"] == "non trovata" and details["pages"] == "tutte (1)"
    assert db.get_document(doc_id)["needs_review"] == 0

    assert classify_all(db, settings, FakeClient(fake_model), force=True)["classified"] == 1
    details = json.loads(db.one("SELECT details_json FROM processing_log WHERE status='proposal'"
                                " ORDER BY id DESC LIMIT 1")[0])
    assert details["quote_check"] == "trovata"
    output = StringIO()
    with redirect_stdout(output):
        main(["logs", "--doc-id", doc_id])
    history = output.getvalue()
    assert history.index("Citazione nel testo: non trovata") < history.index("Citazione nel testo: trovata")


def test_quote_check_normalisation():
    from albo.llm.classify import quote_check

    text = "COMUNE DI CAMERINO\nDELIBERAZIONE  DELLA\nGIUNTA COMUNALE"
    assert quote_check("deliberazione della giunta comunale", text) == "trovata"
    assert quote_check(r"DELIBERAZIONE DELLA\nGIUNTA", text) == "trovata"
    assert quote_check("DETERMINAZIONE", text) == "non trovata"
    assert quote_check(None, text) == quote_check("  ", text) == "assente"


def test_uncertain_is_not_resent_but_errors_are_retried(env, tmp_path):
    """needs_review=1 for both, but only a document without any saved prediction goes back to the LLM."""
    settings, db = env
    folder = tmp_path / "in"
    folder.mkdir()
    make_pdf(folder / "incerto.pdf", DOCS["d4"][2])
    make_pdf(folder / "errore.pdf", DOCS["d1"][2])
    ingest_local(db, settings, folder)
    preprocess_all(db, settings)
    calls = []

    def respond(user):
        calls.append(user)
        if "AVVISO PUBBLICO" in user:
            return {"doc_type": "UNCERTAIN", "type_evidence": None, "type_confidence": 0.3}
        return {"doc_type": "DELIBERA"}          # malformed: nothing is saved

    assert classify_all(db, settings, FakeClient(respond)) == {"classified": 0, "uncertain": 1, "error": 1}
    assert all(doc["needs_review"] for doc in db.list_documents())
    def recorded(user):
        calls.append(user)
        return fake_model(user)

    calls.clear()
    assert classify_all(db, settings, FakeClient(recorded)) == {"classified": 1, "uncertain": 0, "error": 0}
    assert len(calls) == 1 and "N. 45 del 12/03/2025" in calls[0]
    names = {doc["original_name"]: doc for doc in db.list_documents()}
    assert names["errore.pdf"]["needs_review"] == 0 and names["incerto.pdf"]["needs_review"] == 1
    calls.clear()
    assert classify_all(db, settings, FakeClient(recorded), force=True)["classified"] == 2
    assert len(calls) == 2


def test_process_file_reuses_uncertain_prediction(env, tmp_path, monkeypatch):
    from albo.cli import main

    _, db = env
    monkeypatch.setenv("OLLAMA_MODEL", "fake-model")
    path = make_pdf(tmp_path / "incerto.pdf", DOCS["d4"][2])
    calls = []

    def uncertain(user):
        calls.append(user)
        return {"doc_type": "UNCERTAIN", "type_evidence": None, "type_confidence": 0.3}

    monkeypatch.setattr("albo.llm.client.create_client", lambda settings: FakeClient(uncertain))
    archived = []
    monkeypatch.setattr("albo.output.postgres_archive.archive", lambda db, *, doc_id: archived.append(doc_id) or False)
    for _ in range(2):
        with pytest.raises(SystemExit):
            main(["process-file", str(path)])
    assert len(calls) == 1 and len(archived) == 2
    assert db.list_documents()[0]["needs_review"] == 1
    with pytest.raises(SystemExit):
        main(["process-file", "--force", str(path)])
    assert len(calls) == 2


def test_classified_pdfs_are_copied_into_category_folders(env, tmp_path):
    from albo.output.filing import file_document

    settings, db = env
    folder = tmp_path / "uploads"
    folder.mkdir()
    for key in ("d1", "d2", "d3", "d4"):
        make_pdf(folder / f"{key}.pdf", DOCS[key][2])
    ingest_local(db, settings, folder, CAMERINO)
    preprocess_all(db, settings)
    classify_all(db, settings, FakeClient(fake_model))
    out = settings.classified_dir
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("*.pdf")) == [
        "DELIBERATION/d1.pdf", "DETERMINATION/d2.pdf", "ORDINANCE/d3.pdf", "OTHER/d4.pdf"]

    # A new classification moves the copy to the new category.
    doc_id = next(d["doc_id"] for d in db.list_documents() if d["original_name"] == "d4.pdf")
    file_document(db, settings, doc_id, "UNCERTAIN")
    assert not (out / "OTHER" / "d4.pdf").exists()
    assert (out / "UNCERTAIN" / "d4.pdf").is_file()


def test_old_flat_data_folder_is_moved_once(env, tmp_path):
    from albo.cli import main

    settings, db = env
    data = settings.data_dir
    # Layout before the reorganisation: database and raw PDFs directly in data/.
    folder = tmp_path / "uploads"
    folder.mkdir()
    make_pdf(folder / "delibera.pdf", DOCS["d1"][2])
    ingest_local(db, settings, folder, CAMERINO)
    settings.db_path.replace(data / "albo.db")
    settings.raw_dir.replace(data / "raw")
    (data / "eval" / "run1").mkdir(parents=True)
    (data / "eval" / "run1" / "predictions.csv").write_text("x", encoding="utf-8")
    (settings.output_dir / "eval" / "run0").mkdir(parents=True)  # already moved by git

    main(["stats"])
    assert not (data / "albo.db").exists() and settings.db_path.is_file()
    assert not (data / "raw").exists() and any(settings.raw_dir.rglob("*.pdf"))
    assert not (data / "eval").exists()
    assert {p.name for p in (settings.output_dir / "eval").iterdir()} == {"run0", "run1"}
    # The stored paths still point at data/raw: the PDF is found in data/work/raw.
    preprocess_all(db, settings)
    assert db.current_text(db.list_documents()[0]["doc_id"]) is not None


def _fails_on_ordinance(user: str) -> dict:
    return {} if "N. 18 del 20/05/2025" in user else fake_model(user)


def test_inbox_is_emptied_of_classified_files_only(env, tmp_path):
    settings, db = env
    inbox = settings.inbox_dir
    inbox.mkdir(parents=True)
    other = tmp_path / "eval_pdf"
    other.mkdir()
    for key in ("d1", "d2", "d3"):
        make_pdf(inbox / f"{key}.pdf", DOCS[key][2])
    make_pdf(other / "d4.pdf", DOCS["d4"][2])
    ingest_local(db, settings, inbox)
    ingest_local(db, settings, other)
    preprocess_all(db, settings)
    assert classify_all(db, settings, FakeClient(_fails_on_ordinance)) == {"classified": 3, "uncertain": 0, "error": 1}

    # d3 got no valid answer: it stays to be retried. The other folder is never touched.
    assert sorted(p.name for p in inbox.iterdir()) == ["d3.pdf"]
    assert (other / "d4.pdf").is_file()
    assert (settings.classified_dir / "DELIBERATION" / "d1.pdf").is_file()
    assert (settings.classified_dir / "OTHER" / "d4.pdf").is_file()

    classify_all(db, settings, FakeClient(fake_model))
    assert list(inbox.iterdir()) == []
    assert (settings.classified_dir / "ORDINANCE" / "d3.pdf").is_file()
    assert db.q("SELECT * FROM inbox_files") == []


def test_inbox_file_of_an_already_classified_document_is_removed(env):
    settings, db = env
    inbox = settings.inbox_dir
    inbox.mkdir(parents=True)
    original = make_pdf(inbox / "d1.pdf", DOCS["d1"][2]).read_bytes()
    ingest_local(db, settings, inbox)
    preprocess_all(db, settings)
    classify_all(db, settings, FakeClient(fake_model))
    assert list(inbox.iterdir()) == []

    (inbox / "copia.pdf").write_bytes(original)  # same document, put back with another name
    ingest_local(db, settings, inbox)
    classify_all(db, settings, FakeClient(lambda user: pytest.fail("the model must not be called")))
    assert list(inbox.iterdir()) == []


def test_inbox_file_changed_after_import_is_kept(env):
    from albo.output.filing import file_document

    settings, db = env
    inbox = settings.inbox_dir
    inbox.mkdir(parents=True)
    path = make_pdf(inbox / "atto.pdf", DOCS["d1"][2])
    ingest_local(db, settings, inbox)
    make_pdf(path, DOCS["d2"][2])  # replaced by another act with the same name
    file_document(db, settings, db.list_documents()[0]["doc_id"], "DELIBERATION")
    assert path.is_file()


def test_human_review_prevails_over_the_model(env, tmp_path):
    settings, db = env
    folder = tmp_path / "uploads"
    folder.mkdir()
    make_pdf(folder / "avviso.pdf", DOCS["d4"][2])
    ingest_local(db, settings, folder)
    preprocess_all(db, settings)
    classify_all(db, settings, FakeClient(fake_model))
    doc_id = db.list_documents()[0]["doc_id"]
    out = settings.classified_dir
    assert db.get_document(doc_id)["human_reviewed"] == 0 and db.latest_review(doc_id) is None
    assert (out / "OTHER" / "avviso.pdf").is_file()

    # The reviewer corrects the proposal: the file moves and the decision is final.
    with pytest.raises(ValueError):
        db.add_review(doc_id, "UNCERTAIN")
    db.add_review(doc_id, "ORDINANCE", reviewer="mario", note="ordinanza mascherata da avviso")
    from albo.output.filing import file_document
    file_document(db, settings, doc_id, "OTHER")
    assert db.get_document(doc_id)["human_reviewed"] == 1
    assert (out / "ORDINANCE" / "avviso.pdf").is_file() and not (out / "OTHER" / "avviso.pdf").exists()
    record, = db.final_records()
    assert record["doc_type"] == "ORDINANCE"
    assert record["review"] == {"proposed_doc_type": "OTHER", "reviewer": "mario",
                                "reviewed_at": record["review"]["reviewed_at"], "note": "ordinanza mascherata da avviso"}

    # A new classification by the model is stored but does not override the person.
    classify_all(db, settings, FakeClient(fake_model), force=True)
    assert len(db.q("SELECT id FROM extractions")) == 2
    assert (out / "ORDINANCE" / "avviso.pdf").is_file()
    assert db.final_records()[0]["doc_type"] == "ORDINANCE"

    # Reopening the review brings back the proposal of the model, waiting for a new decision.
    db.reopen_review(doc_id, reviewer="mario")
    file_document(db, settings, doc_id, "OTHER")
    assert db.get_document(doc_id)["human_reviewed"] == 0 and db.latest_review(doc_id) is None
    assert (out / "OTHER" / "avviso.pdf").is_file()
    assert db.final_records() == []
    assert [r["doc_type"] for r in db.q("SELECT doc_type FROM reviews ORDER BY id")] == ["ORDINANCE", None]
    assert db.stats()["reviewed"] == 0


def test_process_file_waits_for_human_review(env, tmp_path, monkeypatch, capsys):
    from albo.cli import main

    _, db = env
    path = make_pdf(tmp_path / "delibera.pdf", DOCS["d1"][2])
    monkeypatch.setattr("albo.llm.client.create_client", lambda settings: FakeClient(fake_model))
    monkeypatch.setattr("albo.output.postgres_archive.archive", lambda db, *, doc_id: False)
    main(["process-file", str(path)])  # no SystemExit: waiting for a review is not an error
    assert "in attesa di revisione umana" in capsys.readouterr().out
    db.add_review(db.list_documents()[0]["doc_id"], "DELIBERATION")
    monkeypatch.setattr("albo.output.postgres_archive.archive", lambda db, *, doc_id: True)
    main(["process-file", str(path)])
    assert "confermata dalla revisione umana" in capsys.readouterr().out
