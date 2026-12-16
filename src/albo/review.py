"""Human review: the model proposes a category, a person always has the last word.
The decision is stored in SQLite (documents.human_reviewed + the reviews history) and the PDF
is moved into the folder of the chosen category."""
from __future__ import annotations

import json

from .config import Settings
from .core.db import Database
from .output.filing import file_document


def proposal(db: Database, doc_id: str) -> str | None:
    """Category proposed by the model for the current text, or None."""
    prediction = db.latest_prediction(doc_id)
    return json.loads(prediction["record_json"])["doc_type"] if prediction else None


def review_document(db: Database, settings: Settings, doc_id: str, doc_type: str, *,
                    reviewer: str | None = None, note: str | None = None) -> None:
    """Confirm or correct the category and move the PDF into its folder."""
    db.add_review(doc_id, doc_type, reviewer=reviewer, note=note)
    file_document(db, settings, doc_id, doc_type)


def reopen_review(db: Database, settings: Settings, doc_id: str, *, reviewer: str | None = None) -> None:
    """Undo the decision: the PDF goes back to the folder of the model's proposal."""
    db.reopen_review(doc_id, reviewer=reviewer)
    if (proposed := proposal(db, doc_id)) is not None:
        file_document(db, settings, doc_id, proposed)
