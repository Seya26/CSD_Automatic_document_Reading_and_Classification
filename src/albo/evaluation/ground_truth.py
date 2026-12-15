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
    if key == "uncertain":
        raise GroundTruthError(f"Riga {line}: UNCERTAIN non è ammessa come etichetta vera")
    if key not in _ALIASES:
        raise GroundTruthError(
            f"Riga {line}: doc_type sconosciuto {value!r} (ammessi: delibera, determinazione, determina, "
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
    rows: list[GoldRow] = []
    for cells in reader:
        cells = [cell.strip() for cell in cells]
        if not any(cells):
            continue
        if header is None:
            header = [cell.casefold() for cell in cells]
            missing = [name for name in ("file_code", "doc_type") if name not in header]
            if missing:
                raise GroundTruthError("Colonne obbligatorie mancanti nell'intestazione: " + ", ".join(missing))
            continue
        line = reader.line_num
        # Other columns (doc_subtype, act_number, ...) are ignored; empty cells mean "absent".
        values = {name: (cells[i] or None) if i < len(cells) else None for i, name in enumerate(header)}
        if not values.get("file_code"):
            raise GroundTruthError(f"Riga {line}: file_code mancante")
        if not values.get("doc_type"):
            raise GroundTruthError(f"Riga {line}: doc_type mancante")
        split = (values.get("split") or "").casefold() or None
        if split not in (None, "dev", "test"):
            raise GroundTruthError(f"Riga {line}: split {values['split']!r} non valido (ammessi: dev, test)")
        rows.append(GoldRow(
            line=line, file_code=values["file_code"], doc_type=parse_label(values["doc_type"], line),
            source_municipality=values.get("source_municipality"), split=split, notes=values.get("notes"),
        ))
    if header is None:
        raise GroundTruthError(f"{path.name}: file vuoto")
    return rows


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
