"""Small explainer LLM service (port 8005) + the adapter the LangGraph agent calls.

    python -m uvicorn app.llm_main:app --port 8005

* POST /explain  {intent, question, data:[card data...]} -> {text, validation, model, latency_ms}
  Builds the SAME compact prompt that was used for fine-tuning (src.phase7.sft_data.compact) and asks a local Ollama
  model at temperature 0. The service never invents a fallback answer: if the model is down it returns 503 and the
  agent keeps its verified template text.
* The agent's validator is the real gate: LLM text is only shown if every number appears in the card data.
Educational insights only, not licensed investment advice. Simulated system.
"""
from __future__ import annotations

import os
import time
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .numcheck import validate_numbers
from .sft_data import build_messages, compact

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
EXPLAINER_MODEL = os.getenv("EXPLAINER_MODEL", "finavatar-qwen")
EXPLAINABLE = {"budget_help", "investment_reco", "loan_emi"}


class ExplainIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: str
    question: str = Field(max_length=500)
    data: list[Any] = Field(default_factory=list, max_length=5)


def create_app(client: httpx.AsyncClient | None = None) -> FastAPI:
    app = FastAPI(title="FinAvatar explainer LLM service", version="1.0")
    http = client or httpx.AsyncClient(timeout=float(os.getenv("EXPLAINER_TIMEOUT", "60")))

    @app.get("/health")
    async def health():
        try:
            r = await http.get(f"{OLLAMA_URL}/api/tags", timeout=3)
            names = [m.get("name", "") for m in r.json().get("models", [])]
            return {"status": "ok", "ollama": True, "model": EXPLAINER_MODEL,
                    "model_installed": any(n.split(":")[0] == EXPLAINER_MODEL.split(":")[0] for n in names)}
        except Exception:  # noqa: BLE001
            return {"status": "degraded", "ollama": False, "model": EXPLAINER_MODEL, "model_installed": False}

    @app.post("/explain")
    async def explain(body: ExplainIn):
        if body.intent not in EXPLAINABLE:
            raise HTTPException(422, f"intent must be one of {sorted(EXPLAINABLE)}")
        data = compact(body.intent, body.data)
        t0 = time.perf_counter()
        try:
            r = await http.post(f"{OLLAMA_URL}/api/chat", json={
                "model": EXPLAINER_MODEL, "stream": False, "messages": build_messages(body.question, data),
                "options": {"temperature": 0, "num_predict": 220, "num_ctx": 2048}})
            r.raise_for_status()
            text = (r.json().get("message") or {}).get("content", "").strip()
        except (httpx.HTTPError, ValueError):
            raise HTTPException(503, "explainer model is not reachable")
        if not text:
            raise HTTPException(503, "explainer returned no text")
        return {"text": text, "validation": validate_numbers(text, data, body.question),
                "model": EXPLAINER_MODEL, "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}

    return app


def make_explainer(service_url: str, timeout: float | None = None, client: httpx.AsyncClient | None = None):
    """Adapter with the agent's Explainer signature: async ({intent, question, data}) -> str | None."""
    base = service_url.rstrip("/")
    t = timeout or float(os.getenv("EXPLAINER_TIMEOUT", "30"))

    async def explainer(payload: dict) -> str | None:
        try:
            c = client or httpx.AsyncClient(timeout=t)
            try:
                r = await c.post(f"{base}/explain", json={"intent": payload.get("intent"),
                                                          "question": str(payload.get("question", ""))[:500],
                                                          "data": payload.get("data") or []})
            finally:
                if client is None:
                    await c.aclose()
            return r.json().get("text") if r.status_code == 200 else None
        except Exception:  # noqa: BLE001 - never break the chat; the agent falls back to template text
            return None

    return explainer
