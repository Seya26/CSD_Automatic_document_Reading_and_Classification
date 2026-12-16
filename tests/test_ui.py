"""The Streamlit interface: inbox page, classify-all button and category pages."""
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest

from albo.ingestion import ingest_local
from albo.llm import classify_all
from albo.preprocessing import preprocess_all

from conftest import FakeClient, make_pdf
from test_pipeline import DOCS, fake_model

APP = str(Path(__file__).parents[1] / "src" / "albo" / "ui" / "app.py")


def run(view="Table"):
    app = AppTest.from_file(APP, default_timeout=60)
    app.session_state["inbox_view"] = view
    return app.run()


def _deliberation_page():
    from albo.core.taxonomy import DocType
    from albo.ui.app import category_page

    category_page(DocType.DELIBERATION)


def test_inbox_lists_files_and_classify_all_empties_it(env, monkeypatch):
    settings, db = env
    settings.inbox_dir.mkdir(parents=True)
    for key in ("d1", "d3"):
        make_pdf(settings.inbox_dir / f"{key}.pdf", DOCS[key][2])
    monkeypatch.setattr("albo.llm.client.create_client", lambda settings: FakeClient(fake_model))

    app = run()
    assert not app.exception
    assert app.dataframe[0].value["File"].tolist() == ["d1.pdf", "d3.pdf"]
    app.button[0].click().run()
    assert not app.exception
    assert "2 classified" in app.success[0].value
    assert not list(settings.inbox_dir.iterdir())
    assert (settings.classified_dir / "ORDINANCE" / "d3.pdf").is_file()


def _category_app(category):
    app = AppTest.from_string(f"""
from albo.core.taxonomy import DocType
from albo.ui.app import category_page
category_page(DocType.{category})
""", default_timeout=60)
    app.session_state["reviewer"] = "tester"
    return app.run()


def _classify(env, tmp_path, *keys):
    settings, db = env
    folder = tmp_path / "uploads"
    folder.mkdir()
    for key in keys:
        make_pdf(folder / f"{key}.pdf", DOCS[key][2])
    ingest_local(db, settings, folder)
    preprocess_all(db, settings)
    classify_all(db, settings, FakeClient(fake_model))
    return settings, db


def _open(app, name):
    next(b for b in app.button if b.label == "Open" and b.key.endswith(name)).click().run()
    assert not app.exception


def test_category_page_shows_previews_waiting_for_review(env, tmp_path):
    _classify(env, tmp_path, "d1")
    app = _category_app("DELIBERATION")
    assert not app.exception
    assert app.title[0].value == "Deliberations"
    assert [m.value for m in app.metric] == ["1", "1", "0"]   # documents, to review, reviewed
    assert len(app.get("image")) == 1
    assert "AI: Deliberations · 97%" in [c.value for c in app.caption]
    assert any("orange-badge[" in m.value and "To review" in m.value for m in app.markdown)

    _open(app, "d1.pdf")
    assert app.radio[0].value == "DELIBERATION"               # the proposal is preselected
    assert "> DELIBERAZIONE DELLA GIUNTA COMUNALE" in [m.value for m in app.markdown]
    assert app.button(key=next(b.key for b in app.button if b.key and b.key.startswith("save-"))).label \
        == "Confirm AI proposal"


def test_reviewer_confirms_corrects_and_reopens(env, tmp_path):
    settings, db = _classify(env, tmp_path, "d1", "d4")
    out = settings.classified_dir

    # Confirm the proposal of the model.
    app = _category_app("DELIBERATION")
    _open(app, "d1.pdf")
    save = next(b for b in app.button if b.key and b.key.startswith("save-"))
    save.click().run()
    assert not app.exception
    doc_d1 = next(d for d in db.list_documents() if d["original_name"] == "d1.pdf")
    assert db.get_document(doc_d1["doc_id"])["human_reviewed"] == 1
    assert db.latest_review(doc_d1["doc_id"])["reviewer"] == "tester"
    assert [m.value for m in app.metric] == ["1", "0", "1"]

    # Correct a proposal: the file moves to the chosen category.
    app = _category_app("OTHER")
    _open(app, "d4.pdf")
    app.radio[0].set_value("ORDINANCE").run()
    save = next(b for b in app.button if b.key and b.key.startswith("save-"))
    assert save.label == "Save correction"
    save.click().run()
    assert not app.exception
    assert (out / "ORDINANCE" / "d4.pdf").is_file() and not (out / "OTHER" / "d4.pdf").exists()

    # The decision can be reopened: the file goes back to the proposal of the model.
    app = _category_app("ORDINANCE")
    assert any("green-badge[" in m.value and "Corrected" in m.value for m in app.markdown)
    _open(app, "d4.pdf")
    next(b for b in app.button if b.label == "Reopen review").click().run()
    assert not app.exception
    assert (out / "OTHER" / "d4.pdf").is_file()
    assert db.stats()["reviewed"] == 1


def test_review_needs_a_reviewer_name(env, tmp_path):
    _classify(env, tmp_path, "d1")
    app = _category_app("DELIBERATION")
    app.session_state["reviewer"] = "  "
    app.run()
    _open(app, "d1.pdf")
    assert any("Enter your name" in w.value for w in app.warning)
    assert next(b for b in app.button if b.key and b.key.startswith("save-")).disabled


def test_folder_signature_changes_when_a_file_arrives(env):
    from albo.ui.app import folders_signature

    settings, _ = env
    settings.inbox_dir.mkdir(parents=True)
    before = folders_signature(settings)
    make_pdf(settings.inbox_dir / "nuovo.pdf", DOCS["d1"][2])
    assert folders_signature(settings) != before

    app = run()
    assert not app.exception
    assert app.dataframe[0].value["File"].tolist() == ["nuovo.pdf"]


def test_inbox_previews_and_preview_dialog(env):
    settings, _ = env
    settings.inbox_dir.mkdir(parents=True)
    make_pdf(settings.inbox_dir / "delibera.pdf", DOCS["d1"][2])
    (settings.inbox_dir / "rotto.pdf").write_bytes(b"not a pdf")

    app = run(view="Previews")
    assert not app.exception
    assert len(app.get("image")) == 1                  # one thumbnail, the broken file has none
    assert any("No preview" in c.value for c in app.caption)
    open_buttons = [b for b in app.button if b.label == "Open"]
    assert [b.disabled for b in open_buttons] == [False, True]

    open_buttons[0].click().run()
    assert not app.exception
    assert app.session_state["preview"].endswith("delibera.pdf")
    assert "delibera.pdf" in [h.value for h in app.subheader]
    assert len(app.get("image")) == 2                  # thumbnail + page in the dialog

    (settings.inbox_dir / "delibera.pdf").unlink()   # classified meanwhile: the dialog closes
    app.run()
    assert not app.exception
    assert "preview" not in app.session_state
