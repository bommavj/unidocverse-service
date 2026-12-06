#!/usr/bin/env python3
"""
Run the retrieval benchmark on the public synthetic set (see make_public_set.py).

  venv-arm64/bin/python tests/eval/public/make_public_set.py          # once, or whenever --seed changes
  venv-arm64/bin/python tests/eval/public/run_public_bench.py         # ingest -> search -> report -> clean up
  venv-arm64/bin/python tests/eval/public/run_public_bench.py --keep  # leave the synthetic tenant in the database

The documents are ingested into their own tenant ("Public Eval (synthetic)"), so row-level
security keeps them apart from any real data, and the tenant is removed afterwards unless --keep.
Scoring is identical to tests/eval/retrieval_bench.py: the query is the fact's label plus the
document type; a fact counts as found when search's top 8 passages include the source document
(right document), a passage from it contains the value (exact value found), and that passage's
page number equals the fact's page (right page). No language model is involved.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

TENANT = "00000000-0000-0000-0000-0000000000e1"


def _norm(s: str) -> str:
    return re.sub(r"[\s,$]", "", s or "").lower()


def setup(db, files):
    from sqlalchemy import text
    from app.core.tenant import set_current_tenant_id
    db.execute(text("INSERT INTO tenants (id, name, slug) VALUES (:i, 'Public Eval (synthetic)', 'public-eval') "
                    "ON CONFLICT DO NOTHING"), {"i": TENANT})
    db.commit()
    set_current_tenant_id(TENANT)
    db.execute(text("SELECT set_config('app.current_tenant_id', :t, false)"), {"t": TENANT})
    ids = {}
    for fn, doc_type in files:
        row = db.execute(text("SELECT id FROM documents WHERE tenant_id = :t AND filename = :f"),
                         {"t": TENANT, "f": fn}).fetchone()
        if row:
            ids[fn] = row[0]
            continue
        ids[fn] = db.execute(text("""INSERT INTO documents (filename, file_path, status, doc_type, tenant_id)
            VALUES (:f, :p, 'completed', :d, :t) RETURNING id"""),
                             {"f": fn, "p": str(HERE / "docs" / fn), "d": doc_type, "t": TENANT}).scalar()
    db.commit()
    return ids


def ingest_all(ids, files):
    from app.config.model_factory import EmbeddingModelFactory
    from app.services import page_ingest
    model = EmbeddingModelFactory.get_model()
    t0 = time.time()
    for n, (fn, doc_type) in enumerate(files, 1):
        page_ingest.ingest(ids[fn], str(HERE / "docs" / fn), fn,
                           embed=lambda xs, batch_size=32: model.encode(xs, batch_size=batch_size), doc_type=doc_type)
        if n % 12 == 0:
            print(f"  ingested {n}/{len(files)}  {time.time() - t0:.0f}s", flush=True)


def score(db, facts, ids):
    from sqlalchemy import text
    from app.core.tenant import set_current_tenant_id
    from app.services.hybrid_search import hybrid_search
    set_current_tenant_id(TENANT)
    res, t0 = [], time.time()
    for i, f in enumerate(facts, 1):
        q = f"{f['label']} {f['doc_type'].replace('_', ' ')}".strip()
        t1 = time.time()
        hits = hybrid_search(q, top_n=8)
        ms = (time.time() - t1) * 1000
        did = ids[f["filename"]]
        doc_hit = any(h.get("doc_id") == did for h in hits)
        val_hit = page_hit = False
        for h in hits:
            if h.get("doc_id") != did:
                continue
            row = db.execute(text("SELECT chunk_text, page_number FROM document_chunks WHERE document_id = :d "
                                  "AND chunk_index = :i"), {"d": did, "i": h.get("chunk_index")}).fetchone()
            body = row.chunk_text if row else h.get("text", "")
            if _norm(f["value"]) in _norm(body):
                val_hit = True
                page_hit = page_hit or (row is not None and row.page_number == f["page"])
        db.rollback()
        res.append({**f, "query": q, "doc_hit": doc_hit, "value_hit": val_hit, "page_hit": page_hit, "ms": round(ms)})
        if i % 50 == 0:
            print(f"  searched {i}/{len(facts)}  {time.time() - t0:.0f}s", flush=True)
    return res


def cleanup(db):
    from sqlalchemy import text
    for t in ("document_chunks", "document_pages"):
        db.execute(text(f"DELETE FROM {t} WHERE tenant_id = :t"), {"t": TENANT})
    db.execute(text("DELETE FROM documents WHERE tenant_id = :t"), {"t": TENANT})
    db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": TENANT})
    db.commit()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="leave the synthetic tenant in the database")
    ap.add_argument("--name", default="public")
    a = ap.parse_args()
    import logging
    logging.disable(logging.WARNING)
    from app.core.database import SessionLocal

    facts = json.loads((HERE / "facts.json").read_text())
    files = sorted({(f["filename"], f["doc_type"]) for f in facts})
    db = SessionLocal()
    try:
        ids = setup(db, files)
        print(f"ingesting {len(files)} synthetic documents into tenant {TENANT}")
        ingest_all(ids, files)
        res = score(db, facts, ids)
    finally:
        if not a.keep:
            cleanup(db)
        db.close()
    n = len(res)
    s = {k: sum(r[k] for r in res) for k in ("doc_hit", "value_hit", "page_hit")}
    lat = sorted(r["ms"] for r in res)
    print(f"\n{a.name}: {n} facts from {len(files)} documents · right document {s['doc_hit']}/{n} ({s['doc_hit']/n:.0%}) · "
          f"exact value found {s['value_hit']}/{n} ({s['value_hit']/n:.0%}) · right page {s['page_hit']}/{n} ({s['page_hit']/n:.0%})")
    print(f"search latency (single process, includes embedding): median {lat[n // 2]} ms · p95 {lat[int(n * .95)]} ms")
    by = {}
    for r in res:
        b = by.setdefault(r["doc_type"], [0, 0, 0])
        b[0] += r["value_hit"]; b[1] += r["page_hit"]; b[2] += 1
    for t, (v, p, tot) in sorted(by.items()):
        print(f"  {t:<20} value {v}/{tot}  page {p}/{tot}")
    out = ROOT / "logs" / "eval" / f"retrieval_{a.name}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1))
    print(f"-> {out}")


if __name__ == "__main__":
    main()
