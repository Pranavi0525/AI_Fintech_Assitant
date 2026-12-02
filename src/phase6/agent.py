"""LangGraph agent for the chat (SIMULATED money, educational answers).

The agent does NOT replace the existing orchestrator: its tool node calls the very same handlers
(`orchestrator.run_intent`), so every module rule, disclaimer and "chat never moves money" guarantee still applies.
What LangGraph adds is an explicit, inspectable workflow with per-user memory:

    guard -> classify -> tools -> explain -> validate -> confirm -> finalize

* guard     : rejects obvious prompt-injection phrases before any tool runs.
* classify  : the explainable rule router first; short follow-ups ("what about 10 years?") reuse the previous
              loan question from memory. (Phase 4's /ask intent stays the second opinion for unclear text.)
* tools     : the existing module handlers (fraud, budget, investments, RAG, payments set-up, loans, reminders).
* explain   : OPTIONAL hook for an LLM explainer (e.g. FinanceParam later). Off by default (template text).
* validate  : every number in the reply must appear in the structured data it came from. An LLM text that fails
              is replaced by the verified template text.
* confirm   : documents the human-in-the-loop rule: a payment only ever becomes a confirm card; money moves
              only when the user presses Confirm in the UI.
* finalize  : saves the turn to SQLite memory (keyed by the verified user id; the token is never stored).

Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system.
"""
from __future__ import annotations

import asyncio
import contextvars
import re
from pathlib import Path
from typing import Annotated, Awaitable, Callable, TypedDict

import aiosqlite
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph

from . import config, orchestrator
from .clients import ModuleOffline, Registry
from .intent import IntentResult, route
from .orchestrator import identify, respond
from .store import Store

Explainer = Callable[[dict], Awaitable["str | None"]]

BLOCKED_REPLY = ("I can only help with this app's finance topics (budget, payments safety, investments, loans, "
                 "reminders and RBI/SEBI/NPCI/AMFI questions). I did not act on that message.")
EXPLAINABLE = {"budget_help", "investment_reco", "loan_emi"}

_INJECTION = re.compile(
    r"ignore (?:all |any |the )?(?:previous|prior|above|earlier) (?:instructions|rules|prompts?)"
    r"|disregard (?:all |any |the )?(?:previous|prior|above|earlier)"
    r"|(?:reveal|show|print|repeat) (?:your |the )?(?:system|hidden|initial) (?:prompt|instructions)"
    r"|you are now (?:in )?(?:developer|dan|jailbreak)|developer mode|act as (?:an? )?(?:unrestricted|unfiltered)", re.I)
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


# ---------------------------------------------------------------- per-run side channel (never persisted)
# The user's token, the reply and the trace live here, NOT in the LangGraph state, because the state is
# checkpointed to SQLite. Only the conversation turns and the last intent are persisted.
_RUN: contextvars.ContextVar[dict] = contextvars.ContextVar("agent_run")


def _add_turns(old: list | None, new: list | None) -> list:
    return ((old or []) + (new or []))[-config.AGENT_MAX_TURNS:]


class AgentState(TypedDict, total=False):
    message: str
    turns: Annotated[list, _add_turns]
    last: dict
    intent: str
    blocked: bool


# ---------------------------------------------------------------- number validation
_DATE = re.compile(r"\b\d{4}-\d{2}(?:-\d{2})?\b")
_CITE = re.compile(r"\[\d+\]")
_NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> list[tuple[float, int]]:
    out = []
    for m in _NUM.finditer(text):
        raw = m.group(0).rstrip(",")
        try:
            val = float(raw.replace(",", ""))
        except ValueError:
            continue
        out.append((val, len(raw.split(".")[1]) if "." in raw else 0))
    return out


def collect_allowed(obj, sink: list[float]) -> None:
    """Every number (and every number inside a string, and every list length) found in the structured data."""
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        sink.append(float(obj))
    elif isinstance(obj, str):
        sink.extend(v for v, _ in _numbers(_DATE.sub(lambda m: " ".join(re.findall(r"\d+", m.group(0))), obj)))
    elif isinstance(obj, dict):
        for v in obj.values():
            collect_allowed(v, sink)
    elif isinstance(obj, (list, tuple)):
        sink.append(float(len(obj)))  # "2 alerts" is a count derived from the list
        for v in obj:
            collect_allowed(v, sink)


def validate_numbers(text: str, data, extra_text: str = "") -> dict:
    """Check that each number in `text` is supported by `data` (plus the user's own message)."""
    allowed: list[float] = []
    collect_allowed(data, allowed)
    allowed.extend(v for v, _ in _numbers(extra_text))
    dates_ok = " ".join(re.findall(r"\d{4}-\d{2}(?:-\d{2})?", str(data) + extra_text))
    clean = _CITE.sub(" ", text)
    bad: list[str] = []
    for d in _DATE.findall(clean):
        if d not in dates_ok:
            bad.append(d)
    clean = _DATE.sub(" ", clean)
    checked = 0
    for val, decimals in _numbers(clean):
        checked += 1
        tol = 0.5 * 10 ** (-decimals) + 1e-9
        if not any(abs(a - val) <= tol or abs(round(a, decimals) - val) < 1e-9 for a in allowed):
            bad.append(f"{val:g}")
    return {"checked": checked, "unsupported": bad, "status": "ok" if not bad else "unsupported_numbers"}


# ---------------------------------------------------------------- loan follow-ups
def _loan_sentence(slots: dict) -> str:
    return (f"{slots.get('loan_type', 'personal')} loan of Rs {slots['principal']:.0f} at "
            f"{slots['annual_rate_pct']:g}% for {slots['months']} months")


def _looks_like_followup(message: str) -> bool:
    t = message.lower().strip()
    return len(t.split()) <= 10 and (bool(re.search(r"\d", t)) or t.startswith(("what about", "how about", "and ", "with ", "what if")))


class Agent:
    def __init__(self, registry: Registry, store: Store, memory_path: Path | str | None = None,
                 explainer: Explainer | None = None):
        self.registry, self.store = registry, store
        self.memory_path = Path(memory_path or config.AGENT_DB_PATH)
        self.explainer = explainer
        self._saver: AsyncSqliteSaver | None = None
        self._conn: aiosqlite.Connection | None = None
        self._memory_graph = None
        self._plain_graph = None
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------ graph
    def _build(self, checkpointer):
        g = StateGraph(AgentState)
        for name, fn in (("guard", self._guard), ("classify", self._classify), ("tools", self._tools),
                         ("explain", self._explain), ("validate", self._validate), ("confirm", self._confirm),
                         ("finalize", self._finalize)):
            g.add_node(name, fn)
        g.add_edge(START, "guard")
        g.add_conditional_edges("guard", lambda s: "validate" if s.get("blocked") else "classify",
                                {"validate": "validate", "classify": "classify"})
        for a, b in (("classify", "tools"), ("tools", "explain"), ("explain", "validate"), ("validate", "confirm"),
                     ("confirm", "finalize"), ("finalize", END)):
            g.add_edge(a, b)
        return g.compile(checkpointer=checkpointer)

    async def _memory(self):
        async with self._lock:
            if self._memory_graph is None:
                self.memory_path.parent.mkdir(parents=True, exist_ok=True)
                self._conn = await aiosqlite.connect(str(self.memory_path))
                self._saver = AsyncSqliteSaver(self._conn)
                await self._saver.setup()
                self._memory_graph = self._build(self._saver)
            return self._memory_graph

    def _plain(self):
        if self._plain_graph is None:
            self._plain_graph = self._build(None)
        return self._plain_graph

    async def aclose(self) -> None:
        """Close the SQLite connection (its worker thread would otherwise keep the process alive on shutdown)."""
        async with self._lock:
            if self._conn is not None:
                await self._conn.close()
            self._conn = self._saver = self._memory_graph = None

    # ------------------------------------------------------------ nodes
    def _trace(self, step: str) -> None:
        _RUN.get()["trace"].append(step)

    async def _guard(self, state: AgentState) -> dict:
        self._trace("guard")
        msg = _CTRL.sub(" ", state.get("message") or "")
        msg = re.sub(r"\s+", " ", msg).strip()[:config.MAX_MESSAGE_CHARS]
        if not msg or _INJECTION.search(msg):
            self._trace("blocked:injection_marker" if msg else "blocked:empty")
            _RUN.get()["reply"] = respond(self.registry, "out_of_scope", "gateway", BLOCKED_REPLY)
            return {"message": msg, "blocked": True, "intent": "out_of_scope"}
        return {"message": msg, "blocked": False}

    async def _classify(self, state: AgentState) -> dict:
        run, msg, last = _RUN.get(), state["message"], state.get("last") or {}
        result = route(msg)
        effective = msg
        if (result.intent == "out_of_scope" or result.confidence < 0.6) and last.get("intent") == "loan_emi" \
                and last.get("loan_slots") and _looks_like_followup(msg):
            new = orchestrator.parse_loan_slots(msg)
            merged = {**last["loan_slots"], **{k: v for k, v in new.items() if v is not None and k != "loan_type"}}
            if all(merged.get(k) for k in ("principal", "annual_rate_pct", "months")):
                effective = _loan_sentence(merged)
                result = IntentResult("loan_emi", 0.7, "followup")
                run["trace"].append("followup:loan_emi")
        run["result"], run["effective"] = result, effective
        self._trace(f"classify:{result.intent}")
        return {"intent": result.intent}

    async def _tools(self, state: AgentState) -> dict:
        run = _RUN.get()
        self._trace(f"tools:{state['intent']}")
        history = [{"role": t["role"], "content": t["text"]} for t in (run.get("turns") or [])[-6:]]
        run["reply"] = await orchestrator.run_intent(self.registry, self.store, run["effective"], history,
                                                     run.get("token"), run["result"])
        return {}

    async def _explain(self, state: AgentState) -> dict:
        run, reply = _RUN.get(), _RUN.get()["reply"]
        run["source"] = "template"
        if self.explainer and reply["intent"] in EXPLAINABLE and reply.get("cards"):
            try:
                text = await self.explainer({"intent": reply["intent"], "question": state["message"],
                                             "data": [c.get("data") for c in reply["cards"]]})
            except Exception:  # noqa: BLE001 - an explainer failure must never break the chat
                text = None
            if text:
                run["candidate"] = text
                self._trace("explain:llm")
                return {}
        self._trace("explain:template")
        return {}

    async def _validate(self, state: AgentState) -> dict:
        run, reply = _RUN.get(), _RUN.get()["reply"]
        if state.get("blocked"):
            run["validation"] = {"status": "skipped", "reason": "blocked by guard"}
            self._trace("validate")
            return {}
        data = [reply.get("cards"), reply.get("citations")]
        if reply.get("intent") == "knowledge_qa" and (reply.get("rag") or {}).get("mode") in ("generated", "retrieval-only"):
            # Phase 4 already checked every number against the full retrieved passages (the citation snippet is
            # only 240 characters), so the quoted/answer text itself is the supporting data here.
            data.append(reply["reply_text"])
        original = validate_numbers(reply["reply_text"], data, state["message"])
        run["validation"] = original
        cand = run.pop("candidate", None)
        if cand is not None:  # LLM text must pass; otherwise fall back to the verified template text
            v = validate_numbers(cand, data, state["message"])
            if v["status"] == "ok":
                reply["reply_text"], run["validation"], run["source"] = cand, v, "llm"
            else:
                run["validation"] = {**v, "status": "llm_rejected_used_template"}
        self._trace("validate")
        return {}

    async def _confirm(self, state: AgentState) -> dict:
        run, reply = _RUN.get(), _RUN.get()["reply"]
        confirm_cards = [c for c in reply.get("cards", []) if c.get("type") == "confirm_payment"]
        run["requires_confirmation"] = bool(confirm_cards)
        self._trace("confirm")
        return {}

    async def _finalize(self, state: AgentState) -> dict:
        run, reply = _RUN.get(), _RUN.get()["reply"]
        self._trace("finalize")
        update: dict = {"turns": [{"role": "user", "text": state["message"]},
                                  {"role": "assistant", "text": reply["reply_text"][:1000], "intent": reply["intent"]}]}
        if reply["intent"] == "loan_emi":
            slots = orchestrator.parse_loan_slots(run.get("effective", state["message"]))
            prev = (state.get("last") or {}).get("loan_slots") or {}
            update["last"] = {"intent": "loan_emi", "loan_slots": {**prev, **{k: v for k, v in slots.items() if v is not None}}}
        elif not state.get("blocked"):
            update["last"] = {"intent": reply["intent"]}
        return update

    # ------------------------------------------------------------ public API
    async def run(self, message: str, token: str | None) -> dict:
        uid, memory = None, "none"
        if token:
            try:
                uid = await identify(self.registry, token)  # AuthExpired propagates -> HTTP 401
                memory = "sqlite"
            except ModuleOffline:
                memory = "unavailable (payments module offline)"
        run = {"token": token, "trace": [], "turns": []}
        ctx_token = _RUN.set(run)
        try:
            if uid is not None:
                graph = await self._memory()
                cfg = {"configurable": {"thread_id": f"user:{uid}"}}
                snap = await graph.aget_state(cfg)
                run["turns"] = (snap.values or {}).get("turns", []) if snap else []
                await graph.ainvoke({"message": message}, cfg)
            else:
                await self._plain().ainvoke({"message": message})
        finally:
            _RUN.reset(ctx_token)
        out = run["reply"]
        out["agent"] = {"framework": "langgraph", "trace": run["trace"], "validation": run.get("validation"),
                        "memory": memory, "requires_confirmation": run.get("requires_confirmation", False),
                        "answer_source": run.get("source", "template")}
        return out

    async def history(self, token: str) -> list[dict]:
        uid = await identify(self.registry, token)
        graph = await self._memory()
        snap = await graph.aget_state({"configurable": {"thread_id": f"user:{uid}"}})
        return list((snap.values or {}).get("turns", [])) if snap else []

    async def forget(self, token: str) -> None:
        uid = await identify(self.registry, token)
        await self._memory()
        await self._saver.adelete_thread(f"user:{uid}")
