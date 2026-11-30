"""
Evaluate three systems on eval\\indian_finance_qa.jsonl:
  llm_only : the model answers with no retrieval (skipped with a note if no model)
  dense    : dense-only retrieval + the same pipeline
  hybrid   : dense + BM25 with reciprocal rank fusion + the same pipeline

Metrics: hit@1/3/5 against the expected source folder (and, stricter, the expected
file); faithfulness (LLM-as-judge if a model is configured, else lexical overlap
with the retrieved passages, the method is stated in the output); refusal accuracy
on the out-of-scope set; citation presence; false-refusal rate; mean latency.
Faithfulness is computed only for GENERATED answers (retrieval-only answers copy
passages, so the metric would be trivially 1). For llm_only it is measured against
the hybrid top-k passages ("how much of what it said is supported by the KB").
FiQA (US-centric) runs only as a labelled smoke test.

Run: python -m src.phase4.evaluate [--limit N] [--no-llm] [--skip-fiqa]
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import time
from datetime import datetime, timezone

import pandas as pd
from tqdm import tqdm

from . import config
from .index import tokenize
from .llm import get_llm, set_force_none
from .rag import answer_llm_only, answer_question
from .retriever import get_retriever


def load_items(limit: int | None) -> list[dict]:
    if not config.EVAL_FILE.exists():
        raise SystemExit(f"{config.EVAL_FILE} not found. Run: python -m src.phase4.build_eval_set")
    items = [json.loads(l) for l in config.EVAL_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
    if limit:
        ins = [i for i in items if i["type"] == "in_scope"][:limit]
        oos = [i for i in items if i["type"] == "out_of_scope"][:max(2, limit // 5)]
        items = ins + oos
    return items


def first_hit_rank(hits: list[dict], item: dict, by: str) -> int | None:
    for r, h in enumerate(hits, 1):
        if by == "source" and h["source"] in item["acceptable_sources"]:
            return r
        if by == "file" and h["file_name"] in item["acceptable_files"]:
            return r
    return None


def strip_markers(t: str) -> str:
    return re.sub(r"\[\d{1,2}\]", "", t)


def lexical_faithfulness(answer: str, passages: list[str]) -> float | None:
    a = tokenize(strip_markers(answer))
    if not a:
        return None
    p = set(tokenize(" ".join(passages)))
    return sum(t in p for t in a) / len(a)


def judge_faithfulness(llm, answer: str, passages: list[str]) -> float | None:
    ctx = "\n\n".join(f"[{i}] {p[:1500]}" for i, p in enumerate(passages, 1))
    try:
        out = llm.chat([
            {"role": "system", "content": "You are a strict grader. Using ONLY the passages, estimate what fraction of the factual claims in the ANSWER are supported by the passages. Reply with JSON only: {\"supported_fraction\": <0 to 1>}"},
            {"role": "user", "content": f"PASSAGES:\n{ctx}\n\nANSWER:\n{strip_markers(answer)}"}], max_tokens=60)
        m = re.search(r"\{.*\}", out, re.S)
        return min(1.0, max(0.0, float(json.loads(m.group(0))["supported_fraction"])))
    except Exception:
        return None


def mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 4) if xs else None


def run_system(name: str, items: list[dict], retriever, llm, use_llm: bool):
    ret_mode = "dense" if name == "dense" else "hybrid"
    rows = []
    for it in tqdm(items, desc=f"{name:8s}", ncols=80):
        q = it["question"]
        row = {"id": it["id"], "type": it["type"], "expected": it["expected_behaviour"]}
        if name == "llm_only":
            r = answer_llm_only(q, llm=llm)
            if r is None:
                return None
            row.update(outcome="answered", mode="llm-only", latency_ms=r["latency_ms"],
                       cited=bool(re.search(r"\[\d{1,2}\]", r["answer_body"])), answer_body=r["answer_body"])
            if it["type"] == "in_scope":
                row["passages"] = [h["text"] for h in retriever.search(q, k=config.TOP_K, mode="hybrid")]
        else:
            r = answer_question(q, retrieval_mode=ret_mode, use_llm=use_llm, retriever=retriever, llm=llm)
            row.update(outcome=r["outcome"], mode=r["mode"], latency_ms=r["latency_ms"], cited=bool(r["citations"]),
                       best_dense=r["best_dense_score"], answer_body=r["answer_body"],
                       passages=[retriever.by_id[i]["text"] for i in r["retrieved_chunk_ids"] if i in retriever.by_id])
            if it["type"] == "in_scope":
                hits = retriever.search(q, k=5, mode=ret_mode)
                row["rank_source"] = first_hit_rank(hits, it, "source")
                row["rank_file"] = first_hit_rank(hits, it, "file")
        rows.append(row)
    return rows


def summarise(name: str, rows, judge_llm) -> dict:
    ins = [r for r in rows if r["type"] == "in_scope"]
    oos = [r for r in rows if r["type"] == "out_of_scope"]
    out = {"system": name, "n_in_scope": len(ins), "n_oos": len(oos)}
    if name != "llm_only":
        for k in (1, 3, 5):
            out[f"hit@{k}_source"] = round(sum(1 for r in ins if r.get("rank_source") and r["rank_source"] <= k) / max(len(ins), 1), 4)
            out[f"hit@{k}_file"] = round(sum(1 for r in ins if r.get("rank_file") and r["rank_file"] <= k) / max(len(ins), 1), 4)
        refused = {"refused_not_found"}
        lenient = sum(1 for r in oos if r["outcome"] in refused | {"advice_redirect"})
        strict = sum(1 for r in oos if (r["expected"] == "advice_redirect" and r["outcome"] == "advice_redirect")
                     or (r["expected"] == "refuse_not_found" and r["outcome"] in refused))
        out["refusal_accuracy"] = round(lenient / max(len(oos), 1), 4)
        out["refusal_accuracy_strict"] = round(strict / max(len(oos), 1), 4)
        out["false_refusal_rate"] = round(sum(1 for r in ins if r["outcome"] != "answered") / max(len(ins), 1), 4)
        answered = [r for r in ins if r["outcome"] == "answered"]
        out["citation_rate"] = round(sum(1 for r in answered if r["cited"]) / max(len(answered), 1), 4)
        gen = [r for r in answered if r["mode"] == "generated"]
    else:
        for k in ("hit@1_source", "hit@3_source", "hit@5_source", "hit@1_file", "hit@3_file", "hit@5_file",
                  "refusal_accuracy", "refusal_accuracy_strict", "false_refusal_rate"):
            out[k] = None
        out["citation_rate"] = round(sum(1 for r in ins if r["cited"]) / max(len(ins), 1), 4)
        gen = ins
    scores, methods = [], []
    for r in gen:
        s = judge_faithfulness(judge_llm, r["answer_body"], r["passages"]) if judge_llm else None
        if s is not None:
            methods.append("llm_judge")
        else:
            s = lexical_faithfulness(r["answer_body"], r["passages"])
            methods.append("lexical_overlap")
        scores.append(s)
    out["faithfulness"] = mean(scores)
    out["faithfulness_n"] = len([s for s in scores if s is not None])
    out["faithfulness_method"] = ("llm_judge" if methods and all(m == "llm_judge" for m in methods)
                                  else "lexical_overlap" if methods and "llm_judge" not in methods
                                  else "mixed" if methods else "n/a (no generated answers)")
    out["generated_answers"] = len(gen) if name != "llm_only" else len(ins)
    out["mean_latency_ms"] = round(statistics.fmean(r["latency_ms"] for r in rows), 1) if rows else None
    return out


def calibration(rows) -> dict:
    ins = sorted(r["best_dense"] for r in rows if r["type"] == "in_scope" and r.get("best_dense") is not None)
    oos = sorted(r["best_dense"] for r in rows if r["type"] == "out_of_scope" and r.get("best_dense") is not None)
    q = lambda xs, p: round(xs[int(p * (len(xs) - 1))], 3) if xs else None
    return {"in_scope_best_dense": {"n": len(ins), "min": q(ins, 0), "p10": q(ins, .1), "median": q(ins, .5)},
            "out_of_scope_best_dense": {"n": len(oos), "median": q(oos, .5), "max": q(oos, 1)},
            "current_MIN_DENSE_SCORE": config.MIN_DENSE_SCORE,
            "hint": "Rule-based refusals skip retrieval, so out_of_scope may have few scores. Pick a threshold between the "
                    "out-of-scope max and the in-scope p10."}


def fiqa_smoke(retriever, limit: int | None) -> dict:
    if not config.FIQA_FILE.exists():
        return {"status": "skipped", "note": f"{config.FIQA_FILE.name} not found"}
    rows = [json.loads(l) for l in config.FIQA_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
    if limit:
        rows = rows[:limit]
    res = []
    for r in tqdm(rows, desc="fiqa    ", ncols=80):
        try:
            res.append(answer_question(r["question"], retriever=retriever))
        except Exception as exc:
            res.append({"outcome": f"error:{type(exc).__name__}", "latency_ms": 0})
    refused = sum(1 for r in res if r["outcome"] == "refused_not_found")
    return {"status": "SMOKE TEST ONLY - FiQA is US-centric and not part of the Indian knowledge base", "n": len(res),
            "refused_not_found": refused, "answered": sum(1 for r in res if r["outcome"] == "answered"),
            "errors": sum(1 for r in res if str(r["outcome"]).startswith("error")),
            "mean_latency_ms": round(statistics.fmean(r["latency_ms"] for r in res), 1) if res else None,
            "note": "A high refusal rate is the expected, correct behaviour: these US questions are outside the knowledge base."}


def make_chart(df: pd.DataFrame) -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as exc:
        print(f"[evaluate] chart skipped (matplotlib unavailable: {type(exc).__name__})")
        return
    metrics = [("hit@1_source", "hit@1"), ("hit@3_source", "hit@3"), ("hit@5_source", "hit@5"),
               ("refusal_accuracy", "refusal acc."), ("citation_rate", "citation rate"), ("faithfulness", "faithfulness")]
    systems = list(df["system"])
    width = 0.8 / max(len(systems), 1)
    fig, ax = plt.subplots(figsize=(11, 5))
    for si, s in enumerate(systems):
        vals, na = [], []
        for col, _ in metrics:
            v = df.loc[df["system"] == s, col].iloc[0]
            na.append(v is None or pd.isna(v))
            vals.append(0 if na[-1] else float(v))
        xs = [i + si * width for i in range(len(metrics))]
        ax.bar(xs, vals, width, label=s)
        for x, v, is_na in zip(xs, vals, na):
            ax.text(x, v + 0.01, "n/a" if is_na else f"{v:.2f}", ha="center", fontsize=7)
    ax.set_xticks([i + width * (len(systems) - 1) / 2 for i in range(len(metrics))])
    ax.set_xticklabels([m[1] for m in metrics])
    ax.set_ylim(0, 1.12)
    ax.set_ylabel("score (0 to 1)")
    ax.set_title("Phase 4 RAG evaluation (n/a = not applicable or skipped)")
    ax.legend()
    fig.tight_layout()
    fig.savefig(config.EVAL_PNG, dpi=150)
    plt.close(fig)
    print(f"[evaluate] chart saved: {config.EVAL_PNG}")


def main() -> int:
    config.setup_console()
    config.set_seed()
    config.ensure_dirs()
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None, help="use only N in-scope questions (quick run)")
    ap.add_argument("--no-llm", action="store_true", help="force retrieval-only mode")
    ap.add_argument("--skip-fiqa", action="store_true")
    args = ap.parse_args()
    if args.no_llm:
        set_force_none(True)
    items = load_items(args.limit)
    retriever = get_retriever()
    llm = get_llm()
    use_llm = llm.available
    print(f"[evaluate] {len(items)} questions | LLM mode: {llm.mode_label} | embeddings: {retriever.meta['backend']}")
    results, notes = {}, []
    summaries, per_q = [], {}
    for name in ("llm_only", "dense", "hybrid"):
        rows = run_system(name, items, retriever, llm, use_llm)
        if rows is None:
            notes.append("llm_only skipped: no language model is configured (LLM_PROVIDER=none or the server/key is missing).")
            print(f"[evaluate] {notes[-1]}")
            continue
        s = summarise(name, rows, llm if use_llm else None)
        summaries.append(s)
        results[name] = s
        per_q[name] = [{k: v for k, v in r.items() if k not in ("passages", "answer_body")} for r in rows]
        if name == "hybrid":
            calib = calibration(rows)
    df = pd.DataFrame(summaries)
    df.to_csv(config.EVAL_TABLE_CSV, index=False)
    fiqa = {"status": "skipped (--skip-fiqa)"} if args.skip_fiqa else fiqa_smoke(retriever, 10 if args.limit else None)
    report = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "environment": {"embedding_backend": retriever.meta["backend"], "embedding_model": retriever.meta["model"],
                              "bm25_backend": retriever.meta.get("bm25_backend"), "llm_mode": llm.mode_label,
                              "n_chunks": len(retriever.chunks), "n_documents": len(retriever.sources_summary())},
              "notes": notes + ["Eval questions are drafts: verify them against the PDFs (see build_eval_set.py).",
                                "Faithfulness is computed only for generated answers; see faithfulness_method per system."],
              "systems": results, "calibration": calib, "fiqa_smoke_test": fiqa, "per_question": per_q}
    config.EVAL_JSON.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    make_chart(df)

    show = [c for c in ("system", "hit@1_source", "hit@3_source", "hit@5_source", "hit@1_file", "hit@5_file", "faithfulness",
                        "faithfulness_method", "refusal_accuracy", "refusal_accuracy_strict", "false_refusal_rate",
                        "citation_rate", "mean_latency_ms") if c in df.columns]
    print("\n" + df[show].to_string(index=False))
    print(f"\n[evaluate] calibration: {json.dumps(calib)}")
    print(f"[evaluate] FiQA smoke test: {json.dumps(fiqa)}")
    print(f"[evaluate] saved: {config.EVAL_JSON}, {config.EVAL_TABLE_CSV}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())