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
