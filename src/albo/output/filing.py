"""Copy of each classified PDF into one folder per category: <classified_dir>/<CATEGORY>/<file>."""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from ..config import Settings, resolve_raw_pdf
from ..core.db import Database
from ..core.taxonomy import DocType
from ..ingestion.inbox import release_inbox_files


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _names(doc) -> tuple[str, str]:
    """The original file name as a PDF, and the variant with the doc_id used when that name is taken."""
    name = Path(doc["original_name"] or f"{doc['doc_id']}.pdf")
    stem = name.stem if name.suffix.lower() in {".pdf", ".p7m"} else name.name
    if stem.lower().endswith(".pdf"):  # "atto.pdf.p7m"
        stem = stem[:-4]
    return f"{stem}.pdf", f"{stem}_{doc['doc_id']}.pdf"


def file_document(db: Database, settings: Settings, doc_id: str, doc_type: DocType | str) -> Path | None:
    """Copy the PDF into the folder of its category and remove copies left in other categories
    by an earlier classification; once the copy is written, the file leaves the inbox.
    Returns the copy, or None if it could not be written."""
    # The person's decision prevails over the model's proposal, also after a new classification.
    review = db.latest_review(doc_id)
    category = DocType(review["doc_type"] if review else doc_type).value
    doc = db.get_document(doc_id)
    names = _names(doc)
    try:
        source = resolve_raw_pdf(doc["raw_path"], settings.raw_dir)
        for other in DocType:
            if other.value == category:
                continue
            for name in names:
                old = settings.classified_dir / other.value / name
                if old.is_file() and _sha256(old) == doc["sha256"]:
                    old.unlink()
        folder = settings.classified_dir / category
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / names[0]
        if target.is_file() and _sha256(target) != doc["sha256"]:
            target = folder / names[1]  # same name, different document
        if not (target.is_file() and _sha256(target) == doc["sha256"]):
            shutil.copy2(source, target)
    except OSError as exc:
        db.log(doc_id, "classify", "warning", f"Copia nella cartella {category} non riuscita: {exc}")
        return None
    db.log(doc_id, "classify", "filed", f"Copiato in {target}")
    release_inbox_files(db, settings, doc_id)
    return target
