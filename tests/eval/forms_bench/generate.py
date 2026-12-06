"""Form-reading benchmark: official IRS fillable PDFs filled with fictional values.

For each form the recipient copy (Copy B, or the employee copy for W-2) is filled, its
truth saved, and three variants written:
  clean  — the filled digital PDF
  scan   — rasterised at 150 dpi, slight skew, grey, noise (an office scanner)
  photo  — perspective, uneven light, JPEG (a phone picture of a printout)

Blank forms come from irs.gov into irs_blank/ (see README). SSA-1099 is not an IRS
fillable form, so it is drawn here. All names, TINs and amounts are fictional.

Run:  venv-arm64/bin/python -I tests/eval/forms_bench/generate.py
"""
import io
import json
import random
import re
from pathlib import Path

import fitz
from PIL import Image, ImageEnhance, ImageFilter

HERE = Path(__file__).parent
BLANK = HERE / "irs_blank"
OUT = HERE / "out"

FORMS = {  # file → (expected doc_type, copy marker)
    "fw2": ("w2", "Copy B"),
    "f1099int": ("form_1099_int", "Copy B"),
    "f1099div": ("form_1099_div", "Copy B"),
    "f1099b": ("form_1099_b", "Copy B"),
    "f1099nec": ("form_1099_nec", "Copy B"),
    "f1099k": ("form_1099_k", "Copy B"),
    "f1099r": ("form_1099_r", "Copy B"),
    "f1099g": ("form_1099_g", "Copy B"),
    "f1099sa": ("form_1099_sa", "Copy B"),
    "f1098": ("form_1098", "Copy B"),
    "f1098t": ("form_1098_t", "Copy B"),
    "f1098e": ("form_1098_e", "Copy B"),
    "f1095a": ("form_1095", "Part I"),
    "f1095c": ("form_1095", "Part I"),
    "f5498sa": ("form_5498_sa", "Copy B"),
    "f1065sk1": ("schedule_k1", "Part I"),
}

# The boxes that matter most on each form are always filled; the rest are sampled
CORE = {"fw2": ["1", "2", "3", "4", "5", "6"], "f1099int": ["1", "4"], "f1099div": ["1a", "1b", "4"],
        "f1099b": ["1d", "1e", "4"], "f1099nec": ["1", "4"], "f1099k": ["1a", "4"], "f1099r": ["1", "2a", "4"],
        "f1099g": ["1", "2", "4"], "f1099sa": ["1"], "f1098": ["1", "2", "10"], "f1098t": ["1", "5"],
        "f1098e": ["1"], "f5498sa": ["2", "5"], "f1065sk1": ["1", "2", "5"]}

# Boxes that hold codes, dates, IDs or text, not money
NOT_MONEY = re.compile(r"code|date|state|no\.|number|account|\btin\b|identification|country|cusip|"
                       r"description|name|address|zip|checked|rtn|year|mcc|months|\bemployee'?s?\b|employer|\bein\b|"
                       r"control|percentage|dist\.|type|checkbox|if checked",
                       re.I)
PAYERS = ["Harbor Credit Union", "Golden State Bank", "Pacific Ridge Brokerage", "Summit Health Plans",
          "Riverbend University", "Northgate Mortgage Co", "Bayline Payments Inc", "Delta Retirement Trust"]
PEOPLE = ["Jordan Rivera", "Priya Shah", "Marcus Lee", "Elena Petrova", "Sam Patel"]


def _titles(page):
    """Printed box titles ("1 Interest income") with their position. A number printed on its
    own line takes the title from the next line (Schedule K-1 layout)."""
    out = []
    for b in page.get_text("dict")["blocks"]:
        lines = [("".join(sp["text"] for sp in l["spans"]).strip(), fitz.Rect(l["bbox"])) for l in b.get("lines", [])]
        for i, (t, r) in enumerate(lines):
            if re.fullmatch(r"\d{1,2}[a-z]?", t) and i + 1 < len(lines):
                t = f"{t} {lines[i + 1][0]}"
            m = re.match(r"^(\d{1,2}[a-z]?)\s+([A-Za-z].{2,})", t)
            if m:
                out.append((m.group(1), t, r))
    return out


def _money_widgets(page):
    """Box number → the input box under its printed title."""
    wid = [w for w in page.widgets() if w.field_type_string == "Text" and w.rect.width > 30]
    found = {}
    for box, title, r in _titles(page):
        if box in found or NOT_MONEY.search(title):
            continue
        near = [w for w in wid if r.x0 - 12 <= w.rect.x0 <= r.x0 + 40 and r.y0 - 2 <= w.rect.y0 <= r.y1 + 34]
        if near:
            found[box] = min(near, key=lambda w: abs(w.rect.y0 - r.y1))
    return found


def _label(words, r):
    near = [w for w in words if r.x0 - 6 <= w[0] <= r.x1 and r.y0 - 22 <= w[3] <= r.y0 + 2]
    near.sort(key=lambda w: (w[1], w[0]))
    return " ".join(w[4] for w in near).replace("$", " ").strip()


def _money(rng):
    return round(rng.choice([rng.uniform(40, 900), rng.uniform(900, 25000), rng.uniform(25000, 160000)]), 2)


def copy_page(doc, marker):
    for page in doc:
        if marker in page.get_text() and any(w.field_type_string == "Text" for w in page.widgets()):
            return page
    raise ValueError(f"no page with {marker!r} and fields")


def fill(stem, doc_type, marker, rng):
    doc = fitz.open(BLANK / f"{stem}.pdf")
    page = copy_page(doc, marker)
    words = page.get_text("words")
    payer, person = rng.choice(PAYERS), rng.choice(PEOPLE)
    truth = {"form": stem, "doc_type": doc_type, "payer": payer, "recipient": person, "boxes": {}}
    money = _money_widgets(page)
    money_ids = {w.xref for w in money.values()}
    for w in page.widgets():
        if w.field_type_string != "Text" or w.xref in money_ids:
            continue
        low = _label(words, w.rect).lower()
        if re.search(r"payer|filer|lender|trustee|employer|partnership|issuer|pse|school", low) and "tin" not in low \
                and "name" in low and w.rect.height > 20:
            w.field_value = f"{payer}\n220 Bay St\nSacramento CA 95814"
        elif re.search(r"recipient|employee|student|borrower|participant|partner|payee", low) and "name" in low:
            w.field_value = person
        else:
            continue
        w.update()
    core = [b for b in CORE.get(stem, []) if b in money]
    rest = [b for b in money if b not in core]
    rng.shuffle(rest)
    money_widgets = [(b, money[b]) for b in (core + rest)[:6]]
    for box, w in money_widgets:
        v = _money(rng)
        w.field_value = f"{v:,.2f}"
        w.update()
        truth["boxes"][box] = v
    out = fitz.open()
    out.insert_pdf(doc, from_page=page.number, to_page=page.number)
    out.bake()  # flatten: the values become page content, like a real issued form
    return out, truth


def ssa_1099(rng):
    person = rng.choice(PEOPLE)
    vals = {"3": round(rng.uniform(14000, 38000), 2), "4": round(rng.uniform(0, 900), 2)}
    vals["5"] = round(vals["3"] - vals["4"], 2)
    vals["6"] = round(rng.uniform(0, 3000), 2)
    doc = fitz.open()
    p = doc.new_page(width=612, height=396)
    p.draw_rect(fitz.Rect(20, 20, 592, 376), width=1)
    p.insert_text((30, 42), "FORM SSA-1099 - SOCIAL SECURITY BENEFIT STATEMENT", fontsize=12, fontname="hebo")
    p.insert_text((30, 58), "2025  PART OF YOUR SOCIAL SECURITY BENEFITS SHOWN IN BOX 5 MAY BE TAXABLE INCOME.", fontsize=7)
    p.insert_text((30, 82), f"Box 1. Name: {person}", fontsize=10)
    p.insert_text((330, 82), "Box 2. Beneficiary's Social Security Number: ***-**-4417", fontsize=9)
    rows = [("3", "Benefits Paid in 2025"), ("4", "Benefits Repaid to SSA in 2025"),
            ("5", "Net Benefits for 2025 (Box 3 minus Box 4)"), ("6", "Voluntary Federal Income Tax Withheld")]
    y = 120
    for box, title in rows:
        p.draw_rect(fitz.Rect(30, y - 14, 582, y + 10), width=0.5)
        p.insert_text((36, y), f"Box {box}. {title}", fontsize=10)
        p.insert_text((470, y), f"${vals[box]:,.2f}", fontsize=11, fontname="cour")
        y += 34
    p.insert_text((30, 360), "DO NOT RETURN THIS FORM TO SSA OR IRS", fontsize=8)
    return doc, {"form": "ssa1099", "doc_type": "form_ssa_1099", "payer": "Social Security Administration",
                 "recipient": person, "boxes": vals}


def _raster(pdf, dpi):
    pix = pdf[0].get_pixmap(dpi=dpi)
    return Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")


def _to_pdf(img, quality):
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    out = fitz.open()
    page = out.new_page(width=img.width * 72 / 150, height=img.height * 72 / 150)
    page.insert_image(page.rect, stream=buf.getvalue())
    return out


def scan(pdf, rng):
    img = _raster(pdf, 150).convert("L")
    img = img.rotate(rng.uniform(-1.6, 1.6), expand=True, fillcolor=255)
    noise = Image.effect_noise(img.size, 18).point(lambda v: 255 if v > 120 else 225)
    img = Image.blend(img, noise.convert("L"), 0.08)
    return _to_pdf(ImageEnhance.Contrast(img).enhance(1.25).convert("RGB"), 70)


def photo(pdf, rng):
    img = _raster(pdf, 150)
    w, h = img.size
    m = 0.05
    quad = [rng.uniform(0, m) * w, rng.uniform(0, m) * h, rng.uniform(0, m) * w, h - rng.uniform(0, m) * h,
            w - rng.uniform(0, m) * w, h - rng.uniform(0, m) * h, w - rng.uniform(0, m) * w, rng.uniform(0, m) * h]
    img = img.transform((w, h), Image.QUAD, quad, Image.BICUBIC, fillcolor=(200, 196, 188))
    shade = Image.linear_gradient("L").resize((w, h)).rotate(rng.choice([0, 90, 180, 270]))
    img = Image.composite(img, ImageEnhance.Brightness(img).enhance(0.72), shade)
    img = img.filter(ImageFilter.GaussianBlur(0.6))
    return _to_pdf(ImageEnhance.Color(img).enhance(0.9), 60)


def main():
    rng = random.Random(2025)
    OUT.mkdir(exist_ok=True)
    cases = []
    jobs = [(s, *FORMS[s]) for s in FORMS]
    for stem, doc_type, marker in jobs + [("ssa1099", "form_ssa_1099", None)]:
        pdf, truth = ssa_1099(rng) if stem == "ssa1099" else fill(stem, doc_type, marker, rng)
        for variant, make in (("clean", lambda p: p), ("scan", lambda p: scan(p, rng)), ("photo", lambda p: photo(p, rng))):
            name = f"{stem}_{variant}.pdf"
            make(pdf).save(OUT / name)
            cases.append({**truth, "file": name, "variant": variant})
        print(f"{stem:10} {doc_type:16} boxes {sorted(truth['boxes'])}")
    (HERE / "truth.json").write_text(json.dumps(cases, indent=1))
    print(len(cases), "files →", OUT)


if __name__ == "__main__":
    main()
