"""One async HTTP client per module, plus a registry that reports online/offline.

Rules: a timeout per module, ONE retry (connection failures and 502/503/504 only), and clear
errors. A module that cannot be reached raises ModuleOffline; callers turn that into a
"module offline" answer and everything else keeps working.

Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

import httpx

from . import config


class ModuleOffline(Exception):
    """The module could not be reached (connection refused, timeout, bad gateway)."""

    def __init__(self, module: str, reason: str):
        super().__init__(f"{module} offline: {reason}")
        self.module, self.reason = module, reason


class AuthExpired(Exception):
    """The payments module rejected the Bearer token (missing, invalid or expired)."""


class UpstreamError(Exception):
    """A module answered with an error status the caller cannot work around."""

    def __init__(self, module: str, status: int, message: str):
        super().__init__(f"{module} returned HTTP {status}: {message}")
        self.module, self.status, self.message = module, status, message


@dataclass
class Reply:
    status: int
    data: Any

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


class ModuleClient:
    def __init__(self, spec: config.ModuleSpec, status: dict, transport=None, retries: int = config.RETRIES):
        self.spec, self._status, self._transport, self.retries = spec, status, transport, retries

    @property
    def key(self) -> str:
        return self.spec.key

    def _mark(self, state: str) -> None:
        self._status[self.spec.key] = state

    async def request(self, method: str, path: str, *, json_body: Any = None, params: dict | None = None,
                      headers: dict | None = None, token: str | None = None,
                      timeout: float | None = None, retries: int | None = None) -> Reply:
        hdrs = {"Accept": "application/json"}
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        hdrs.update(headers or {})
        limit = self.spec.timeout if timeout is None else timeout
        attempts = 1 + (self.retries if retries is None else retries)
        last = "unreachable"
        for attempt in range(attempts):
            try:
                async with httpx.AsyncClient(transport=self._transport, timeout=limit) as client:
                    resp = await client.request(method, self.spec.base_url + path, json=json_body,
                                                params=params, headers=hdrs)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                last = f"connection failed ({type(exc).__name__})"
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.15)
                continue
            except httpx.TimeoutException:
                self._mark("offline")
                raise ModuleOffline(self.spec.key, f"no answer within {limit:.0f}s")
            except httpx.HTTPError as exc:
                self._mark("offline")
                raise ModuleOffline(self.spec.key, f"network error ({type(exc).__name__})")
            if resp.status_code in (502, 503, 504):
                last = f"HTTP {resp.status_code}"
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.15)
                    continue
                self._mark("offline")
                raise ModuleOffline(self.spec.key, last)
            self._mark("online")
            try:
                data = resp.json()
            except ValueError:
                data = {"raw": resp.text[:300]}
            return Reply(resp.status_code, data)
        self._mark("offline")
        raise ModuleOffline(self.spec.key, last)


class Registry:
    """Holds the five clients and the last known online/offline state of each."""

    def __init__(self, specs: dict | None = None, transport=None):
        self.specs = specs or config.MODULES
        self.status: dict[str, str] = {k: "unknown" for k in self.specs}
        self.clients = {k: ModuleClient(s, self.status, transport) for k, s in self.specs.items()}

    def __getitem__(self, key: str) -> ModuleClient:
        return self.clients[key]

    def __getattr__(self, key: str) -> ModuleClient:  # registry.payments, registry.assistant, ...
        clients = self.__dict__.get("clients", {})
        if key in clients:
            return clients[key]
        raise AttributeError(key)

    async def _probe(self, key: str, timeout: float) -> tuple[str, dict]:
        start = time.perf_counter()
        try:
            reply = await self.clients[key].request("GET", "/health", timeout=timeout, retries=0)
        except ModuleOffline as exc:
            return key, {"status": "offline", "reason": exc.reason, "label": self.specs[key].label}
        ms = round((time.perf_counter() - start) * 1000)
        body = reply.data if isinstance(reply.data, dict) else {}
        if reply.status != 200:
            state = "degraded"
        else:
            state = "online" if str(body.get("status", "ok")).lower() == "ok" else "degraded"
        self.status[key] = state
        info = {"status": state, "latency_ms": ms, "label": self.specs[key].label}
        if key == "payments":
            info["fraud_service_reachable"] = body.get("fraud_service_reachable")
            info["budget_service_reachable"] = body.get("budget_service_reachable")
        return key, info

    async def health_all(self, timeout: float | None = None) -> dict[str, dict]:
        limit = config.HEALTH_TIMEOUT if timeout is None else timeout
        results = await asyncio.gather(*(self._probe(k, limit) for k in self.specs))
        out = dict(results)
        for key, info in out.items():
            self.status[key] = info["status"]
        return out
