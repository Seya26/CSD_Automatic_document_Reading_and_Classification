"""Look of the review app: one stylesheet and a few small HTML components.

Design idea: the document is the hero. It is shown as a sheet of paper and the evidence the model
relied on is marked with a highlighter, so a reviewer can verify a value by looking at the page.
Everything else stays quiet: one navy for actions, amber and red only where something needs attention.
"""
from __future__ import annotations

import html

import streamlit as st

CSS = """
@import url('https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,500..800&family=Instrument+Sans:wght@400;500;600&family=Newsreader:opsz,wght@6..72,400;6..72,600&display=swap');

:root {
  --ink: #1A2036; --muted: #626A80; --line: #DDE1EC; --paper: #FFFFFF; --bg: #F6F7FA;
  --cobalt: #34509E; --cobalt-deep: #243A7A; --tint: #EAEEF7; --marker: #FFE88A;
  --flag: #D9792B; --flag-bg: #FBEBDC; --ok: #2E8A6B; --ok-bg: #DDF0E9; --bad: #C23B52;
  --display: 'Bricolage Grotesque', 'Instrument Sans', system-ui, sans-serif;
}

html, body, [class*="css"], .stApp { font-family: 'Instrument Sans', system-ui, sans-serif; }
.stApp { background: var(--bg); }
#MainMenu, footer, [data-testid="stDecoration"] { visibility: hidden; }
header[data-testid="stHeader"] { background: transparent; }
.block-container { padding-top: 2.4rem; padding-bottom: 4rem; max-width: 1320px; }

/* ---- sidebar: a block of colour that gives the app its identity ---- */
section[data-testid="stSidebar"] { border-right: 0; }
section[data-testid="stSidebar"] .block-container { padding-top: 1.8rem; }
section[data-testid="stSidebar"] * { color: #fff; }
.brand { font-family: var(--display); font-weight: 700; font-size: 2.1rem; line-height: .95; letter-spacing: -.03em; }
.brand small { display: block; font-family: 'Instrument Sans', sans-serif; font-weight: 400; font-size: .84rem;
               letter-spacing: 0; line-height: 1.35; opacity: .8; margin-top: .55rem; max-width: 18ch; }
section[data-testid="stSidebar"] [role="radiogroup"] { gap: .2rem; }
section[data-testid="stSidebar"] [role="radiogroup"] label {
  padding: .6rem .9rem; border-radius: 10px; width: 100%; cursor: pointer; transition: background .12s;
  font-family: var(--display); font-weight: 600; font-size: 1.05rem; letter-spacing: -.01em;
}
section[data-testid="stSidebar"] [role="radiogroup"] label:hover { background: rgba(255,255,255,.12); }
section[data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) { background: #fff; }
section[data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) * { color: var(--cobalt); }
section[data-testid="stSidebar"] [data-testid="stRadioOption"] > div > div:first-child { display: none !important; }
section[data-testid="stSidebar"] [data-testid="stRadioOption"] p { font-family: var(--display) !important; font-family: var(--display); font-weight: 600 !important; font-size: 1.1rem !important; letter-spacing: -.01em; opacity: 1; }
section[data-testid="stSidebar"] input { color: #fff; -webkit-text-fill-color: #fff; }
section[data-testid="stSidebar"] input::placeholder { color: rgba(255,255,255,.55); -webkit-text-fill-color: rgba(255,255,255,.55); }
section[data-testid="stSidebar"] label p { font-size: .85rem; opacity: .9; }

/* ---- page header ---- */
.page-head { margin-bottom: 1.6rem; }
.page-head h1 { font-family: var(--display); font-size: 3rem; font-weight: 700; letter-spacing: -.035em; line-height: 1;
                margin: 0; padding: 0; color: var(--ink); }
.page-head p { margin: .7rem 0 0; color: var(--muted); max-width: 60ch; line-height: 1.5; font-size: 1.02rem; }

/* ---- the document, shown as a sheet of paper ---- */
.meta { display: flex; flex-wrap: wrap; gap: .4rem; margin-bottom: .8rem; }
.chip { background: var(--tint); border-radius: 999px; padding: .22rem .75rem; font-size: .8rem; color: var(--muted); }
.chip b { color: var(--ink); font-weight: 600; }
.chip a { color: var(--cobalt); font-weight: 600; text-decoration: none; }
.sheet-wrap { position: relative; }
.sheet {
  background: var(--paper); border-radius: 3px; padding: 2.6rem 2.8rem; border-top: 5px solid var(--cobalt);
  box-shadow: 0 2px 4px rgba(18,20,43,.06), 0 24px 40px -24px rgba(18,20,43,.35);
  font-family: 'Newsreader', Georgia, serif; font-size: 1.06rem; line-height: 1.7; color: #1a1d33;
  white-space: pre-wrap; max-height: 74vh; overflow: auto; overflow-wrap: anywhere;
}
.sheet mark { background: var(--marker); color: inherit; padding: .04em .18em; border-radius: 3px;
              box-decoration-break: clone; -webkit-box-decoration-break: clone; }
.legend { font-size: .84rem; color: var(--muted); margin: .8rem 0 0; }
.legend mark { background: var(--marker); padding: 0 .35em; border-radius: 3px; color: var(--ink); }

/* ---- verification panel ---- */
.panel-title { font-family: var(--display); font-size: 1.5rem; font-weight: 700; letter-spacing: -.02em; margin: 0 0 .8rem; }
.issue { background: var(--flag-bg); border-radius: 10px; padding: .65rem .9rem; margin-bottom: .5rem; font-size: .9rem;
         line-height: 1.4; color: #6b3a10; display: flex; gap: .6rem; }
.issue::before { content: ""; flex: 0 0 4px; border-radius: 2px; background: var(--flag); }
.issue span { flex: 1; }
.issue b { font-weight: 600; }

/* ---- what the system read: one row per value ---- */
.proposal { display: flex; justify-content: space-between; align-items: baseline; gap: 1rem; padding: .55rem 0 .15rem;
            border-top: 1px solid var(--line); }
.proposal .k { color: var(--muted); font-size: .85rem; flex: 0 0 auto; }
.proposal .v { font-weight: 600; text-align: right; overflow-wrap: anywhere; }
.proposal .v.none { color: var(--muted); font-weight: 400; font-style: italic; }
.tag { background: var(--flag-bg); color: var(--flag); border-radius: 999px; font-size: .72rem; font-weight: 600; padding: .05rem .5rem; margin-left: .4rem; }
.ev-line { color: var(--muted); font-size: .78rem; font-style: italic; margin: 0 0 .5rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

/* ---- counters ---- */
.counter { display: flex; align-items: baseline; gap: .6rem; margin: .2rem 0 .8rem; }
.counter b { font-family: var(--display); font-size: 3.4rem; font-weight: 700; letter-spacing: -.04em; line-height: .9; color: var(--cobalt); }
.counter span { color: var(--ink); font-size: 1.05rem; font-weight: 500; }

/* ---- empty state ---- */
.empty { background: var(--paper); border-radius: 16px; padding: 3rem 2rem; text-align: center; border: 2px dashed var(--line); }
.empty h3 { margin: 0 0 .5rem; font-family: var(--display); font-size: 1.7rem; font-weight: 700; letter-spacing: -.02em; }
.empty p { margin: 0 auto; color: var(--muted); max-width: 46ch; line-height: 1.5; }

/* ---- Streamlit widgets ---- */
[data-testid="stMetric"] { background: var(--paper); border-radius: 14px; padding: 1.1rem 1.2rem 1rem; border-top: 4px solid var(--cobalt);
                           box-shadow: 0 10px 24px -18px rgba(18,20,43,.35); }
[data-testid="stMetricLabel"] p { color: var(--muted); font-size: .85rem; }
[data-testid="stMetricValue"] { font-family: var(--display); font-weight: 700; letter-spacing: -.03em; color: var(--ink); }
[data-testid="stForm"] { background: var(--paper); border: 0; border-radius: 16px; padding: 1.4rem 1.4rem .7rem;
                         box-shadow: 0 10px 24px -18px rgba(18,20,43,.35); }
.stTextInput input, .stTextArea textarea, .stSelectbox [data-baseweb="select"] > div { border-radius: 10px; }
.stButton button, .stFormSubmitButton button, .stDownloadButton button { border-radius: 999px; font-weight: 600; padding: .6rem 1.2rem; }
.stFormSubmitButton button[kind="primary"], .stDownloadButton button[kind="primary"] { background: var(--cobalt); border-color: var(--cobalt); color: #fff; }
.stFormSubmitButton button[kind="primary"]:hover { background: var(--cobalt-deep); border-color: var(--cobalt-deep); }
.stButton button:focus-visible, .stFormSubmitButton button:focus-visible, input:focus-visible, textarea:focus-visible { outline: 3px solid var(--marker); outline-offset: 2px; }
@media (max-width: 900px) { .sheet { padding: 1.3rem; } .page-head h1 { font-size: 2.2rem; } .block-container { padding-left: 1rem; padding-right: 1rem; } }
"""


def inject() -> None:
    st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)


def page_head(title: str, subtitle: str = "") -> None:
    st.markdown(f'<div class="page-head"><h1>{html.escape(title)}</h1>'
                + (f"<p>{html.escape(subtitle)}</p>" if subtitle else "") + "</div>", unsafe_allow_html=True)


def empty_state(title: str, text: str) -> None:
    st.markdown(f'<div class="empty"><h3>{html.escape(title)}</h3><p>{html.escape(text)}</p></div>', unsafe_allow_html=True)


def counter(value: int, label: str) -> None:
    st.markdown(f'<div class="counter"><b>{value}</b><span>{html.escape(label)}</span></div>', unsafe_allow_html=True)


TYPE_NAMES = {"DELIBERATION": "Deliberazione", "DETERMINATION": "Determinazione", "ORDINANCE": "Ordinanza",
              "OTHER": "Altro atto", "UNCERTAIN": "Incerto"}


def proposal(label: str, value: str | None, evidence: str | None, flagged: bool = False) -> None:
    """One value proposed by the system, read-only, with the passage of the text it comes from."""
    shown = f'<span class="v">{html.escape(value)}</span>' if value else '<span class="v none">non trovato</span>'
    tag = '<span class="tag">da controllare</span>' if flagged else ""
    note = f'<div class="ev-line" title="{html.escape(evidence)}">«{html.escape(evidence)}»</div>' if evidence else ""
    st.markdown(f'<div class="proposal"><span class="k">{html.escape(label)}{tag}</span>{shown}</div>{note}',
                unsafe_allow_html=True)


def sheet(text: str, snippets=()) -> None:
    """The document text as a sheet of paper; the model's evidence is marked (exact matches only)."""
    body = html.escape(text)
    for snippet in sorted({s for s in snippets if s and len(s) >= 4}, key=len, reverse=True):
        escaped = html.escape(snippet)
        body = body.replace(escaped, f"<mark>{escaped}</mark>")
    st.markdown(f'<div class="sheet-wrap"><div class="sheet">{body}</div></div>', unsafe_allow_html=True)
    if snippets:
        st.markdown('<p class="legend"><mark>Evidenza</mark> il testo su cui il modello ha basato i valori proposti.</p>',
                    unsafe_allow_html=True)


def meta(doc) -> None:
    chips = [f'<span class="chip"><b>{html.escape(doc["municipality"])}</b></span>',
             f'<span class="chip">Tipo dichiarato dall\'albo: <b>{html.escape(doc["declared_type"] or "—")}</b></span>',
             f'<span class="chip">Pubblicato: <b>{html.escape(doc["published_at"] or "—")}</b></span>']
    if doc["source_url"]:
        chips.append(f'<span class="chip"><a href="{html.escape(doc["source_url"])}" target="_blank" rel="noopener">Apri sull\'albo</a></span>')
    st.markdown(f'<div class="meta">{"".join(chips)}</div>', unsafe_allow_html=True)
