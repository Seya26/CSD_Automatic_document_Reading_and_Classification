"""Uploading files into the inbox (backend function used by the web interface)."""
from types import SimpleNamespace

import pytest

from albo.ingestion import ingest_local
from albo.ingestion.inbox import add_to_inbox

from conftest import make_pdf


def _pdf_bytes(tmp_path, text):
    return make_pdf(tmp_path / "source.pdf", text).read_bytes()


def test_upload_saves_the_pdf_in_the_inbox_and_it_is_imported(env, tmp_path):
    settings, db = env
    data = _pdf_bytes(tmp_path, "Delibera della Giunta comunale n. 1")
    path, added = add_to_inbox(settings, "delibera.PDF", data)
    assert added and path == settings.inbox_dir / "delibera.pdf"
    assert path.read_bytes() == data
    assert [p.name for p in settings.inbox_dir.iterdir()] == ["delibera.pdf"]  # no partial file left
    assert ingest_local(db, settings, settings.inbox_dir)["skipped"] == 0
    assert db.one("SELECT doc_id FROM inbox_files WHERE path=?", (str(path.resolve()),))


def test_same_file_is_not_duplicated_and_a_different_one_is_not_overwritten(env, tmp_path):
    settings, _ = env
    first = _pdf_bytes(tmp_path, "Primo atto")
    second = make_pdf(tmp_path / "other.pdf", "Secondo atto").read_bytes()
    add_to_inbox(settings, "atto.pdf", first)
    assert add_to_inbox(settings, "atto.pdf", first) == (settings.inbox_dir / "atto.pdf", False)
    path, added = add_to_inbox(settings, "atto.pdf", second)
    assert added and path.name == "atto (2).pdf"
    assert (settings.inbox_dir / "atto.pdf").read_bytes() == first


@pytest.mark.parametrize("name, data", [
    ("notes.txt", b"%PDF-1.7"),
    ("fake.pdf", b"not a pdf at all"),
    (".pdf", b"%PDF-1.7"),
])
def test_invalid_uploads_are_refused(env, name, data):
    settings, _ = env
    with pytest.raises(ValueError):
        add_to_inbox(settings, name, data)
    assert not settings.inbox_dir.exists() or not list(settings.inbox_dir.iterdir())


def test_name_with_folders_stays_in_the_inbox(env, tmp_path):
    settings, _ = env
    path, _ = add_to_inbox(settings, "..\\..\\evil.pdf", _pdf_bytes(tmp_path, "x"))
    assert path == settings.inbox_dir / "evil.pdf"


def test_ui_message_lists_added_and_refused_files(env, tmp_path):
    pytest.importorskip("streamlit")
    from albo.ui.app import save_uploads

    settings, _ = env
    upload = lambda name, data: SimpleNamespace(name=name, getvalue=lambda: data)
    message = save_uploads(settings, [upload("Atto.pdf", _pdf_bytes(tmp_path, "x")), upload("bad.pdf", b"no")])
    assert message.startswith("warning:1 file added to the inbox: Atto.pdf. Not added: bad.pdf")
