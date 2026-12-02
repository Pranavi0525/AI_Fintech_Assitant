"""
The answering pipeline.

Rules enforced here:
 (a) answer ONLY from retrieved passages; (b) cite as [n] mapped to title, source,
 date and page; (c) refuse with "I could not find this in my knowledge base" when
 retrieval is weak or the topic is a known gap; (d) redirect personalised
 investment/tax/legal advice and stock/fund picks; (e) always append the
 disclaimer; (f) return answer, citations, chunk ids, mode, latency.

Returned dict keys: question, intent, suggested_module, rewritten_query, outcome
(answered | refused_not_found | advice_redirect | small_talk), mode (generated |
retrieval-only | none), answer (with disclaimer), answer_body, citations,
retrieved_chunk_ids, latency_ms, best_dense_score, fallback_reason, disclaimer.
"""
from __future__ import annotations

import re
import time

from . import config
from .index import tokenize
from .intent import classify, is_advice_request
from .llm import LLMUnavailable, get_llm
from .retriever import get_retriever, rewrite_query

NOT_FOUND = config.NOT_FOUND_TEXT

SYSTEM_PROMPT = f"""You answer questions about Indian payments, banking and mutual-fund topics using ONLY the numbered passages provided.
Rules:
1. Use only facts stated in the passages. Do not use outside knowledge. Do not guess.
2. After every sentence that states a fact, add the passage number(s) in square brackets, for example [1] or [2][3].
3. Copy numbers, limits, dates and names exactly as written in the passages. Never calculate new figures.
4. If the passages do not contain the answer, reply with exactly: {NOT_FOUND}
5. Do not give personal investment, tax or legal advice and do not recommend specific stocks or funds.
6. Be concise (at most 150 words). Plain text, no headings."""

ADVICE_TEXT = (
    "I can't give personalised investment, tax or legal advice, and I can't recommend specific stocks or funds. "
    "For a plan that fits your own situation, please speak to a licensed/registered financial adviser (or a qualified "
    "tax or legal professional). You can also explore the Phase 3 investments module of this project (port 8002)."
)
SMALL_TALK_TEXT = ("Hello! I answer questions from the public documents in my knowledge base "
                   "(for example UPI, KYC, unclaimed deposits, pensions and mutual-fund basics). What would you like to know?")


# ------------------------------------------------------------------ helpers
def _snippet(t: str, n: int) -> str:
    t = " ".join(t.split())
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + " [truncated]"


def _best_sentences(text: str, query: str, max_sent: int = 3, max_chars: int = 650) -> str:
    # PDF line wraps are not sentence breaks ("Liquid / Overnight / Money\nMarket Funds: ..."), so join them first
    text = re.sub(r"[ \t]*\n[ \t]*(?!\n)", " ", text)
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n{2,}", text) if len(s.split()) >= 4]
    if not sents:
        return _snippet(text, max_chars)
    q = set(tokenize(query))
    scored = sorted(((len(q & set(tokenize(s))), i) for i, s in enumerate(sents)), key=lambda x: (-x[0], x[1]))[:max_sent]
    return _snippet(" ".join(sents[i] for _, i in sorted(scored, key=lambda x: x[1])), max_chars)


def _citation(n: int, c: dict) -> dict:
    page, pe = c.get("page"), c.get("page_end")
    page_txt = "" if not page else (f"p. {page}" if not pe or pe == page else f"pp. {page}-{pe}")
    date = c.get("doc_date") or "date unknown"
    parts = [c["source"].upper(), date] + ([page_txt] if page_txt else [])
    return {"n": n, "chunk_id": c["chunk_id"], "title": c["title"], "source": c["source"],
            "file_name": c["file_name"], "date": date, "page": page_txt or None, "url": c.get("url"),
            "label": f"[{n}] {c['title']} ({', '.join(parts)})", "snippet": _snippet(c["text"], 240)}


def _coverage(query: str, chunks: list[dict]) -> float:
    q = set(tokenize(query))
    if not q:
        return 0.0
    p: set = set()
    for c in chunks:
        p.update(tokenize(c["text"]))
    return len(q & p) / len(q)


def _gap_check(question: str, chunks: list[dict], hard_only: bool = False) -> str | None:
    if not config.KB_GAP_GATE:
        return None
    ptext = " ".join(c["text"] for c in chunks).lower() if chunks else ""
    for rule in config.KB_GAP_RULES:
        m = re.search(rule["pattern"], question, re.I)
        if not m:
            continue
        if rule["hard"]:
            return rule["name"]
        if hard_only:
            continue
        term = m.group(0).lower().strip()
        if len(term) > 4:
            term = re.sub(r"(es|s)$", "", term)
        if term not in ptext:   # the user's exact term is absent from the retrieved passages
            return rule["name"]
    return None


def _gate(question: str, rq: str, chunks: list[dict], backend: str) -> str | None:
    """Return a refusal reason, or None if the retrieval is good enough to answer from."""
    mn, strong = config.thresholds(backend)
    best = max(c["dense_score"] for c in chunks)
    if best < mn:
        return f"low_retrieval_score ({best:.2f} < {mn})"
    if best < strong and _coverage(rq, chunks) < config.MIN_QUERY_COVERAGE:
        return f"weak_lexical_support (score {best:.2f})"
    gap = _gap_check(question, chunks)
    if gap:
        return f"knowledge_gap: {gap}"
    return None


def _numbers(s: str) -> set[str]:
    nums = {x.replace(",", "").rstrip(".") for x in re.findall(r"\d[\d,]*(?:\.\d+)?", s)}
    return {x for x in nums if len(x) > 1}   # ignore single digits (list numbering)


def _validate(text: str, chunks: list[dict]):
    """Returns (ok, reason, cleaned_text, cited_numbers)."""
    if NOT_FOUND.lower().rstrip(".") in text.lower():
        return False, "model_not_found", None, set()
    n = len(chunks)
    valid = {int(m) for m in re.findall(r"\[(\d{1,2})\]", text) if 1 <= int(m) <= n}
    cleaned = re.sub(r"\[(\d{1,2})\]", lambda m: m.group(0) if 1 <= int(m.group(1)) <= n else "", text).strip()
    if not valid:
        return False, "no_valid_citations", cleaned, set()
    body = re.sub(r"\[\d{1,2}\]", "", cleaned)
    missing = sorted(x for x in _numbers(body) if x not in _numbers(" ".join(c["text"] for c in chunks)))
    if missing:
        return False, f"ungrounded_numbers: {', '.join(missing[:3])}", cleaned, valid
    return True, None, cleaned, valid


def _build_messages(question: str, chunks: list[dict]) -> list[dict]:
    blocks = []
    for i, c in enumerate(chunks, 1):
        page = f", page {c['page']}" if c.get("page") else ""
        blocks.append(f"[{i}] ({c['title']}; {c['source'].upper()}; {c.get('doc_date') or 'date unknown'}{page})\n{c['text'][:1800]}")
    return [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "PASSAGES:\n\n" + "\n\n".join(blocks) + f"\n\nQUESTION: {question}"}]


def _finish(base: dict, outcome: str, body: str, citations: list, chunk_ids: list, mode: str, t0: float, **extra) -> dict:
    base.update(outcome=outcome, mode=mode, answer_body=body, answer=f"{body}\n\n{config.DISCLAIMER}",
                citations=citations, retrieved_chunk_ids=chunk_ids, disclaimer=config.DISCLAIMER,
                latency_ms=round((time.perf_counter() - t0) * 1000, 1))
    base.update(extra)
    return base


def _refusal_body(retriever, ic: dict) -> str:
    body = NOT_FOUND
    if retriever is not None:
        body += " " + retriever.scope_note()
    if ic["intent"] in ("budget_help", "fraud_check") and ic["suggested_module"]:
        body += f" The {ic['suggested_module']} module of this project may help instead."
    elif ic["intent"] == "fraud_check":
        body += " If this is urgent, please contact your bank or the payment app's official support directly."
    return body


# ------------------------------------------------------------------ main entry points
def answer_question(question: str, history: list[dict] | None = None, source: str | None = None,
                    k: int | None = None, retrieval_mode: str = "hybrid", use_llm: bool = True,
                    retriever=None, llm=None) -> dict:
    t0 = time.perf_counter()
    k = k or config.TOP_K
    question = (question or "").strip()
    ic = classify(question)
    base = {"question": question, "intent": ic["intent"], "suggested_module": ic["suggested_module"],
            "rewritten_query": None, "best_dense_score": None, "fallback_reason": None}

    if ic["intent"] == "small_talk":
        return _finish(base, "small_talk", SMALL_TALK_TEXT, [], [], "none", t0)

    retriever = retriever or get_retriever()
    llm_obj = llm if llm is not None else (get_llm() if use_llm else None)

    # (d) personalised advice or stock/fund picks
    adv, kind = is_advice_request(question)
    if adv:
        body, cits, ids = ADVICE_TEXT, [], []
        try:
            chunks = retriever.search(question, k=k, source=source, mode=retrieval_mode)
            if chunks and _gate(question, question, chunks, retriever.backend) is None:
                shown = chunks[:2]
                lines = [f"[{i}] {_best_sentences(c['text'], question)}" for i, c in enumerate(shown, 1)]
                body += "\n\nGeneral information from the knowledge base:\n" + "\n".join(lines)
                cits = [_citation(i, c) for i, c in enumerate(shown, 1)]
                ids = [c["chunk_id"] for c in shown]
        except Exception:
            pass
        return _finish(base, "advice_redirect", body, cits, ids, "retrieval-only" if cits else "none", t0,
                       fallback_reason=f"advice_request:{kind}")

    # (c) known gaps that need no retrieval
    hard = _gap_check(question, [], hard_only=True)
    if hard:
        return _finish(base, "refused_not_found", _refusal_body(retriever, ic), [], [], "none", t0,
                       fallback_reason=f"knowledge_gap: {hard}")

    rq, rw_method = rewrite_query(question, history, llm_obj)
    base["rewritten_query"] = rq if rw_method != "none" else None
    chunks = retriever.search(rq, k=k, source=source, mode=retrieval_mode)
    ids = [c["chunk_id"] for c in chunks]
    if not chunks:
        return _finish(base, "refused_not_found", _refusal_body(retriever, ic), [], [], "none", t0,
                       fallback_reason="no_results")
    base["best_dense_score"] = max(c["dense_score"] for c in chunks)
    reason = _gate(question, rq, chunks, retriever.backend)
    if reason:
        return _finish(base, "refused_not_found", _refusal_body(retriever, ic), [], ids, "none", t0, fallback_reason=reason)

    fallback = "retrieval-only requested" if llm_obj is None else None
    if llm_obj is not None:
        if llm_obj.available:
            try:
                msgs = _build_messages(rq, chunks)
                text = llm_obj.chat(msgs)
                ok, why, cleaned, cited = _validate(text, chunks)
                if why == "no_valid_citations" and cleaned:
                    # small local models often answer correctly but forget the markers: ask once more
                    text = llm_obj.chat(msgs + [
                        {"role": "assistant", "content": text},
                        {"role": "user", "content": "Rewrite that answer. Use only the passages and put the passage number "
                                                    "in square brackets after every sentence, like [1] or [2]. Do not add anything new."}])
                    ok, why, cleaned, cited = _validate(text, chunks)
                if why == "model_not_found":
                    return _finish(base, "refused_not_found", _refusal_body(retriever, ic), [], ids, "generated", t0,
                                   fallback_reason="model_said_not_found")
                if ok:
                    return _finish(base, "answered", cleaned, [_citation(n, chunks[n - 1]) for n in sorted(cited)],
                                   ids, "generated", t0)
                fallback = f"generated answer rejected: {why}"
            except LLMUnavailable as exc:
                fallback = f"llm_unavailable: {exc}"
        else:
            fallback = f"llm_unavailable: {llm_obj.mode_label}"

    # RETRIEVAL-ONLY mode: show the most relevant passages with citations, no generated text
    shown = chunks[:3]
    lines = [f"[{i}] {_best_sentences(c['text'], rq)}" for i, c in enumerate(shown, 1)]
    body = "Retrieval-only mode (no generated text). Most relevant passages from the knowledge base:\n\n" + "\n\n".join(lines)
    return _finish(base, "answered", body, [_citation(i, c) for i, c in enumerate(shown, 1)], ids,
                   "retrieval-only", t0, fallback_reason=fallback)


def answer_llm_only(question: str, llm=None) -> dict | None:
    """Baseline for evaluate.py: the model answers with NO retrieval. None if no model is configured."""
    llm = llm if llm is not None else get_llm()
    if not llm.available:
        return None
    t0 = time.perf_counter()
    try:
        text = llm.chat([
            {"role": "system", "content": "You answer questions about Indian personal finance, payments and banking. Be concise (under 150 words)."},
            {"role": "user", "content": question}])
    except LLMUnavailable:
        return None
    return {"question": question, "answer_body": text, "answer": text, "citations": [], "mode": "llm-only",
            "outcome": "answered", "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}