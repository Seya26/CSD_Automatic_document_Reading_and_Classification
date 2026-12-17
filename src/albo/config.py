"""Runtime settings, read from environment variables (see .env.example)."""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath


def resolve_raw_pdf(raw_path: str, raw_dir: Path) -> Path:
    """Resolve an archived PDF after moving the shared data folder between hosts."""
    original = Path(raw_path)
    if original.is_file():
        return original
    parts = PureWindowsPath(raw_path).parts
    if len(parts) >= 3 and parts[-3] == "raw" and ".." not in parts[-2:]:
        return raw_dir.joinpath(*parts[-2:])
    return original


def _move_into(old: Path, new: Path) -> bool:
    """Move a file or folder unless the new one exists; folders are merged entry by entry."""
    if not old.exists():
        return False
    if not new.exists():
        new.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(old, new)
        return True
    if not (old.is_dir() and new.is_dir()):
        return False
    moved = False
    for child in list(old.iterdir()):
        moved |= _move_into(child, new / child.name)
    if not any(old.iterdir()):
        old.rmdir()
    return moved


def move_legacy_layout(settings: "Settings") -> list[str]:
    """Move the files of the old flat data/ folder to data/work and data/output (once).
    Paths set through environment variables are left alone."""
    data = settings.data_dir
    moves = [(data / "raw", settings.raw_dir), (data / "eval", settings.output_dir / "eval"),
             (data / "final_records.jsonl", settings.output_dir / "final_records.jsonl")]
    if settings.classified_dir == settings.output_dir / "classified":
        moves.append((data / "classified", settings.classified_dir))
    if settings.db_path == data / "work" / "albo.db":
        moves += [(data / f"albo.db{suffix}", data / "work" / f"albo.db{suffix}") for suffix in ("", "-wal", "-shm")]
    return [f"{old.relative_to(data)} -> {new}" for old, new in moves if _move_into(old, new)]


def _bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    db_path: Path
    raw_dir: Path
    config_dir: Path
    ollama_model: str
    ollama_base_url: str
    ollama_num_ctx: int
    llm_max_chars: int
    ocr_lang: str
    ocr_min_chars_per_page: int
    pseudonymise: bool
    request_delay_s: float
    max_download_mb: int
    user_agent: str
    llm_provider: str = "ollama"
    gemini_model: str = "gemini-3.5-flash-lite"
    classified_dir: Path | None = None
    inbox_dir: Path | None = None

    def __post_init__(self):
        if self.classified_dir is None:
            object.__setattr__(self, "classified_dir", self.output_dir / "classified")
        if self.inbox_dir is None:
            object.__setattr__(self, "inbox_dir", self.data_dir / "input" / "inbox")

    @property
    def output_dir(self) -> Path:
        """Results: category folders, evaluations, final records."""
        return self.data_dir / "output"

    @property
    def classification_model(self) -> str:
        if self.llm_provider == "gemini":
            return self.gemini_model
        if self.llm_provider == "ollama":
            return self.ollama_model
        raise ValueError("ALBO_LLM_PROVIDER deve essere gemini oppure ollama")

    @property
    def municipalities_file(self) -> Path:
        return self.config_dir / "municipalities.yaml"

    @property
    def fewshot_file(self) -> Path:
        return self.config_dir / "fewshot.json"

    @property
    def eval_dir(self) -> Path:
        """Evaluation set: eval_pdf/ with the documents and ground_truth.csv with their categories."""
        return self.data_dir / "input" / "eval"


def get_settings() -> Settings:
    data_dir = Path(os.environ.get("ALBO_DATA_DIR", "data")).resolve()
    config_dir = Path(os.environ.get("ALBO_CONFIG_DIR", "config")).resolve()
    return Settings(
        data_dir=data_dir,
        db_path=Path(os.environ.get("ALBO_DB_PATH", data_dir / "work" / "albo.db")).resolve(),
        raw_dir=data_dir / "work" / "raw",
        config_dir=config_dir,
        inbox_dir=Path(os.environ.get("ALBO_INBOX_DIR", data_dir / "input" / "inbox")).resolve(),
        classified_dir=Path(os.environ.get("ALBO_CLASSIFIED_DIR", data_dir / "output" / "classified")).resolve(),
        llm_provider=os.environ.get("ALBO_LLM_PROVIDER", "ollama").strip().lower(),
        gemini_model=os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        ollama_model=os.environ.get("OLLAMA_MODEL", "qwen3:4b"),
        ollama_base_url=os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
        ollama_num_ctx=int(os.environ.get("OLLAMA_NUM_CTX", "8192")),
        llm_max_chars=int(os.environ.get("ALBO_LLM_MAX_CHARS", "12000")),
        ocr_lang=os.environ.get("ALBO_OCR_LANG", "ita"),
        ocr_min_chars_per_page=int(os.environ.get("ALBO_OCR_MIN_CHARS_PER_PAGE", "100")),
        pseudonymise=_bool("ALBO_PSEUDONYMISE", True),
        request_delay_s=float(os.environ.get("ALBO_REQUEST_DELAY_S", "1.5")),
        max_download_mb=int(os.environ.get("ALBO_MAX_DOWNLOAD_MB", "50")),
        user_agent=os.environ.get(
            "ALBO_USER_AGENT", "albo-pipeline/0.1 (university research project)"
        ),
    )
