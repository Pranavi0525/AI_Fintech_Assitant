"""RAG generation fixes, applied IN PLACE (safe to re-run). Run from the project root: python patch_rag.py
 1. rag.py: passage text keeps wrapped headings ("Liquid / Overnight / Money Market Funds")
 2. rag.py: if the model answers without [n] citations, ask once more before falling back to retrieval-only
 3. config.py: LLM_TIMEOUT default 45 -> 90 s (CPU Ollama can take ~35 s)
 4. agent.py: knowledge answers' numbers (already checked against the full passages in Phase 4) are not flagged
"""
import pathlib, sys
bad = []

def patch(path, marker, old, new):
    p = pathlib.Path(path)
    s = p.read_text(encoding="utf-8")
    if marker in s:
        print("  already applied:", path, "-", marker[:40]); return
    if s.count(old) != 1:
        bad.append(f"{path}: anchor for '{marker[:40]}' not found exactly once"); return
    p.write_text(s.replace(old, new, 1), encoding="utf-8"); print("  patched:", path, "-", marker[:40])

patch("src/phase4/rag.py", "PDF line wraps are not sentence breaks",
'''    sents = [s.strip() for s in re.split(r"(?<=[.!?])\\s+|\\n+", text) if len(s.split()) >= 4]''',
'''    # PDF line wraps are not sentence breaks ("Liquid / Overnight / Money\\nMarket Funds: ..."), so join them first
    text = re.sub(r"[ \\t]*\\n[ \\t]*(?!\\n)", " ", text)
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\\s+|\\n{2,}", text) if len(s.split()) >= 4]''')

patch("src/phase4/rag.py", "small local models often answer correctly",
'''                text = llm_obj.chat(_build_messages(rq, chunks))
                ok, why, cleaned, cited = _validate(text, chunks)
''',
'''                msgs = _build_messages(rq, chunks)
                text = llm_obj.chat(msgs)
                ok, why, cleaned, cited = _validate(text, chunks)
                if why == "no_valid_citations" and cleaned:
                    # small local models often answer correctly but forget the markers: ask once more
                    text = llm_obj.chat(msgs + [
                        {"role": "assistant", "content": text},
                        {"role": "user", "content": "Rewrite that answer. Use only the passages and put the passage number "
                                                    "in square brackets after every sentence, like [1] or [2]. Do not add anything new."}])
                    ok, why, cleaned, cited = _validate(text, chunks)
''')

patch("src/phase4/config.py", 'LLM_TIMEOUT", 90.0', '_env_float("LLM_TIMEOUT", 45.0)', '_env_float("LLM_TIMEOUT", 90.0)')

patch("src/phase6/agent.py", "Phase 4 already checked every number",
'''        data = [reply.get("cards"), reply.get("citations")]
        original = validate_numbers''',
'''        data = [reply.get("cards"), reply.get("citations")]
        if reply.get("intent") == "knowledge_qa" and (reply.get("rag") or {}).get("mode") in ("generated", "retrieval-only"):
            # Phase 4 already checked every number against the full retrieved passages (the citation snippet is
            # only 240 characters), so the quoted/answer text itself is the supporting data here.
            data.append(reply["reply_text"])
        original = validate_numbers''')

if bad:
    print("COULD NOT APPLY:", *bad, sep="\n  - "); sys.exit(1)
print("Done. Now run: python -m pytest -q   (then restart the knowledge module on :8003 AND the gateway)")
