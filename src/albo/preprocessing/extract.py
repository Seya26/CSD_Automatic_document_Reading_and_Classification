"""Text extraction from PDFs (Gantt tasks 45-46): PyMuPDF first, Tesseract OCR as fallback."""
from __future__ import annotations

import io
from pathlib import Path

import pymupdf

from ..config import Settings


class OCRUnavailable(RuntimeError):
    """Tesseract (binary or language data) is not installed."""


def ocr_page(page: "pymupdf.Page", lang: str) -> str:
    try:
        import pytesseract
        from PIL import Image
    except ImportError as exc:
        raise OCRUnavailable("pytesseract/Pillow not installed") from exc
    pix = page.get_pixmap(dpi=300)
    image = Image.open(io.BytesIO(pix.tobytes("png")))
    try:
        return pytesseract.image_to_string(image, lang=lang)
    except (pytesseract.TesseractNotFoundError, pytesseract.TesseractError) as exc:
        raise OCRUnavailable(str(exc)) from exc


def extract_page(page: pymupdf.Page, settings: Settings) -> tuple[str, str, str | None]:
    text = page.get_text("text", sort=True)
    if len(text.strip()) < settings.ocr_min_chars_per_page:
        try:
            ocr_text = ocr_page(page, settings.ocr_lang)
        except Exception as exc:
            return text, "text", f"Page {page.number + 1}: OCR unavailable ({exc})"
        if len(ocr_text.strip()) > len(text.strip()):
            return ocr_text, "ocr", None
    return text, "text", None


def first_page_native_text(path: Path | str) -> str:
    """Keep the original PDF reading order, which can preserve stacked letterheads."""
    with pymupdf.open(path) as doc:
        return doc[0].get_text("text", sort=False) if len(doc) else ""
