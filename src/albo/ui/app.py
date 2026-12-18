"""Web interface: the inbox with a button to classify everything, and one page per category where
a person reviews every proposal of the model. Start it from the project folder with:  python -m albo ui"""
from __future__ import annotations

import getpass
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

import streamlit as st

from albo.config import get_settings, move_legacy_layout
from albo.core.db import REVIEW_TYPES, Database
from albo.core.taxonomy import DocType

CATEGORIES = {
    DocType.DELIBERATION: ("Deliberations", ":material/gavel:"),
    DocType.DETERMINATION: ("Determinations", ":material/assignment:"),
    DocType.ORDINANCE: ("Ordinances", ":material/campaign:"),
    DocType.OTHER: ("Other", ":material/folder:"),
}
SUFFIXES = {".pdf", ".p7m"}
THUMBNAIL_WIDTH, PAGE_WIDTH = 200, 900  # pixels of the rendered pages
GRID_COLUMNS = 6
REFRESH_SECONDS = 2  # how often the folders are checked for new or removed files


def category_label(doc_type: str | None) -> str:
    return CATEGORIES[DocType(doc_type)][0] if doc_type else "—"


@st.cache_resource
def _open_database(data_dir: str, db_path: str) -> Database:
    """Once per data folder: move an old layout into place and open the database."""
    move_legacy_layout(get_settings())
    return Database(db_path)


def environment():
    settings = get_settings()
    return settings, _open_database(str(settings.data_dir), str(settings.db_path))


@st.cache_data(max_entries=2000)
def file_sha256(path: str, mtime: float) -> str:  # mtime: recompute when the file changes
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def files_in(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in SUFFIXES),
                  key=lambda p: p.name.casefold())


def modified(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime).strftime("%d %b %Y %H:%M")


def when(timestamp: str | None) -> str:
    """ISO time stored in UTC -> local time for display."""
    if not timestamp:
        return "—"
    return datetime.fromisoformat(timestamp).astimezone().strftime("%d %b %Y %H:%M")


def inbox_status(db: Database, path: Path) -> str:
    row = db.one("SELECT doc_id FROM inbox_files WHERE path=?", (str(path.resolve()),))
    if row is None:
        return "New"
    last = db.one("SELECT stage, status, message FROM processing_log WHERE doc_id=?"
                  " AND stage IN ('preprocess','classify') ORDER BY id DESC LIMIT 1", (row["doc_id"],))
    if last and last["status"] == "error":
        return f"Error: {last['message']}"
    return "Imported, waiting"


@st.cache_data(max_entries=500, show_spinner=False)
def render_page(path: str, mtime: float, page: int, width: int) -> tuple[bytes | None, int]:
    """PNG of one page (of the PDF inside a P7M too) and the number of pages; (None, 0) if unreadable,
    e.g. a file still being copied. mtime is part of the cache key: a changed file is rendered again."""
    import pymupdf

    from albo.ingestion.p7m import extract_p7m, is_pdf

    try:
        data = Path(path).read_bytes()
        if not is_pdf(data):
            data = extract_p7m(data)
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            pages = len(pdf)
            current = pdf[min(page, pages - 1)]
            zoom = width / current.rect.width
            return current.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png"), pages
    except Exception:
        return None, 0


# ---- classified documents and their review -------------------------------------------------

@dataclass
class Classified:
    """A PDF of a category folder with what the model proposed and what a person decided."""

    path: Path
    doc_id: str | None = None
    proposed: str | None = None
    confidence: float | None = None
    evidence: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    review: dict | None = None  # decision in force: doc_type, reviewer, note, reviewed_at

    @property
    def reviewed(self) -> bool:
        return self.review is not None


def classified_files(db: Database, folder: Path) -> list[Classified]:
    docs = {row["sha256"]: row["doc_id"] for row in db.q("SELECT doc_id, sha256 FROM documents")}
    items = []
    for path in files_in(folder):
        try:
            doc_id = docs.get(file_sha256(str(path), path.stat().st_mtime))
        except OSError:  # moved meanwhile
            continue
        item = Classified(path, doc_id)
        if doc_id:
            if prediction := db.latest_prediction(doc_id):
                record = json.loads(prediction["record_json"])
                item.proposed, item.confidence = record["doc_type"], record.get("type_confidence")
                item.evidence = record.get("type_evidence")
                item.model, item.prompt_version = prediction["model"], prediction["prompt_version"]
            if review := db.latest_review(doc_id):
                item.review = dict(review)
        items.append(item)
    return items


def reviewer_name() -> str:
    return (st.session_state.get("reviewer") or "").strip()


def _close_review() -> None:
    st.session_state.pop("review_file", None)


def page_viewer(path: Path, key: str) -> None:
    """The pages of a document, one at a time, with a page selector."""
    mtime = path.stat().st_mtime
    _, pages = render_page(str(path), mtime, 0, THUMBNAIL_WIDTH)
    if not pages:
        st.error("The file cannot be read: it may be damaged or still being copied.")
        return
    page = 1
    if pages > 1:
        page = st.number_input(f"Page (of {pages})", min_value=1, max_value=pages, value=1, step=1, key=key)
    image, _ = render_page(str(path), mtime, page - 1, PAGE_WIDTH)
    st.image(image, width="stretch")


def review_panel(item: Classified) -> None:
    from albo.review import reopen_review, review_document

    settings, db = environment()
    st.markdown("#### AI proposal")
    if item.proposed:
        confidence = f" · confidence {item.confidence:.0%}" if item.confidence is not None else ""
        st.markdown(f"**{category_label(item.proposed)}**{confidence}")
        if item.evidence:
            st.markdown(f"> {item.evidence}")
        st.caption(f"Model {item.model} · prompt {item.prompt_version}")
    else:
        st.caption("No proposal of the model for the current text.")

    st.markdown("#### Human review")
    if item.reviewed:
        decision = item.review
        corrected = decision["doc_type"] != item.proposed
        st.success(f"**{category_label(decision['doc_type'])}** — "
                   f"{'corrected' if corrected else 'confirmed'} by {decision['reviewer'] or 'unknown'} "
                   f"on {when(decision['reviewed_at'])}", icon=":material/verified:")
        if decision["note"]:
            st.markdown(f"*Note:* {decision['note']}")
        if st.button("Reopen review", icon=":material/undo:", key=f"reopen-{item.doc_id}"):
            reopen_review(db, settings, item.doc_id, reviewer=reviewer_name())
            st.session_state["toast"] = f"Review of {item.path.name} reopened"
            _close_review()
            st.rerun()
        return

    st.caption("The model only proposes: the category becomes final when a person confirms or corrects it.")
    choices = list(REVIEW_TYPES)
    choice = st.radio("Category", choices, format_func=category_label, key=f"choice-{item.doc_id}",
                      index=choices.index(item.proposed) if item.proposed in choices else None)
    note = st.text_area("Note (optional)", key=f"note-{item.doc_id}", height=80)
    reviewer = reviewer_name()
    if not reviewer:
        st.warning("Enter your name in the sidebar before reviewing.")
    label = "Confirm AI proposal" if choice == item.proposed else "Save correction"
    if st.button(label, type="primary", icon=":material/check:", disabled=not (choice and reviewer),
                 key=f"save-{item.doc_id}", width="stretch"):
        review_document(db, settings, item.doc_id, choice, reviewer=reviewer, note=note)
        moved = "" if choice == item.proposed else f", moved to {category_label(choice)}"
        st.session_state["toast"] = f"{item.path.name}: {category_label(choice)} saved{moved}"
        _close_review()
        st.rerun()


@st.dialog("Review", width="large", on_dismiss=_close_review)
def review_dialog(item: Classified) -> None:
    st.subheader(item.path.name)
    left, right = st.columns([3, 2], gap="large")
    with left:
        page_viewer(item.path, key=f"page-{item.path.name}")
        st.download_button("Download PDF", item.path.read_bytes(), file_name=item.path.name,
                           mime="application/pdf", icon=":material/download:")
    with right:
        if item.doc_id:
            review_panel(item)
        else:
            st.warning("This file is not in the database (copied here by hand?): it cannot be reviewed.")


# ---- previews ------------------------------------------------------------------------------

def preview_grid(paths: list[Path], key: str, card: Callable[[Path], None], session_key: str) -> None:
    """Thumbnails of the first page, GRID_COLUMNS per row, each with an Open button."""
    for start in range(0, len(paths), GRID_COLUMNS):
        for column, path in zip(st.columns(GRID_COLUMNS), paths[start:start + GRID_COLUMNS]):
            with column.container(border=True):
                image, pages = render_page(str(path), path.stat().st_mtime, 0, THUMBNAIL_WIDTH)
                if image:
                    st.image(image, width="stretch")
                else:
                    st.caption(":material/visibility_off: No preview")
                st.markdown(f"**{path.name}**")
                card(path)
                if st.button("Open", key=f"open-{key}-{path.name}", icon=":material/visibility:",
                             width="stretch", disabled=not image):
                    st.session_state[session_key] = str(path)
                    st.rerun()


def _close_preview() -> None:
    st.session_state.pop("preview", None)


@st.dialog("Preview", width="large", on_dismiss=_close_preview)
def preview_dialog(path: Path) -> None:
    st.subheader(path.name)
    page_viewer(path, key="inbox-page")
    st.download_button("Download", path.read_bytes(), file_name=path.name, icon=":material/download:")


def status_badge(status: str) -> None:
    if status.startswith("Error"):
        st.badge("Error", icon=":material/error:", color="red")
        st.caption(status.removeprefix("Error: "))
    elif status == "New":
        st.badge(status, icon=":material/fiber_new:", color="blue")
    else:
        st.badge(status, icon=":material/schedule:", color="gray")


def review_badge(item: Classified) -> None:
    if item.confidence is not None:
        st.caption(f"AI: {category_label(item.proposed)} · {item.confidence:.0%}")
    if item.reviewed:
        corrected = item.review["doc_type"] != item.proposed
        st.badge("Corrected" if corrected else "Reviewed", icon=":material/verified:", color="green")
    elif item.doc_id:
        st.badge("To review", icon=":material/rate_review:", color="orange")
    else:
        st.badge("Unknown file", icon=":material/help:", color="gray")


# ---- classification ------------------------------------------------------------------------

def run_classification(settings, db: Database) -> str:
    from albo.ingestion import ingest_local
    from albo.llm import classify_all
    from albo.llm.client import create_client
    from albo.preprocessing import preprocess_all

    def name(doc_id: str) -> str:
        doc = db.get_document(doc_id)
        return doc["original_name"] or doc_id

    with st.status("Classifying…", expanded=True) as status:
        st.write("Importing the inbox files")
        ingested = ingest_local(db, settings, settings.inbox_dir)

        st.write("Reading the text")
        bar = st.progress(0.0)
        preprocess_all(db, settings, progress=lambda done, total, doc_id: bar.progress(
            done / total, text=f"{done + 1}/{total} · {name(doc_id)}"))
        bar.progress(1.0, text="Text read")

        try:
            client = create_client(settings)
        except (RuntimeError, ValueError) as exc:
            status.update(label="Model not available", state="error")
            return f"error:{exc}"
        st.write(f"Classifying with {settings.llm_provider} / {client.model}")
        bar = st.progress(0.0)
        results = classify_all(db, settings, client, progress=lambda done, total, doc_id: bar.progress(
            done / total, text=f"{done + 1}/{total} · {name(doc_id)}"))
        bar.progress(1.0, text="Classification finished")
        status.update(label="Classification finished", state="complete", expanded=False)

    summary = f"{results['classified']} classified, {results['error']} failed"
    if ingested["skipped"]:
        summary += f", {ingested['skipped']} invalid files"
    summary += ". Every proposal now waits for a human review."
    return ("warning:" if results["error"] or ingested["skipped"] else "success:") + summary


def save_uploads(settings, uploads) -> str:
    """Put the uploaded files in the inbox; returns a "kind:text" message like run_classification."""
    from albo.ingestion.inbox import add_to_inbox

    added, present, rejected = [], [], []
    for upload in uploads:
        try:
            path, new = add_to_inbox(settings, upload.name, upload.getvalue())
        except ValueError as exc:
            rejected.append(f"{upload.name} ({exc})")
            continue
        (added if new else present).append(path.name)
    parts = []
    if added:
        parts.append(f"{len(added)} file{'s' if len(added) != 1 else ''} added to the inbox: {', '.join(added)}")
    if present:
        parts.append(f"Already in the inbox: {', '.join(present)}")
    if rejected:
        parts.append(f"Not added: {'; '.join(rejected)}")
    return ("warning:" if rejected or not added else "success:") + ". ".join(parts) + "."


def upload_panel(settings) -> None:
    """Upload PDF or P7M files into the inbox. The uploader gets a new key after each save, so it empties."""
    key = f"upload-{st.session_state.get('upload_round', 0)}"
    with st.expander("Upload documents", icon=":material/upload_file:", expanded=not files_in(settings.inbox_dir)):
        uploads = st.file_uploader("PDF or P7M files", type=["pdf", "p7m"], accept_multiple_files=True,
                                   key=key, label_visibility="collapsed")
        if st.button("Add to inbox", icon=":material/move_to_inbox:", disabled=not uploads, key="add-to-inbox"):
            st.session_state["last_run"] = save_uploads(settings, uploads)
            st.session_state["upload_round"] = st.session_state.get("upload_round", 0) + 1
            st.rerun()


# ---- pages ---------------------------------------------------------------------------------

def inbox_page() -> None:
    settings, db = environment()
    st.title("Documents to classify")

    if message := st.session_state.pop("last_run", None):
        kind, text = message.split(":", 1)
        {"success": st.success, "warning": st.warning, "error": st.error}[kind](text)

    files = files_in(settings.inbox_dir)
    left, right = st.columns([3, 1], vertical_alignment="bottom")
    left.metric("Files in the inbox", len(files))
    if right.button("Classify all", type="primary", icon=":material/play_arrow:",
                    disabled=not files, width="stretch"):
        st.session_state["last_run"] = run_classification(settings, db)
        st.rerun()
    upload_panel(settings)

    if not files:
        st.info("The inbox is empty. Upload PDF or P7M files above, or copy them into the inbox folder: "
                "they appear here automatically.")
        return
    view = st.segmented_control("View", ["Previews", "Table"], default="Previews", key="inbox_view",
                                label_visibility="collapsed")
    if view == "Table":
        st.dataframe(
            [{"File": p.name, "Size (KB)": round(p.stat().st_size / 1024, 1), "Added": modified(p),
              "Status": inbox_status(db, p)} for p in files],
            hide_index=True, width="stretch",
        )
    else:
        def card(path: Path) -> None:
            _, pages = render_page(str(path), path.stat().st_mtime, 0, THUMBNAIL_WIDTH)
            st.caption(f"{pages} page{'s' if pages != 1 else ''} · {modified(path)}" if pages else modified(path))
            status_badge(inbox_status(db, path))
        preview_grid(files, "inbox", card, "preview")
    # The preview stays open when the page is redrawn for a new file; it closes if its file is gone.
    if selected := st.session_state.get("preview"):
        if Path(selected).is_file():
            preview_dialog(Path(selected))
        else:
            _close_preview()
    st.caption("Classified files are removed from the inbox; files that fail stay here and are retried "
               "with the next “Classify all”. The page refreshes by itself when a file is added or removed.")


def category_page(category: DocType) -> None:
    settings, db = environment()
    title, _ = CATEGORIES[category]
    st.title(title)
    folder = settings.classified_dir / category.value
    if message := st.session_state.pop("toast", None):
        st.toast(message, icon=":material/check_circle:")

    items = classified_files(db, folder)
    pending = sum(1 for item in items if item.doc_id and not item.reviewed)
    a, b, c = st.columns(3)
    a.metric("Documents", len(items))
    b.metric("To review", pending)
    c.metric("Reviewed", sum(item.reviewed for item in items))
    if not items:
        st.info("No documents in this category.")
        return

    left, right = st.columns([2, 3], vertical_alignment="bottom")
    show = left.segmented_control("Show", ["All", "To review", "Reviewed"], default="All",
                                  key=f"filter-{category.value}", label_visibility="collapsed")
    query = right.text_input("Search by file name", placeholder="e.g. PES-2026", key=f"search-{category.value}",
                             label_visibility="collapsed")
    shown = [item for item in items if query.casefold() in item.path.name.casefold()
             and (show in (None, "All") or (show == "Reviewed") == item.reviewed)]
    st.caption(f"{len(shown)} of {len(items)} documents")

    by_path = {item.path: item for item in shown}
    preview_grid(list(by_path), category.value, lambda path: review_badge(by_path[path]), "review_file")
    if selected := st.session_state.get("review_file"):
        item = next((i for i in items if str(i.path) == selected), None)
        if item and item.path.is_file():
            review_dialog(item)
        else:
            _close_review()


def folders_signature(settings) -> tuple:
    """Names, sizes and times of the files in the inbox and in the category folders."""
    folders = [settings.inbox_dir] + [settings.classified_dir / category.value for category in CATEGORIES]
    signature = []
    for folder in folders:
        for path in files_in(folder):
            try:
                info = path.stat()
            except OSError:  # removed while listing
                continue
            signature.append((str(path), info.st_size, info.st_mtime_ns))
    return tuple(signature)


@st.fragment(run_every=REFRESH_SECONDS)
def watch_folders() -> None:
    """Every few seconds: redraw the whole app if a file was added, removed or changed."""
    settings, _ = environment()
    if folders_signature(settings) != st.session_state.get("folders_signature"):
        st.rerun()


def _category(category: DocType):
    def page() -> None:
        category_page(category)
    return page


def page_title(db: Database, folder: Path, title: str) -> str:
    items = classified_files(db, folder)
    pending = sum(1 for item in items if item.doc_id and not item.reviewed)
    return f"{title} ({len(items)}, {pending} to review)" if pending else f"{title} ({len(items)})"


def main() -> None:
    st.set_page_config(page_title="Albo – classification", page_icon=":material/inbox:", layout="wide")
    settings, db = environment()
    st.session_state["folders_signature"] = folders_signature(settings)
    watch_folders()
    st.session_state.setdefault("reviewer", getpass.getuser())
    st.sidebar.text_input("Reviewer", key="reviewer", help="Your name is saved with every review decision.")
    inbox = st.Page(inbox_page, title=f"Inbox ({len(files_in(settings.inbox_dir))})",
                    icon=":material/inbox:", url_path="inbox", default=True)
    categories = [
        st.Page(_category(category), title=page_title(db, settings.classified_dir / category.value, title),
                icon=icon, url_path=category.value.lower())
        for category, (title, icon) in CATEGORIES.items()
    ]
    st.navigation({"To classify": [inbox], "Classified documents": categories}).run()


if __name__ == "__main__":  # streamlit run executes the file as __main__
    main()
