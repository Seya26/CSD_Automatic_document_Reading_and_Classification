"""The inbox folder: files imported from it are removed once their copy is in a category folder.
Files that fail (unreadable, no text, no valid answer from the model) stay there to be retried.
Only files imported from the inbox itself are ever removed, never those of other folders."""
from __future__ import annotations

import hashlib
from pathlib import Path

from ..config import Settings
from ..core.db import Database


def _in_inbox(settings: Settings, path: Path) -> bool:
    return path.resolve().parent == settings.inbox_dir.resolve()


def register_inbox_file(db: Database, settings: Settings, path: Path, data: bytes, doc_id: str) -> None:
    """Remember a file of the inbox (with the hash of its bytes) and the document it became."""
    if _in_inbox(settings, path):
        db.run("INSERT OR REPLACE INTO inbox_files(path, doc_id, sha256) VALUES (?,?,?)",
               (str(path.resolve()), doc_id, hashlib.sha256(data).hexdigest()))


def pending_inbox_documents(db: Database) -> list[str]:
    return [row["doc_id"] for row in db.q("SELECT DISTINCT doc_id FROM inbox_files ORDER BY doc_id")]


def release_inbox_files(db: Database, settings: Settings, doc_id: str) -> int:
    """Remove from the inbox the files of a document already copied into its category folder.
    A file changed after the import is left in place: it will be imported again as a new document."""
    removed = 0
    for row in db.q("SELECT path, sha256 FROM inbox_files WHERE doc_id=?", (doc_id,)):
        path = Path(row["path"])
        try:
            if (_in_inbox(settings, path) and path.is_file()
                    and hashlib.sha256(path.read_bytes()).hexdigest() == row["sha256"]):
                path.unlink()
                removed += 1
                db.log(doc_id, "classify", "released", f"Tolto dall'inbox: {path.name}")
        except OSError as exc:
            db.log(doc_id, "classify", "warning", f"{path.name} non tolto dall'inbox: {exc}")
            continue
        db.run("DELETE FROM inbox_files WHERE path=?", (row["path"],))
    return removed


INBOX_SUFFIXES = (".pdf", ".p7m")


def add_to_inbox(settings: Settings, name: str, data: bytes) -> tuple[Path, bool]:
    """Save an uploaded PDF (or signed .p7m) in the inbox, where the next classification picks it up.

    Returns (path, added); added is False when the inbox already holds a file with the same name and
    the same bytes. A different file with the same name is saved as "name (2).pdf", and so on.
    Raises ValueError for a file that is not a PDF or a P7M containing one."""
    from .p7m import extract_p7m, is_pdf

    filename = Path(name.replace("\\", "/")).name.strip()  # never a path outside the inbox
    stem, suffix = Path(filename).stem, Path(filename).suffix.lower()
    if not stem or suffix not in INBOX_SUFFIXES:
        raise ValueError(f"{name}: only PDF or P7M files can be added to the inbox")
    if not is_pdf(data):
        extract_p7m(data)  # ValueError with the reason when it does not contain a PDF

    inbox = settings.inbox_dir
    inbox.mkdir(parents=True, exist_ok=True)
    path, copy = inbox / f"{stem}{suffix}", 1
    while path.exists():
        if path.is_file() and path.read_bytes() == data:
            return path, False
        copy += 1
        path = inbox / f"{stem} ({copy}){suffix}"
    # Written under a name the inbox ignores, then renamed: a half-written file is never imported.
    partial = inbox / f".{path.name}.{hashlib.sha256(data).hexdigest()[:8]}.part"
    try:
        partial.write_bytes(data)
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)
    return path, True
