"""
One wrapper for hosted APIs and Ollama through the OpenAI-compatible client.

Provider "none", a missing key or server, or any repeated failure makes
`available` False. rag.py then switches to RETRIEVAL-ONLY mode. Keys are read
from .env through config and are never printed or logged. Error messages carry
the exception class name only.
"""
from __future__ import annotations

import random
import time

from . import config

_FORCE_NONE = False


def set_force_none(flag: bool = True) -> None:
    """Used by evaluate.py --no-llm."""
    global _FORCE_NONE
    _FORCE_NONE = flag


class LLMUnavailable(Exception):
    pass


class LLMClient:
    def __init__(self):
        self.provider = config.LLM_PROVIDER
        self.model = config.LLM_MODEL
        self.base_url = config.LLM_BASE_URL
        self._client = None
        self._reason = ""
        self._last_call = 0.0
        self._cooldown_until = 0.0
        self._ollama_checked_at = 0.0
        self._ollama_ok = False
        self._configure()

    def _configure(self) -> None:
        if self.provider == "none":
            self._reason = "LLM_PROVIDER=none"
            return
        if self.provider == "api" and not config.LLM_API_KEY:
            self._reason = "LLM_API_KEY is missing in .env"
            return
        if not self.model:
            self._reason = "LLM_MODEL is missing in .env"
            return
        try:
            from openai import OpenAI
        except ImportError:
            self._reason = "the openai package is not installed"
            return
        kwargs = {"api_key": config.LLM_API_KEY or "ollama", "timeout": config.LLM_TIMEOUT, "max_retries": 0}
        if self.base_url:
            kwargs["base_url"] = self.base_url
        self._client = OpenAI(**kwargs)

    def _ollama_reachable(self) -> bool:
        if time.time() - self._ollama_checked_at < 30:
            return self._ollama_ok
        self._ollama_checked_at = time.time()
        try:
            import requests
            root = self.base_url.rstrip("/")
            root = root[:-3] if root.endswith("/v1") else root
            self._ollama_ok = requests.get(root + "/api/tags", timeout=2).status_code == 200
        except Exception:
            self._ollama_ok = False
        if not self._ollama_ok:
            self._reason = "Ollama server not reachable (start it with: ollama serve)"
        return self._ollama_ok

    @property
    def available(self) -> bool:
        if _FORCE_NONE or self._client is None or time.time() < self._cooldown_until:
            return False
        if self.provider == "ollama" and not self._ollama_reachable():
            return False
        return True

    @property
    def mode_label(self) -> str:
        if _FORCE_NONE:
            return "none (disabled by --no-llm)"
        if self.available:
            return f"{self.provider}:{self.model}"
        return f"none ({self._reason or 'unavailable'})"

    def chat(self, messages: list[dict], max_tokens: int | None = None, temperature: float | None = None) -> str:
        if not self.available:
            raise LLMUnavailable(self._reason or "LLM not available")
        last_err = "unknown"
        for attempt in range(config.LLM_MAX_RETRIES):
            wait = config.LLM_DELAY_SECONDS - (time.time() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            try:
                self._last_call = time.time()
                r = self._client.chat.completions.create(
                    model=self.model, messages=messages,
                    max_tokens=max_tokens or config.LLM_MAX_TOKENS,
                    temperature=config.LLM_TEMPERATURE if temperature is None else temperature)
                text = (r.choices[0].message.content or "").strip()
                if not text:
                    raise ValueError("empty response")
                return text
            except Exception as exc:
                name = type(exc).__name__
                if name in ("AuthenticationError", "PermissionDeniedError", "NotFoundError",
                            "BadRequestError", "UnprocessableEntityError"):
                    self._cooldown_until = time.time() + 300
                    self._reason = f"{name}: check LLM_API_KEY, LLM_MODEL and LLM_BASE_URL in .env"
                    raise LLMUnavailable(self._reason) from None
                last_err = name
                base = 4 if name == "RateLimitError" else 2
                time.sleep(min(40.0, base * (2 ** attempt) + random.random()))
        self._cooldown_until = time.time() + 120
        self._reason = f"{last_err} after {config.LLM_MAX_RETRIES} attempts (retrying in 2 min)"
        raise LLMUnavailable(self._reason)


_client: LLMClient | None = None


def get_llm() -> LLMClient:
    global _client
    if _client is None:
        _client = LLMClient()
    return _client