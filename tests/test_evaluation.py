"""Evaluation command: ground truth, file matching, metrics and a full run with a fake LLM."""
import csv
import json
import sqlite3

import pytest

from albo.core.db import Database
from albo.evaluation.ground_truth import GroundTruthError, index_files, read_ground_truth
from albo.evaluation.metrics import classification_metrics
from albo.evaluation.runner import run_evaluation

from conftest import FakeClient, make_pdf
from test_p7m import wrap

HEADER = ("file_code;source_municipality;doc_type;doc_subtype;act_number;act_year;adoption_date;subject;"
          "source_format;notes")


def write_gold(path, text, encoding="utf-8-sig"):
    path.write_text(text, encoding=encoding)
    return path


def test_ground_truth_semicolon_bom_blank_rows_and_italian_labels(tmp_path):
    gold = write_gold(tmp_path / "gt.csv", "\n".join([
        HEADER,
        "PES-2026-001;Pesaro;Delibera;Giunta;80;2026;24/11/2026;Oggetto;pdf;",
        ";;;;;;;;;",
        "",
        " PES-2026-002 ; ; determina ;;;;;;; nota libera ",
        "PES-2026-003;Pesaro;ORDINANZA;;;;;;;",
        "PES-2026-004;;altro;;;;;;;",
        "PES-2026-005;;DETERMINATION;;;;;;;",
    ]))
    rows = read_ground_truth(gold)
    assert [(r.file_code, r.doc_type) for r in rows] == [
        ("PES-2026-001", "DELIBERATION"), ("PES-2026-002", "DETERMINATION"), ("PES-2026-003", "ORDINANCE"),
        ("PES-2026-004", "OTHER"), ("PES-2026-005", "DETERMINATION")]
    assert rows[0].source_municipality == "Pesaro" and rows[1].source_municipality is None
    assert rows[1].notes == "nota libera" and rows[0].notes is None
    assert rows[1].line == 5


def test_ground_truth_comma_and_split(tmp_path):
    gold = write_gold(tmp_path / "gt.csv", "file_code,doc_type,split,extra\nA,deliberazione,dev,x\nB,Altro,TEST,\n",
                      encoding="utf-8")
    rows = read_ground_truth(gold)
    assert [(r.file_code, r.doc_type, r.split) for r in rows] == [("A", "DELIBERATION", "dev"), ("B", "OTHER", "test")]


def test_ground_truth_current_spreadsheet_columns(tmp_path):
    gold = write_gold(tmp_path / "gt.csv", "\n".join([
        "id,comune,file,file_originale,document_type,etichetta_originale,issuing_authority,act_number",
        "CM_0001,Camerino,CM_0001.pdf,camerino\\delibere\\x.pdf,delibera,Delibera,Giunta,93",
        "PS_0002,Pesaro,PS_0002.pdf,allegati\\det.pdf,determinazione,Determina,,",
        "PS_0003,Pesaro,PS_0003.pdf,,altro,,,",
    ]))
    rows = read_ground_truth(gold)
    assert [(r.file_code, r.doc_type, r.source_municipality) for r in rows] == [
        ("CM_0001", "DELIBERATION", "Camerino"), ("PS_0002", "DETERMINATION", "Pesaro"), ("PS_0003", "OTHER", "Pesaro")]


@pytest.mark.parametrize("label, message", [
    ("circolare", "Riga 3: categoria sconosciuta 'circolare'"),
])
def test_ground_truth_rejects_unknown_labels(tmp_path, label, message):
    gold = write_gold(tmp_path / "gt.csv", f"file_code;doc_type\nA;delibera\nB;{label}\n")
    with pytest.raises(GroundTruthError, match=message):
        read_ground_truth(gold)


def test_ground_truth_requires_columns(tmp_path):
    with pytest.raises(GroundTruthError, match="doc_type"):
        read_ground_truth(write_gold(tmp_path / "gt.csv", "file_code;tipo\nA;delibera\n"))
    with pytest.raises(GroundTruthError, match=r"Riga 2: categoria \(document_type\) mancante"):
        read_ground_truth(write_gold(tmp_path / "gt.csv", "file_code;doc_type\nA;\n"))


def test_file_code_matches_name_without_extension(tmp_path):
    for name in ("PES-2026-001.pdf", "pes-2026-002.P7M", "PES-2026-003.pdf.p7m", "PES-2026-004.pdf",
                 "PES-2026-004.p7m", "PES-2026-005.txt"):
        (tmp_path / name).write_bytes(b"x")
    index = index_files(tmp_path)
    assert [p.name for p in index["pes-2026-001"]] == ["PES-2026-001.pdf"]
    assert [p.name for p in index["pes-2026-002"]] == ["pes-2026-002.P7M"]
    assert [p.name for p in index["pes-2026-003"]] == ["PES-2026-003.pdf.p7m"]
    assert len(index["pes-2026-004"]) == 2
    assert "pes-2026-005" not in index


def test_metrics_on_handmade_matrix():
    gold = ["DELIBERATION"] * 3 + ["DETERMINATION"] * 2 + ["ORDINANCE", "OTHER"]
    predicted = ["DELIBERATION", "DELIBERATION", "DETERMINATION", "DETERMINATION", "OTHER",
                 "DETERMINATION", "OTHER"]
    m = classification_metrics(gold, predicted)
    assert (m["n"], m["correct"]) == (7, 4)
    assert m["accuracy"] == pytest.approx(4 / 7)
    deliberation = m["per_class"]["DELIBERATION"]
    assert (deliberation["precision"], deliberation["recall"], deliberation["f1"]) == pytest.approx((1, 2 / 3, 0.8))
    assert m["per_class"]["DETERMINATION"]["f1"] == pytest.approx(0.4)
    assert m["per_class"]["ORDINANCE"]["f1"] == 0
    assert m["per_class"]["OTHER"]["f1"] == pytest.approx(2 / 3)
    assert m["macro_f1"] == pytest.approx((0.8 + 0.4 + 0 + 2 / 3) / 4)
    assert m["confusion"]["DELIBERATION"] == {"DELIBERATION": 2, "DETERMINATION": 1, "ORDINANCE": 0, "OTHER": 0}
    assert m["confusion"]["DETERMINATION"]["OTHER"] == 1
    assert m["confusion"]["ORDINANCE"]["DETERMINATION"] == 1


def test_new_database_has_evaluation_tables(tmp_path):
    db = Database(tmp_path / "nuovo.db")
    tables = {row[0] for row in db.q("SELECT name FROM sqlite_schema WHERE type='table'")}
    assert {"ground_truth", "eval_results", "extractions", "documents"} <= tables
    assert "predictions" not in tables
    with pytest.raises(sqlite3.IntegrityError):
        db.run("INSERT INTO ground_truth (doc_id, file_code, filename, doc_type, labelled_at)"
               " VALUES ('x', 'A', 'a.pdf', 'CIRCOLARE', 'now')")
    Database(tmp_path / "nuovo.db")  # opening again keeps working


DOCUMENTS = {
    "PES-2026-001": "COMUNE DI PESARO\nDELIBERAZIONE DELLA GIUNTA COMUNALE N. 80\nLA GIUNTA DELIBERA",
    "PES-2026-002": "COMUNE DI PESARO\nDETERMINAZIONE DIRIGENZIALE N. 3383\nIL DIRIGENTE DETERMINA",
    "PES-2026-003": "COMUNE DI PESARO\nTESTO ILLEGGIBILE ordinanza",
    "PES-2026-004": "COMUNE DI PESARO\nAVVISO PUBBLICO di chiusura degli uffici",
}


def model(user):
    if "DELIBERAZIONE" in user:
        return {"doc_type": "DELIBERATION", "type_evidence": "DELIBERAZIONE DELLA GIUNTA COMUNALE",
                "type_confidence": 0.9}
    if "DETERMINAZIONE" in user:
        return {"doc_type": "DETERMINATION", "type_evidence": "DETERMINA DIRIGENZIALE", "type_confidence": 0.8}
    if "ILLEGGIBILE" in user:
        return {"doc_type": "OTHER", "type_evidence": None, "type_confidence": 0.2}
    return {"doc_type": "ALTRO"}  # malformed


def test_run_evaluation_end_to_end(env, tmp_path, monkeypatch):
    from albo.cli import main

    settings, db = env
    folder = tmp_path / "eval_pdf"
    folder.mkdir()
    for code, text in DOCUMENTS.items():
        make_pdf(folder / f"{code}.pdf", text)
    # A signed copy is read through the P7M envelope.
    (folder / "PES-2026-001.pdf").replace(tmp_path / "plain.pdf")
    (folder / "pes-2026-001.pdf.p7m").write_bytes(wrap((tmp_path / "plain.pdf").read_bytes()))
    make_pdf(folder / "PES-2026-009.pdf", "x")
    make_pdf(folder / "PES-2026-009.p7m", "x")
    gold = write_gold(tmp_path / "gt.csv", "\n".join([
        HEADER,
        "PES-2026-001;Pesaro;delibera;;;;;;;",
        "PES-2026-002;;determinazione;;;;;;;",
        "PES-2026-003;;ordinanza;;;;;;;",
        "PES-2026-004;;altro;;;;;;;",
        "PES-2026-008;;altro;;;;;;;",
        "PES-2026-009;;altro;;;;;;;",
    ]))
    calls = []

    def respond(user):
        calls.append(user)
        return model(user)

    out = tmp_path / "out"
    summary = run_evaluation(db, settings, folder, gold, out=out, client=FakeClient(respond))
    assert len(calls) == 4
    pipeline = summary["pipeline"]
    assert (pipeline["n"], pipeline["correct"]) == (3, 2)
    assert "baseline" not in summary
    assert len(summary["problems"]) == 3
    assert any("PES-2026-004.pdf: nessuna categoria valida" in p for p in summary["problems"])
    assert any("PES-2026-008: nessun file" in p for p in summary["problems"])
    assert any("PES-2026-009: più file" in p for p in summary["problems"])

    results = {row["predicted"]: row for row in db.q("SELECT * FROM eval_results")}
    assert set(results) == {"DELIBERATION", "DETERMINATION", "OTHER"}
    assert results["OTHER"]["extraction_id"] is not None
    assert {row["file_code"]: row["source_municipality"] for row in db.q("SELECT * FROM ground_truth")}[
        "PES-2026-001"] == "Pesaro"

    with (out / "predictions.csv").open(encoding="utf-8-sig", newline="") as fh:
        rows = {row["file_code"]: row for row in csv.DictReader(fh, delimiter=";")}
    assert rows["PES-2026-001"]["filename"] == "pes-2026-001.pdf.p7m"
    assert rows["PES-2026-001"]["citazione_trovata"] == "trovata"
    assert rows["PES-2026-002"]["citazione_trovata"] == "non trovata"
    assert rows["PES-2026-001"]["correct"] == "sì" and rows["PES-2026-003"]["correct"] == "no"
    assert "PES-2026-004" not in rows and "baseline" not in rows["PES-2026-001"]
    assert rows["PES-2026-001"]["pagine_lette"] == "tutte (1)" and rows["PES-2026-001"]["tentativi"] == "1"
    assert rows["PES-2026-001"]["latency_ms"] == "3"
    metrics = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["runtime"]["input_tokens"] == 30 and metrics["runtime"]["latency_ms_median"] == 3
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "aseline" not in report and "| ORDINANCE | 0 | 0 | 0 | 1 |" in report

    # Second run: saved predictions are reused, the document without one is asked again.
    calls.clear()
    second = run_evaluation(db, settings, folder, gold, out=tmp_path / "out2", client=FakeClient(respond))
    assert len(calls) == 1 and second["runtime"]["reused_predictions"] == 3
    assert second["pipeline"]["correct"] == 2

    # The command line, with --force, asks the model again for every document.
    calls.clear()
    monkeypatch.setattr("albo.llm.client.create_client", lambda settings: FakeClient(respond))
    main(["evaluate", "--dir", str(folder), "--gold", str(gold), "--out", str(tmp_path / "out3"), "--force"])
    assert len(calls) == 4
    assert len({row["run_id"] for row in db.q("SELECT run_id FROM eval_results")}) == 3


def test_run_evaluation_split(env, tmp_path):
    settings, db = env
    folder = tmp_path / "eval_pdf"
    folder.mkdir()
    make_pdf(folder / "A.pdf", DOCUMENTS["PES-2026-001"])
    make_pdf(folder / "B.pdf", DOCUMENTS["PES-2026-002"])
    gold = write_gold(tmp_path / "gt.csv", "file_code;doc_type;split\nA;delibera;dev\nB;determina;test\n")
    summary = run_evaluation(db, settings, folder, gold, split="test", out=tmp_path / "out",
                             client=FakeClient(model))
    assert summary["pipeline"]["n"] == 1
    assert db.one("SELECT file_code FROM ground_truth")[0] == "B"


def test_evaluate_reads_the_eval_folder_by_default(env, tmp_path, monkeypatch):
    from albo.cli import main

    settings, db = env
    folder = settings.eval_dir / "eval_pdf"
    folder.mkdir(parents=True)
    make_pdf(folder / "CM_0001.pdf", DOCUMENTS["PES-2026-001"])
    write_gold(settings.eval_dir / "ground_truth.csv", "id,comune,file,document_type\nCM_0001,Camerino,CM_0001.pdf,delibera\n")
    monkeypatch.setattr("albo.llm.client.create_client", lambda settings: FakeClient(model))
    main(["evaluate", "--out", str(tmp_path / "out")])
    assert [row["predicted"] for row in db.q("SELECT predicted FROM eval_results")] == ["DELIBERATION"]
