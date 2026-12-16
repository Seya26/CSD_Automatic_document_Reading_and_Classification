"""Output record (Gantt task 10): document type, verbatim evidence and confidence."""
from __future__ import annotations

from pydantic import BaseModel, Field

from .taxonomy import DocType

SCHEMA_VERSION = "3.1"


class LLMExtraction(BaseModel):
    """What the LLM must return (see EXTRACTION_TOOL): the category only."""

    doc_type: DocType
    # The 200-character limit is stated in the tool schema; a longer quote is kept, not rejected.
    type_evidence: str | None = None
    type_confidence: float = Field(ge=0.0, le=1.0)


class Provenance(BaseModel):
    model: str | None = None
    prompt_version: str | None = None
    text_version: int | None = None
    created_at: str | None = None


class Review(BaseModel):
    """The decision of the person who checked the document: it always prevails over the model."""

    proposed_doc_type: DocType | None = None   # what the model proposed when the person decided
    reviewer: str | None = None
    reviewed_at: str | None = None
    note: str | None = None


class OutputRecord(LLMExtraction):
    """Final JSON record stored for each document. In the final records doc_type is the
    category chosen by the reviewer; the model's proposal is in review.proposed_doc_type."""

    schema_version: str = SCHEMA_VERSION
    doc_id: str
    provenance: Provenance = Field(default_factory=Provenance)
    review: Review | None = None


EXTRACTION_TOOL = {
    "name": "record_extraction",
    "description": "Record the type of the document.",
    "input_schema": {
        "type": "object",
        "properties": {
            "doc_type": {"type": "string", "enum": [t.value for t in DocType]},
            "type_evidence": {
                "type": ["string", "null"], "maxLength": 200,
                "description": "Verbatim excerpt of the document supporting the type, max 200 characters",
            },
            "type_confidence": {"type": "number", "minimum": 0, "maximum": 1},
        },
        "required": ["doc_type", "type_evidence", "type_confidence"],
    },
}
