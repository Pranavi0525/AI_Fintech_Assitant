"""
Evaluate the LangChain + Chroma systems against the saved Phase 4 baseline.

  lc_dense   : Chroma cosine search only
  lc_hybrid  : Chroma dense + BM25, RRF fusion
  lc_rerank  : lc_hybrid top-15 re-ranked by a cross-encoder (ms-marco MiniLM, ONNX via fastembed)

Same questions, same refusal gate, same validators as src.phase4.evaluate. Metrics: hit@1/3/5 (source and file),
MRR (file), refusal accuracy, false-refusal rate, citation rate, latency. Retrieval metrics need NO language model.
Add --with-llm to also generate answers and judge faithfulness (needs Ollama; slow on CPU).

Baseline = reports/rag_eval.json (written by `python -m src.phase4.evaluate`). The comparison table and a
per-question list of rank changes are written to reports/rag_eval_lc.json / .csv.

Run:  python -m src.phase4.evaluate_lc            (retrieval + refusal only, a few minutes at most)
      python -m src.phase4.evaluate_lc --with-llm
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone

import pandas as pd
from tqdm import tqdm

from . import config
from .evaluate import first_hit_rank, load_items, summarise
from .llm import get_llm, set_force_none
from .rag import answer_question

SYSTEMS = ("lc_dense", "lc_hybrid", "lc_rerank")
BASELINE_COLS = ["hit@1_source", "hit@3_source", "hit@5_source", "hit@1_file", "hit@5_file", "mrr_file",
                 "refusal_accuracy", "false_refusal_rate", "citation_rate", "faithfulness", "mean_latency_ms"]


def run(name: str, items: list[dict], retriever, llm, use_llm: bool) -> list[dict]:
    rows = []
    for it in tqdm(items, desc=f"{name:10s}", ncols=80):
        q = it["question"]
        r = answer_question(q, retrieval_mode=name, use_llm=use_llm, retriever=retriever, llm=llm)
        row = {"id": it["id"], "type": it["type"], "expected": it["expected_behaviour"], "outcome": r["outcome"],
               "mode": r["mode"], "latency_ms": r["latency_ms"], "cited": bool(r["citations"]),
               "best_dense": r["best_dense_score"], "answer_body": r["answer_body"],
               "passages": [retriever.by_id[i]["text"] for i in r["retrieved_chunk_ids"] if i in retriever.by_id]}
        if it["type"] == "in_scope":
            t0 = time.perf_counter()
            hits = retriever.search(q, k=5, mode=name)
            row["retrieval_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            row["rank_source"] = first_hit_rank(hits, it, "source")
            row["rank_file"] = first_hit_rank(hits, it, "file")
        rows.append(row)
    return rows


def mrr(rows) -> float:
    ins = [r for r in rows if r["type"] == "in_scope"]
    return round(sum(1 / r["rank_file"] for r in ins if r.get("rank_file")) / max(len(ins), 1), 4)


def baseline_from_json(path) -> tuple[dict, dict]:
    if not path.exists():
        return {}, {}
    rep = json.loads(path.read_text(encoding="utf-8"))
    return rep.get("systems", {}), rep.get("per_question", {})


def baseline_mrr(per_q: dict, name: str):
    rows = [r for r in per_q.get(name, []) if r["type"] == "in_scope"]
    if not rows:
        return None
    return round(sum(1 / r["rank_file"] for r in rows if r.get("rank_file")) / len(rows), 4)


def main() -> int:
    config.setup_console()
    config.set_seed()
    config.ensure_dirs()
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--with-llm", action="store_true", help="generate answers + judge faithfulness (Ollama)")
    ap.add_argument("--rebuild", action="store_true", help="force a fresh Chroma index")
    ap.add_argument("--no-rerank", action="store_true")
    args = ap.parse_args()
    if not args.with_llm:
        set_force_none(True)

    from .lc_rag import CrossEncoderReranker, FastEmbedLC, LCRetriever
    t0 = time.perf_counter()
    reranker = None if args.no_rerank else CrossEncoderReranker()
    retriever = LCRetriever(embeddings=FastEmbedLC(), reranker=reranker, rebuild=args.rebuild)
    print(f"[evaluate_lc] Chroma index ready in {time.perf_counter() - t0:.1f}s ({len(retriever.chunks)} chunks)")
    llm = get_llm()
    use_llm = bool(args.with_llm and llm.available)
    items = load_items(args.limit)
    base_sys, base_pq = baseline_from_json(config.EVAL_JSON)

    summaries, per_q = [], {}
    for name in SYSTEMS:
        if name == "lc_rerank" and reranker is None:
            continue
        rows = run(name, items, retriever, llm, use_llm)
        s = summarise(name, rows, llm if use_llm else None)
        s["mrr_file"] = mrr(rows)
        s["mean_retrieval_ms"] = round(sum(r["retrieval_ms"] for r in rows if "retrieval_ms" in r) /
                                       max(1, sum(1 for r in rows if "retrieval_ms" in r)), 1)
        summaries.append(s)
        per_q[name] = [{k: v for k, v in r.items() if k not in ("passages", "answer_body")} for r in rows]

    table = []
    for bn in ("dense", "hybrid"):
        if bn in base_sys:
            b = dict(base_sys[bn])
            b["system"] = f"baseline_{bn}"
            b["mrr_file"] = baseline_mrr(base_pq, bn)
            table.append(b)
    table += summaries
    df = pd.DataFrame(table)
    cols = ["system"] + [c for c in BASELINE_COLS if c in df.columns]
    df.to_csv(config.REPORTS_DIR / "rag_eval_lc.csv", index=False)

    changes = []                                    # where the LC systems differ from the baseline hybrid
    bq = {r["id"]: r for r in base_pq.get("hybrid", [])}
    for name, rows in per_q.items():
        for r in rows:
            b = bq.get(r["id"])
            if r["type"] == "in_scope" and b and (r.get("rank_file") != b.get("rank_file") or r["outcome"] != b["outcome"]):
                changes.append({"system": name, "id": r["id"], "baseline_rank_file": b.get("rank_file"),
                                "rank_file": r.get("rank_file"), "baseline_outcome": b["outcome"], "outcome": r["outcome"]})
    rep = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "environment": {"store": "chroma", "embedding_model": config.EMBED_MODEL,
                           "reranker": getattr(reranker, "name", None), "llm_used": use_llm,
                           "n_chunks": len(retriever.chunks)},
           "notes": ["Eval questions are drafts (unverified). hit@k is judged by expected source folder / file, which is lenient: "
                     "a hit means the right DOCUMENT, not the right passage.",
                     "The baseline comes from reports/rag_eval.json; embeddings are the same model, so dense numbers should match."],
           "table": table, "rank_changes_vs_baseline_hybrid": changes, "per_question": per_q}
    (config.REPORTS_DIR / "rag_eval_lc.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n" + df[cols].to_string(index=False))
    print(f"\n[evaluate_lc] questions whose file rank or outcome differs from baseline hybrid: {len(changes)}")
    for c in changes:
        print("   ", c)
    print(f"[evaluate_lc] saved: reports\\rag_eval_lc.csv, reports\\rag_eval_lc.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
