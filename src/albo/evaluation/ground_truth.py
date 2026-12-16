"""Reading the labelled CSV (exported from Excel) and finding the file of each row."""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from pathlib import Path

LABELS = ("DELIBERATION", "DETERMINATION", "ORDINANCE", "OTHER")

# Italian labels used in the spreadsheet, plus the English values of the pipeline.
_ALIASES = {
    "delibera": "DELIBERATION", "deliberazione": "DELIBERATION",
    "determinazione": "DETERMINATION", "determina": "DETERMINATION",
    "ordinanza": "ORDINANCE",
    "altro": "OTHER",
    **{label.casefold(): label for label in LABELS},
}


# Accepted header names for each field, first match wins. The current spreadsheet uses
# id/file, comune and document_type; the older one file_code, source_municipality and doc_type.
_COLUMNS = {
    "file_code": ("file_code", "file", "id"),
    "doc_type": ("document_type", "doc_type"),
    "source_municipality": ("source_municipality", "comune"),
    "split": ("split",),
    "notes": ("notes",),
}


class GroundTruthError(ValueError):
    """The CSV cannot be used as it is: the message says which row to fix."""


@dataclass(frozen=True)
class GoldRow:
    line: int
    file_code: str
    doc_type: str
    source_municipality: str | None = None
    split: str | None = None
    notes: str | None = None


def parse_label(value: str, line: int) -> str:
    key = value.strip().casefold()
    if key not in _ALIASES:
        raise GroundTruthError(
            f"Riga {line}: categoria sconosciuta {value!r} (ammessi: delibera, determinazione, determina, "
            "ordinanza, altro oppure DELIBERATION, DETERMINATION, ORDINANCE, OTHER)"
        )
    return _ALIASES[key]


def read_ground_truth(path: Path) -> list[GoldRow]:
    """Read the CSV: UTF-8 with or without BOM, ',' or ';' chosen from the header, blank rows skipped."""
    text = path.read_text(encoding="utf-8-sig")
    header_line = next((line for line in text.splitlines() if line.strip()), "")
    delimiter = ";" if header_line.count(";") > header_line.count(",") else ","
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    header: list[str] | None = None
    columns: dict[str, int] = {}
    rows: list[GoldRow] = []
    for cells in reader:
        cells = [cell.strip() for cell in cells]
        if not any(cells):
            continue
        if header is None:
            header = [cell.casefold() for cell in cells]
            for field, names in _COLUMNS.items():
                found = next((name for name in names if name in header), None)
                if found:
                    columns[field] = header.index(found)
            missing = [" o ".join(_COLUMNS[f]) for f in ("file_code", "doc_type") if f not in columns]
            if missing:
                raise GroundTruthError("Colonne obbligatorie mancanti nell'intestazione: " + ", ".join(missing))
            continue
        line = reader.line_num
        # Other columns (act_number, subject, ...) are ignored: only the category is evaluated.
        values = {field: (cells[i] or None) if i < len(cells) else None for field, i in columns.items()}
        if not values.get("file_code"):
            raise GroundTruthError(f"Riga {line}: codice del file mancante")
        if not values.get("doc_type"):
            raise GroundTruthError(f"Riga {line}: categoria (document_type) mancante")
        split = (values.get("split") or "").casefold() or None
        if split not in (None, "dev", "test"):
            raise GroundTruthError(f"Riga {line}: split {values['split']!r} non valido (ammessi: dev, test)")
        rows.append(GoldRow(
            line=line, file_code=_strip_extension(values["file_code"]), doc_type=parse_label(values["doc_type"], line),
            source_municipality=values.get("source_municipality"), split=split, notes=values.get("notes"),
        ))
    if header is None:
        raise GroundTruthError(f"{path.name}: file vuoto")
    return rows


def _strip_extension(name: str) -> str:
    """'CM_0001.pdf' -> 'CM_0001': the 'file' column holds the name with its extension."""
    for suffix in (".p7m", ".pdf"):
        if name.casefold().endswith(suffix):
            name = name[: -len(suffix)]
    return name


def _code_of(path: Path) -> str:
    """'PES-2026-001.pdf.p7m' -> 'pes-2026-001'."""
    name = path.name.casefold()
    for suffix in (".p7m", ".pdf"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    return name


def index_files(folder: Path) -> dict[str, list[Path]]:
    """Files in the folder (.pdf or .p7m) grouped by name without extension, case ignored."""
    if not folder.is_dir():
        raise GroundTruthError(f"Cartella non trovata: {folder}")
    index: dict[str, list[Path]] = {}
    for path in sorted(folder.iterdir()):
        if path.is_file() and path.suffix.casefold() in (".pdf", ".p7m"):
            index.setdefault(_code_of(path), []).append(path)
    return index
