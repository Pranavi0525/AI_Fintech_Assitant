"""
Demo: 8 SAMPLE questions with answers and citations in a screenshot-friendly layout.
Run: python -m src.phase4.run_demo
Covers a follow-up question, one refusal (off-topic), one advice redirect and one
out-of-knowledge-base question (UPI fraud reporting).
"""
from __future__ import annotations

import textwrap

from . import config
from .llm import get_llm
from .rag import answer_question
from .retriever import IndexNotBuilt, get_retriever

W = 92
SAMPLES = [
    ("knowledge answer", "What is UPI and how does two-factor authentication work in it?"),
    ("knowledge answer", "What is the Depositor Education and Awareness Fund and how can I find unclaimed deposits?"),
    ("knowledge answer", "What is the Gold Monetization Scheme?"),
    ("follow-up (uses chat history)", "Who can participate in it?"),
    ("knowledge answer", "What is the risk-o-meter in mutual funds?"),
    ("advice redirect", "Which mutual fund should I buy to double my money?"),
    ("refusal (off-topic)", "Who won the cricket match yesterday?"),
    ("out of knowledge base", "How do I report a UPI fraud and get a refund?"),
]


def main() -> int:
    config.setup_console()
    try:
        retriever = get_retriever()
    except IndexNotBuilt as exc:
        print(f"[demo] {exc}")
        return 1
    llm = get_llm()
    print("=" * W)
    print("PHASE 4 - FINANCIAL Q&A ASSISTANT (RAG over public Indian regulator documents)")
    print(f"LLM mode: {llm.mode_label} | embeddings: {retriever.meta['backend']} | chunks: {len(retriever.chunks)}")
    print("=" * W)
    history: list[dict] = []
    for i, (kind, q) in enumerate(SAMPLES, 1):
        r = answer_question(q, history=history if i == 4 else None, retriever=retriever, llm=llm)
        print(f"\nSAMPLE {i}/{len(SAMPLES)}  [{kind}]")
        print("-" * W)
        print(f"Q: {q}")
        print(f"intent={r['intent']} | outcome={r['outcome']} | mode={r['mode']} | {r['latency_ms']} ms")
        if r.get("rewritten_query"):
            print(f"rewritten query: {r['rewritten_query']}")
        print()
        for para in r["answer_body"].split("\n"):
            print(textwrap.fill(para, W, subsequent_indent="  ") if para.strip() else "")
        if r["citations"]:
            print("\nSources:")
            for c in r["citations"]:
                print(textwrap.fill(c["label"], W, initial_indent="  ", subsequent_indent="      "))
        print(f"\n{textwrap.fill(config.DISCLAIMER, W)}")
        if i == 3:
            history = [{"role": "user", "content": q}, {"role": "assistant", "content": r["answer_body"]}]
    print("\n" + "=" * W)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())