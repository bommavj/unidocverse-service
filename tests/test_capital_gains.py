"""1099-B ↔ Form 8949 ↔ Schedule D vs the synthetic brokerage file's answer key."""
import json
from pathlib import Path

import fitz
import pytest

from app.services.tax.capital_gains import parse_1099b, parse_8949, parse_schedule_d, reconcile

FIX = Path(__file__).parent / "fixtures" / "cap_gains_demo" / "out"


def _t(name):
    return "\n".join(p.get_text() for p in fitz.open(FIX / name))


@pytest.fixture(scope="module")
def parsed():
    if not (FIX / "expected.json").exists():
        pytest.skip("run tests/fixtures/cap_gains_demo/generate.py first")
    return (parse_1099b(_t("Schwab 1099 Composite 2025.pdf")), parse_8949(_t("Form 8949 2025 Jordan Rivera.pdf")),
            parse_schedule_d(_t("Schedule D 2025 Jordan Rivera.pdf")))


def test_1099b(parsed):
    b = parsed[0]
    assert set(b) == {"A", "B", "D", "E"}
    assert b["A"] == {"proceeds": 52400.0, "basis": 49100.0, "wash": 1200.0, "basis_reported": True}
    assert b["B"]["basis_reported"] is False and b["E"]["proceeds"] == 12000.0
    assert b["D"]["basis"] == 61000.0


def test_8949_and_schedule_d(parsed):
    _, f, d = parsed
    assert f["A"] == {"proceeds": 52400.0, "basis": 49100.0, "adjustment": 0.0, "gain": 3300.0}
    assert f["D"]["basis"] == 63500.0 and "E" not in f
    assert d["8b"]["gain"] == 16750.0 and d["2"]["proceeds"] == 6000.0


def test_findings_match_answer_key(parsed):
    b, f, d = parsed
    r = reconcile([{"filename": "1099b", "data": b}], [{"filename": "8949", "data": f}],
                  [{"filename": "schedD", "data": d}])
    got = {f"{x['box']}|{x['type']}": x["amount"] for x in r["findings"]}
    assert got == json.loads((FIX / "expected.json").read_text())


def test_clean_return_has_no_findings(parsed):
    b, _, _ = parsed
    f = {box: {"proceeds": t["proceeds"], "basis": t["basis"], "adjustment": t["wash"],
               "gain": t["proceeds"] - t["basis"] + t["wash"]} for box, t in b.items()}
    f["B"]["basis"] = 5000.0; f["E"]["basis"] = 9000.0      # taxpayer documented noncovered basis
    r = reconcile([{"filename": "1099b", "data": b}], [{"filename": "8949", "data": f}], [])
    assert r["findings"] == []


def test_basis_understated_is_a_refund():
    b = {"D": {"proceeds": 10000.0, "basis": 7000.0, "wash": 0.0, "basis_reported": True}}
    f = {"D": {"proceeds": 10000.0, "basis": 4000.0, "adjustment": 0.0, "gain": 6000.0}}
    r = reconcile([{"filename": "b", "data": b}], [{"filename": "f", "data": f}], [])
    assert r["findings"][0]["type"] == "Basis lower than the broker reported" and r["findings"][0]["amount"] == 3000.0


_BOX_A = ("[X] (A) Short-term transactions reported on Form(s) 1099-B showing basis was reported to the IRS{sep}"
          "2 Totals. Add the amounts in columns (d), (e), (g), and (h) {nums}\n")
_SUMMARY = "FORM FIELDS (read from the page image; every value checked against the page text):\n"
_ONE = "52,400.00 49,100.00 0.00 3,300.00"
_A = {"proceeds": 52400.0, "basis": 49100.0, "adjustment": 0.0, "gain": 3300.0}


def _page(n, nums, summary=True, body=True):
    return (f"--- Page {n} ---\n" + (_SUMMARY + _BOX_A.format(sep=": ", nums=nums) + "\n" if summary else "")
            + "Form 8949 2025\n" + (_BOX_A.format(sep="\n", nums=nums) if body else ""))


def test_8949_summary_is_not_counted_twice():
    assert parse_8949(_page(1, _ONE)) == {"A": _A}


def test_8949_summary_used_when_the_page_text_lacks_the_box():
    assert parse_8949(_page(1, _ONE, body=False)) == {"A": _A}


def test_8949_separate_pages_still_add_up():
    second = "1,000.00 400.00 0.00 600.00"
    for summary in (True, False):
        got = parse_8949(_page(1, _ONE, summary) + _page(2, second, summary))
        assert got["A"] == {"proceeds": 53400.0, "basis": 49500.0, "adjustment": 0.0, "gain": 3900.0}


def test_1099b_summary_is_not_counted_twice():
    head = "Short-term transactions, basis reported to the IRS (Box A)"
    vals = "Total proceeds $52,400.00\nCost or other basis $49,100.00\nWash sale loss disallowed $1,200.00\n"
    text = "--- Page 1 ---\n" + _SUMMARY + head + "\n" + vals + "\n1099-B 2025\n" + head + "\n" + vals
    assert parse_1099b(text) == {"A": {"proceeds": 52400.0, "basis": 49100.0, "wash": 1200.0, "basis_reported": True}}
