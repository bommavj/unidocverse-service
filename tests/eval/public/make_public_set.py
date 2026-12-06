#!/usr/bin/env python3
"""
Public retrieval-benchmark set: fully synthetic documents with known label/value facts.

  venv-arm64/bin/python tests/eval/public/make_public_set.py            # writes docs/*.pdf + facts.json
  venv-arm64/bin/python tests/eval/public/make_public_set.py --seed 11  # a different random set

Every name, number and date is generated from a seeded random generator; nothing comes from a
real person or document. A fact is a line that is actually printed on a page (label + value), so
facts.json is correct by construction. Anyone can regenerate the same set and run
run_public_bench.py against their own build.
"""
import argparse
import json
import random
from pathlib import Path

import fitz  # PyMuPDF

HERE = Path(__file__).resolve().parent
DOCS = HERE / "docs"

FIRST = ["Avery", "Jordan", "Riley", "Morgan", "Casey", "Taylor", "Quinn", "Rowan", "Harper", "Emerson",
         "Sasha", "Devon", "Kendall", "Reese", "Parker", "Dakota", "Skyler", "Marlow", "Lennox", "Tatum"]
LAST = ["Alder", "Brook", "Calloway", "Dunmore", "Ellison", "Fairweather", "Garrity", "Hollis", "Ingram",
        "Jessup", "Kessler", "Lockhart", "Mercer", "Norwood", "Oakley", "Pemberton", "Quill", "Rutledge",
        "Sinclair", "Thornton"]
VENDORS = ["Northwind Supply", "Bluepeak Logistics", "Cedar Ridge Print", "Harbor Light Foods", "Summit Tooling",
           "Redwood Office Goods", "Lakeside Hardware", "Pinecrest Cleaning", "Ironbridge Metals", "Maple Court Cafe",
           "Willow Creek Energy", "Silverline Telecom", "Granite State Water", "Orchard Bay Market", "Copperfield Auto"]
ITEMS = ["Printer paper", "Toner cartridge", "Shipping crates", "Safety gloves", "Steel brackets", "Cleaning service",
         "Cloud hosting", "Courier fee", "Packing tape", "Label stock", "Training session", "Battery pack"]


def money(r, lo, hi):
    return f"${r.uniform(lo, hi):,.2f}"


def date(r, year=2026):
    return f"{r.randint(1, 12):02d}/{r.randint(1, 28):02d}/{year}"


def person(r):
    return f"{r.choice(FIRST)} {r.choice(LAST)}"


def ident(r, n=9):
    return "".join(str(r.randint(0, 9)) for _ in range(n))


class Doc:
    """Collects pages of (label, value) lines; writes them as a PDF with a real text layer."""

    def __init__(self, filename, doc_type):
        self.filename, self.doc_type, self.pages = filename, doc_type, [[]]

    def title(self, text):
        self.pages[-1].append(("title", text, None))

    def line(self, label, value):
        self.pages[-1].append(("fact", label, value))

    def text(self, text):
        self.pages[-1].append(("text", text, None))

    def new_page(self):
        self.pages.append([])

    def write(self):
        pdf = fitz.open()
        for items in self.pages:
            page = pdf.new_page(width=612, height=792)
            y = 72
            for kind, a, b in items:
                if kind == "title":
                    page.insert_text((72, y), a, fontsize=16, fontname="hebo")
                    y += 30
                elif kind == "text":
                    page.insert_text((72, y), a, fontsize=10, fontname="helv")
                    y += 18
                else:
                    page.insert_text((72, y), f"{a}", fontsize=10, fontname="helv")
                    page.insert_text((380, y), f"{b}", fontsize=10, fontname="helv")
                    y += 18
        pdf.save(DOCS / self.filename)
        pdf.close()

    def facts(self):
        out = []
        for n, items in enumerate(self.pages, 1):
            for kind, a, b in items:
                if kind == "fact":
                    out.append({"filename": self.filename, "doc_type": self.doc_type, "page": n,
                                "label": a, "value": b, "line": f"{a} {b}"})
        return out


def invoice(r, i):
    d = Doc(f"invoice_{i:02d}.pdf", "invoice")
    v = r.choice(VENDORS)
    d.title(f"Invoice - {v}")
    d.line("Invoice Number", f"INV-{ident(r, 7)}")
    d.line("Invoice Date", date(r))
    d.line("Payment Due Date", date(r))
    d.text(f"Bill to: {person(r)}")
    total = 0.0
    for it in r.sample(ITEMS, 4):
        amt = round(r.uniform(40, 900), 2)
        total += amt
        d.line(f"{it} (qty {r.randint(1, 20)})", f"${amt:,.2f}")
    d.line("Subtotal Amount", f"${total:,.2f}")
    d.line("Sales Tax Amount", f"${total * 0.0825:,.2f}")
    d.line("Total Amount Due", f"${total * 1.0825:,.2f}")
    return d


def pay_stub(r, i):
    d = Doc(f"paystub_{i:02d}.pdf", "payroll")
    d.title("Earnings Statement")
    d.text(f"Employee: {person(r)}")
    d.line("Employee ID", f"EMP{ident(r, 6)}")
    d.line("Pay Period Ending", date(r))
    d.line("Pay Date", date(r))
    gross = r.uniform(2400, 9800)
    d.line("Gross Pay", f"${gross:,.2f}")
    d.line("Federal Income Tax Withheld", f"${gross * 0.14:,.2f}")
    d.line("Social Security Tax", f"${gross * 0.062:,.2f}")
    d.line("Medicare Tax", f"${gross * 0.0145:,.2f}")
    d.line("State Income Tax Withheld", f"${gross * 0.05:,.2f}")
    d.line("Net Pay Amount", f"${gross * 0.72:,.2f}")
    d.line("Year To Date Gross", f"${gross * r.randint(3, 20):,.2f}")
    return d


def w2(r, i):
    d = Doc(f"w2_{i:02d}.pdf", "w2")
    d.title("Form W-2 Wage and Tax Statement 2025")
    d.text(f"Employee: {person(r)}   Employer: {r.choice(VENDORS)}")
    d.line("Employer Identification Number", f"{r.randint(10, 99)}-{ident(r, 7)}")
    w = r.uniform(30000, 190000)
    d.line("Box 1 Wages Tips Other Compensation", f"${w:,.2f}")
    d.line("Box 2 Federal Income Tax Withheld", f"${w * 0.13:,.2f}")
    d.line("Box 3 Social Security Wages", f"${min(w, 168600):,.2f}")
    d.line("Box 4 Social Security Tax Withheld", f"${min(w, 168600) * 0.062:,.2f}")
    d.line("Box 5 Medicare Wages", f"${w:,.2f}")
    d.line("Box 6 Medicare Tax Withheld", f"${w * 0.0145:,.2f}")
    d.line("Box 16 State Wages", f"${w:,.2f}")
    d.line("Box 17 State Income Tax", f"${w * 0.045:,.2f}")
    return d


def bank_statement(r, i):
    d = Doc(f"bankstatement_{i:02d}.pdf", "bank_statement")
    d.title("Checking Account Statement")
    d.text(f"Account holder: {person(r)}")
    d.line("Account Number", f"****{ident(r, 4)}")
    d.line("Statement Period Start", date(r))
    begin = r.uniform(800, 9000)
    d.line("Beginning Balance", f"${begin:,.2f}")
    d.line("Total Deposits", f"${r.uniform(1500, 7000):,.2f}")
    d.line("Total Withdrawals", f"${r.uniform(900, 6000):,.2f}")
    d.line("Ending Balance", f"${begin + r.uniform(-900, 900):,.2f}")
    merchants = r.sample(VENDORS, 12)
    for p, chunk in enumerate((merchants[:6], merchants[6:])):
        d.new_page()
        d.title(f"Transaction detail - page {p + 2}")
        for m in chunk:
            d.line(f"{date(r)} Card purchase {m}", money(r, 8, 640))
    return d


def lease(r, i):
    d = Doc(f"lease_{i:02d}.pdf", "lease")
    d.title("Residential Lease Agreement")
    d.text(f"Landlord: {person(r)}   Tenant: {person(r)}")
    d.line("Lease Start Date", date(r))
    d.line("Lease End Date", date(r, 2027))
    d.line("Monthly Rent Amount", money(r, 900, 4200))
    d.line("Security Deposit Amount", money(r, 900, 4200))
    d.new_page()
    d.title("Lease terms")
    d.line("Late Fee Amount", money(r, 25, 150))
    d.line("Pet Deposit Amount", money(r, 150, 600))
    d.line("Parking Space Number", f"P-{r.randint(1, 240)}")
    d.line("Rent Due Day Of Month", f"{r.randint(1, 5)}")
    return d


def mortgage(r, i):
    d = Doc(f"mortgage_{i:02d}.pdf", "mortgage_statement")
    d.title("Mortgage Statement")
    d.text(f"Borrower: {person(r)}")
    d.line("Loan Number", ident(r, 10))
    d.line("Principal Balance", money(r, 90000, 640000))
    d.line("Interest Rate Percent", f"{r.uniform(2.5, 7.5):.3f}%")
    d.line("Escrow Balance", money(r, 600, 7000))
    d.line("Monthly Payment Amount", money(r, 900, 4800))
    d.line("Next Payment Due Date", date(r))
    return d


MAKERS = [invoice, pay_stub, w2, bank_statement, lease, mortgage]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--per-type", type=int, default=8)
    ap.add_argument("--facts-per-doc", type=int, default=6)
    a = ap.parse_args()
    r = random.Random(a.seed)
    DOCS.mkdir(parents=True, exist_ok=True)
    for old in DOCS.glob("*.pdf"):
        old.unlink()
    facts = []
    for make in MAKERS:
        for i in range(1, a.per_type + 1):
            doc = make(r, i)
            doc.write()
            f = doc.facts()
            facts += r.sample(f, min(a.facts_per_doc, len(f)))
    (HERE / "facts.json").write_text(json.dumps(facts, indent=1))
    print(f"{len(MAKERS) * a.per_type} documents, {len(facts)} facts -> {HERE}")


if __name__ == "__main__":
    main()
