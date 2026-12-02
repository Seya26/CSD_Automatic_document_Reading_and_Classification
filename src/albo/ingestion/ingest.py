"""Store raw documents (Gantt tasks 16-17): metadata + de-duplication by content hash."""
from __future__ import annotations

import csv
import hashlib
import re
from tempfile import NamedTemporaryFile
from pathlib import Path
from urllib.parse import unquote, urlsplit

from ..config import Settings, resolve_raw_pdf
from ..db import Database
from ..values import parse_date
from .adapters import build_adapter
from .p7m import extract_p7m, is_pdf


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-") or "unknown"


def ingest_bytes(db: Database, settings: Settings, data: bytes, *, municipality: str,
                 declared_type: str | None = None, published_at: str | None = None,
                 source_url: str | None = None, original_name: str | None = None) -> tuple[str, bool]:
    """Store one PDF, or the PDF inside a signed .p7m. Returns (doc_id, created);
    created is False for a duplicate. The hash is computed on the PDF, so the same
    act published both as PDF and as P7M is stored once."""
    unwrapped = not is_pdf(data)
    if unwrapped:
        data = extract_p7m(data)  # ValueError if it is neither a PDF nor a P7M containing one
    sha = hashlib.sha256(data).hexdigest()
    doc_id = sha[:12]
    folder = settings.raw_dir / slugify(municipality)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{doc_id}.pdf"
    with db.conn() as conn:
        created = db.add_document(
            conn, doc_id=doc_id, sha256=sha, municipality=municipality, declared_type=declared_type,
            published_at=published_at, source_url=source_url, raw_path=str(path),
            original_name=original_name if original_name != path.name else None,
        )
        if not created:
            row = conn.execute("SELECT raw_path FROM documents WHERE sha256=?", (sha,)).fetchone()
            path = resolve_raw_pdf(row["raw_path"], settings.raw_dir)
        if created or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                temporary = Path(tmp.name)
            try:
                temporary.write_bytes(data)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
    if created:
        db.log(doc_id, "ingest", "ok", (source_url or "local") + (" (extracted from P7M)" if unwrapped else ""))
    else:
        db.log(doc_id, "ingest", "cached", "PDF already acquired")
    return doc_id, created


def ingest_local(db: Database, settings: Settings, folder: Path,
                 municipality: str | None = None) -> dict[str, int]:
    """Import PDFs already downloaded by hand. Optional metadata.csv with the columns
    filename, declared_type, published_at, source_url."""
    meta: dict[str, dict] = {}
    meta_file = folder / "metadata.csv"
    if meta_file.exists():
        with meta_file.open(newline="", encoding="utf-8") as fh:
            meta = {row["filename"]: row for row in csv.DictReader(fh)}
    counts = {"added": 0, "duplicates": 0, "skipped": 0}
    for pdf in sorted(p for p in folder.iterdir() if p.suffix.lower() in {".pdf", ".p7m"}):
        row = meta.get(pdf.name, {})
        published = row.get("published_at") or None
        try:
            _, created = ingest_bytes(
                db, settings, pdf.read_bytes(), municipality=municipality or "", original_name=pdf.name,
                declared_type=row.get("declared_type") or None,
                published_at=parse_date(published) or published,
                source_url=row.get("source_url") or None,
            )
        except ValueError as exc:
            db.log(None, "ingest", "skipped", f"{pdf.name}: {exc}")
            counts["skipped"] += 1
            continue
        counts["added" if created else "duplicates"] += 1
    return counts


def run_ingest(db: Database, settings: Settings, slug: str, limit: int | None = None) -> dict[str, int]:
    adapter = build_adapter(slug, settings)
    counts = {"added": 0, "duplicates": 0, "skipped": 0, "errors": 0}
    for remote in adapter.list_documents(limit):
        try:
            known = db.one("SELECT raw_path, sha256 FROM documents WHERE source_url=?", (remote.url,))
            if known:
                stored = resolve_raw_pdf(known["raw_path"], settings.raw_dir)
                if stored.is_file() and hashlib.sha256(stored.read_bytes()).hexdigest() == known["sha256"]:
                    counts["duplicates"] += 1
                    continue
            data = adapter.download(remote)
            filename = Path(unquote(urlsplit(remote.url).path)).name
            _, created = ingest_bytes(
                db, settings, data, municipality=adapter.name, declared_type=remote.declared_type,
                published_at=remote.published_at, source_url=remote.url,
                original_name=filename if filename.lower().endswith((".pdf", ".p7m")) else None,
            )
            counts["added" if created else "duplicates"] += 1
        except ValueError as exc:  # not a PDF, too large
            db.log(None, "ingest", "skipped", f"{remote.url}: {exc}")
            counts["skipped"] += 1
        except Exception as exc:  # network errors, robots.txt, ...
            db.log(None, "ingest", "error", f"{remote.url}: {exc}")
            counts["errors"] += 1
    return counts
