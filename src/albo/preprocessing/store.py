"""Versioned storage of normalised text with processing logs (Gantt task 29)."""
from __future__ import annotations

import hashlib
import json
from typing import Callable

import pymupdf

from ..config import Settings, resolve_raw_pdf
from ..core.db import Database
from .extract import extract_page
from .normalize import NORMALIZER_VERSION, normalize_text
from .pseudonymise import pseudonymise


def preprocess_document(db: Database, settings: Settings, doc_id: str, *, full: bool = False,
                        refresh: bool = False, restart: bool = False) -> str:
    """Extract, normalise, pseudonymise and store the text. Returns 'new', 'unchanged' or 'error'."""
    doc = db.get_document(doc_id)
    if doc is None:
        raise KeyError(doc_id)
    current = db.current_text(doc_id)
    full = full or bool(not restart and current and current["scope"] == "full")
    key = json.dumps([NORMALIZER_VERSION, settings.pseudonymise, settings.ocr_lang,
                      settings.ocr_min_chars_per_page])
    db.log(doc_id, "preprocess", "started", "Lettura del PDF")
    try:
        with pymupdf.open(resolve_raw_pdf(doc["raw_path"], settings.raw_dir)) as pdf:
            n_pages = len(pdf)
            scope = "full" if full or n_pages <= 2 else "edges"
            indices = range(n_pages) if scope == "full" else (0, n_pages - 1)
            pages = []
            methods = set()
            cache = {} if refresh else {
                row["page_index"]: row for row in db.q(
                    "SELECT page_index,text,method FROM page_texts WHERE doc_id=? AND settings_key=?",
                    (doc_id, key),
                )
            }
            reused = 0
            for index in indices:
                if index in cache:
                    reused += 1
                    text, method = cache[index]["text"], cache[index]["method"]
                else:
                    text, method, warning = extract_page(pdf[index], settings)
                    text = normalize_text(text)
                    if settings.pseudonymise:
                        text, _ = pseudonymise(text)
                    if warning:
                        db.log(doc_id, "preprocess", "warning", warning)
                        db.run("DELETE FROM page_texts WHERE doc_id=? AND settings_key=? AND page_index=?",
                               (doc_id, key, index))
                    else:
                        db.run("INSERT OR REPLACE INTO page_texts VALUES (?,?,?,?,?)",
                               (doc_id, key, index, text, method))
                pages.append(text)
                methods.add(method)
            text = "\n\n".join(pages).strip()
    except Exception as exc:
        db.log(doc_id, "preprocess", "error", f"{type(exc).__name__}: {exc}")
        return "error"

    if not text:
        if scope == "edges":
            db.log(doc_id, "preprocess", "expanded", "Prima e ultima pagina senza testo")
            return preprocess_document(db, settings, doc_id, full=True)
        db.log(doc_id, "preprocess", "error", "No text extracted")
        return "error"

    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    current = db.current_text(doc_id)
    method = "mixed" if len(methods) > 1 else next(iter(methods))
    pages_read = f"1 e {n_pages}" if scope == "edges" else f"tutte ({n_pages})"
    detail = (f"Pagine: {pages_read} | Estratte ora: {len(pages) - reused} | Riutilizzate: {reused} | "
              f"Metodo: {method} | Caratteri: {len(text)}")
    if (current and current["text_sha256"] == digest and current["normalizer_version"] == NORMALIZER_VERSION
            and current["scope"] == scope and current["pseudonymised"] == settings.pseudonymise):
        db.log(doc_id, "preprocess", "unchanged", f"Testo v{current['version']} | {detail}")
        return "unchanged"

    extractor = "pymupdf+tesseract" if "ocr" in methods else "pymupdf"
    version = db.add_text_version(
        doc_id, extractor=extractor, extraction_method=method, scope=scope,
        normalizer_version=NORMALIZER_VERSION, pseudonymised=settings.pseudonymise,
        n_pages=n_pages, n_chars=len(text), text_sha256=digest, text=text,
    )
    db.log(doc_id, "preprocess", "ok", f"Testo v{version} | {detail}")
    return "new"


def preprocess_all(db: Database, settings: Settings, force: bool = False,
                   progress: Callable[[int, int, str], None] | None = None) -> dict[str, int]:
    """progress(done, total, doc_id) is called before each document."""
    results = {"new": 0, "unchanged": 0, "error": 0}
    docs = db.documents_to_preprocess(force=force)
    for done, doc in enumerate(docs):
        if progress:
            progress(done, len(docs), doc["doc_id"])
        results[preprocess_document(db, settings, doc["doc_id"], refresh=force)] += 1
    return results
