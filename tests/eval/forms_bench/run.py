"""Grade form reading on the benchmark built by generate.py.

Uploads every file in out/ to the running service as the demo user, waits for processing,
then grades (a) the document type and (b) every filled box: the box number must be read
with the exact amount. The uploads are deleted afterwards (--keep to leave them).

Run:  venv-arm64/bin/python -I tests/eval/forms_bench/run.py [--api http://localhost:7979] [--only fw2,f1099int]
"""
import argparse
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

import requests

HERE = Path(__file__).parent
FIXTURE = HERE.parent.parent / "fixtures" / "demo_user.json"


def login(api):
    u = json.loads(FIXTURE.read_text())
    r = requests.post(f"{api}/api/auth/login", json={"username": u["username"], "password": u["password"]}, timeout=30)
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def money(s):
    m = re.search(r"-?\(?\$?\s*([\d,]+\.\d{2})\)?", s or "")
    return round(float(m.group(1).replace(",", "")), 2) if m else None


def read_boxes(raw):
    """Box number → amounts from the FORM FIELDS lines the service stored for each page."""
    boxes = defaultdict(set)
    for block in re.findall(r"FORM FIELDS[^\n]*\n(.*?)(?:\n\n|\Z)", raw or "", re.S):
        for line in block.splitlines():
            label, _, value = line.rpartition(":")
            m = re.match(r"^\s*(?:box\s*)?(\d{1,2}[a-z]?)\b", label.strip(), re.I)
            v = money(value)
            if m and v is not None:
                boxes[m.group(1).lower()].add(v)
    return boxes


def wait(api, h, doc_id, limit=600):
    t0 = time.time()
    while time.time() - t0 < limit:
        d = requests.get(f"{api}/api/documents/{doc_id}", headers=h, timeout=30).json()
        # graded once enrichment has finished: the type and summary are written last
        if d.get("status") in ("completed", "completed_with_errors") and d.get("summary") and \
                (d.get("raw_text") or "").startswith("--- Page"):
            return d, time.time() - t0
        if d.get("status") in ("failed", "error"):
            return d, time.time() - t0
        time.sleep(4)
    return d, time.time() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:7979")
    ap.add_argument("--only", default="")
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    cases = json.loads((HERE / "truth.json").read_text())
    if a.only:
        cases = [c for c in cases if c["form"] in a.only.split(",")]
    h = login(a.api)

    for c in cases:  # queue everything, the service works through it
        with open(HERE / "out" / c["file"], "rb") as fh:
            r = requests.post(f"{a.api}/api/upload", params={"allow_duplicate": "true"}, headers=h,
                              files={"file": (c["file"], fh, "application/pdf")}, timeout=120)
        r.raise_for_status()
        c["doc_id"] = r.json().get("id") or r.json().get("document_id")
        print("queued", c["file"], file=sys.stderr)

    results = []
    for c in cases:
        d, secs = wait(a.api, h, c["doc_id"])
        got = read_boxes(d.get("raw_text"))
        rows = [{"box": b, "want": v, "got": sorted(got.get(b.lower(), [])), "ok": v in got.get(b.lower(), set())}
                for b, v in c["boxes"].items()]
        res = {"file": c["file"], "form": c["form"], "variant": c["variant"], "status": d.get("status"),
               "type_want": c["doc_type"], "type_got": d.get("doc_type"), "type_ok": d.get("doc_type") == c["doc_type"],
               "boxes_ok": sum(r["ok"] for r in rows), "boxes": len(rows), "rows": rows, "seconds": round(secs)}
        results.append(res)
        print(f"{c['file']:22} type {'✓' if res['type_ok'] else '✗ ' + str(res['type_got']):18} "
              f"boxes {res['boxes_ok']}/{res['boxes']}  {res['seconds']}s", file=sys.stderr)

    (HERE / "results.json").write_text(json.dumps(results, indent=1))
    report(results)
    if not a.keep:  # only once enrichment has finished, or it fails writing to a deleted row
        for c in cases:
            t0 = time.time()
            while time.time() - t0 < 600 and not requests.get(f"{a.api}/api/documents/{c['doc_id']}", headers=h,
                                                               timeout=30).json().get("summary"):
                time.sleep(5)
            requests.delete(f"{a.api}/api/documents/{c['doc_id']}", headers=h, timeout=30)


def report(results):
    by = lambda key: defaultdict(lambda: [0, 0, 0, 0])  # noqa: E731
    variant, form = by("v"), by("f")
    for r in results:
        for agg, k in ((variant, r["variant"]), (form, r["form"])):
            agg[k][0] += r["boxes_ok"]; agg[k][1] += r["boxes"]; agg[k][2] += r["type_ok"]; agg[k][3] += 1
    pct = lambda a, b: f"{100 * a / b:.0f}%" if b else "—"  # noqa: E731
    lines = ["# Form-reading benchmark", "", f"{len(results)} documents · official IRS layouts · fictional values", "",
             "| Variant | Boxes read exactly | Type correct |", "|---|---|---|"]
    tb = sum(v[0] for v in variant.values()); tt = sum(v[1] for v in variant.values())
    for k in ("clean", "scan", "photo"):
        v = variant[k]
        lines.append(f"| {k} | {v[0]}/{v[1]} ({pct(v[0], v[1])}) | {v[2]}/{v[3]} |")
    lines += [f"| **all** | **{tb}/{tt} ({pct(tb, tt)})** | {sum(r['type_ok'] for r in results)}/{len(results)} |", "",
              "| Form | Boxes read exactly | Type correct |", "|---|---|---|"]
    for k, v in sorted(form.items()):
        lines.append(f"| {k} | {v[0]}/{v[1]} ({pct(v[0], v[1])}) | {v[2]}/{v[3]} |")
    lines += ["", "## Misses", ""]
    for r in results:
        bad = [f"{x['box']} want {x['want']:,.2f} got {x['got'] or '—'}" for x in r["rows"] if not x["ok"]]
        if bad or not r["type_ok"]:
            t = "" if r["type_ok"] else f" · type {r['type_got']}"
            lines.append(f"- **{r['file']}**{t}: " + "; ".join(bad))
    (HERE / "REPORT.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:16]))


if __name__ == "__main__":
    main()
