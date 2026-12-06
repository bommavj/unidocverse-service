# Public retrieval benchmark (synthetic)

A reproducible version of the retrieval benchmark in `tests/eval/retrieval_bench.py`. The paper's
own benchmark uses private documents that cannot be released; this set is generated from a seed and
contains no real person, employer, account or document.

## What it measures

Each fact is a label and value printed on a known page of a known PDF (for example
`Gross Pay  $4,812.30` on page 1 of `paystub_03.pdf`). The query is the label plus the document type.
No language model is involved. A fact counts as:

- **right document**: the source PDF is among the top 8 passages returned by `hybrid_search`;
- **exact value found**: a passage from that PDF contains the value;
- **right page**: that passage's page number equals the fact's page.

Set: 48 PDFs (8 each of invoice, payroll, W-2, bank statement, lease, mortgage statement), 288 facts.
Bank statements have 3 pages and leases 2, so page accuracy is tested as well as value accuracy.

## Run

From `unidocverse-service/`, with the database and the local embedding model available:

```bash
venv-arm64/bin/python tests/eval/public/make_public_set.py        # regenerate docs/ and facts.json (seed 2026)
venv-arm64/bin/python tests/eval/public/run_public_bench.py       # ingest, search, report, clean up
```

Options: `--seed N`, `--per-type N`, `--facts-per-doc N` (generator); `--keep`, `--name X` (runner).
The runner ingests into its own tenant (`...00e1`, "Public Eval (synthetic)"), relying on row-level
security for isolation, and deletes it afterwards unless `--keep`. Results go to
`logs/eval/retrieval_<name>.json`. Ingestion of 48 PDFs took about 22 minutes on the author's laptop,
mostly in the ingest step, and searching 288 queries about 15 minutes.

## Result on the default seed (2026), 31 Oct 2026

| | found | share |
|---|---|---|
| Right document | 242 / 288 | 84% |
| Exact value | 242 / 288 | 84% |
| Right page | 219 / 288 | 76% |

By type (exact value / right page, out of 48): invoice 48/48, mortgage 48/48, W-2 41/41,
bank statement 37/30, lease 36/20, payroll 32/32. Latency figures from this run are not
meaningful: the machine was loaded and each query includes embedding.

The synthetic layout is simple (one label and value per line, text layer present), so these numbers
are not comparable to the private-corpus numbers in the paper and say nothing about scanned
documents.
