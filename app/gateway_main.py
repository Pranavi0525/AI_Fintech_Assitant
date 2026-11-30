"""Phase 6 API gateway (port 8010).

Run:  python -m uvicorn app.gateway_main:app --port 8010

The browser talks ONLY to this gateway. The gateway talks to the five modules:
  fraud :8000, budget :8001, investments :8002, assistant (RAG) :8003, payments :8004.

* Stores no passwords and no secrets. The user's Bearer token is passed through to payments,
  which is the only component able to verify it.
* A module that is down produces a clear 503 {"error": {"module": ..., "module_offline": true}} for the
  routes that need it; everything else keeps working.
* Chat text never moves money (see src/phase6/orchestrator.py). /transfer and /bill are plain
  proxies that the UI calls only from its explicit Confirm button, always with an Idempotency-Key.

Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any, Optional

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from src.phase6 import config, loan as loan_engine, orchestrator, personal, planning, statement_routes
try:  # LangGraph is optional: without it the gateway still works and the UI falls back to the plain /chat route
    from src.phase6.agent import Agent
except ImportError as _exc:  # pragma: no cover - depends on the local environment
    Agent = None
    logging.getLogger("gateway").warning("LangGraph agent disabled (%s). Run: pip install -r requirements_phase6.txt", _exc)
from src.phase6.clients import AuthExpired, ModuleOffline, Registry, Reply, UpstreamError
from src.phase6.orchestrator import identify, unwrap
from src.phase6.ratelimit import RateLimiter
from src.phase6.store import Store

log = logging.getLogger("gateway")


# ---------------------------------------------------------------- request models
class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(max_length=64)
    password: str = Field(max_length=128)


class RegisterIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=80)


class EntryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entry_date: str
    kind: str = Field(pattern="^(debit|credit)$")
    amount: float | str
    description: str = Field(min_length=1, max_length=100)
    category: Optional[str] = None


class LimitsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limits: dict[str, float | str | None] = Field(max_length=20)


class ChatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=config.MAX_MESSAGE_CHARS)
    history: list[dict] = Field(default_factory=list, max_length=config.MAX_HISTORY_TURNS)


class BeneficiaryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60)
    account_number: str = Field(min_length=6, max_length=20)


class TransferIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    beneficiary_id: int
    amount: float | str
    description: Optional[str] = Field(default=None, max_length=100)


class BillPayIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bill_id: int


class BillIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    biller: str = Field(min_length=1, max_length=60)
    amount: float | str
    due_date: str
    recurring: bool = False


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str
    note: Optional[str] = Field(default=None, max_length=200)


class ReverseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Optional[str] = Field(default=None, max_length=200)


class RiskAnswersIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    age: str
    income_stability: str
    dependents: str
    horizon: str
    goal: str
    loss_tolerance: str
    experience: str
    emergency_fund: str


class LoanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    loan_type: str = "personal"
    principal: float = Field(gt=0)
    annual_rate_pct: float = Field(ge=0)
    years: Optional[float] = Field(default=None, gt=0)
    months: Optional[int] = Field(default=None, gt=0)
    extra_monthly: float = Field(default=0, ge=0)
    lump_sum: float = Field(default=0, ge=0)
    lump_sum_month: int = Field(default=1, ge=1)

    def tenure_months(self) -> int:
        if self.months is not None:
            return self.months
        if self.years is not None:
            return int(round(self.years * 12))
        raise ValueError("give years or months")


class LoanOfferIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Optional[str] = Field(default=None, max_length=40)
    loan_type: str = "personal"
    principal: float = Field(gt=0)
    annual_rate_pct: float = Field(ge=0)
    months: int = Field(gt=0)


class LoanCompareIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    offers: list[LoanOfferIn] = Field(min_length=2, max_length=4)


class SipIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    monthly: float
    annual_return_pct: float
    years: int
    step_up_pct: float = 0


class SipCompareIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amounts: list[float] = Field(min_length=2, max_length=4)
    annual_return_pct: float
    years: int


class RetirementIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_age: int
    retirement_age: int
    life_expectancy: int = 85
    monthly_expense_today: float
    inflation_pct: float = 6
    pre_return_pct: float = 11
    post_return_pct: float = 7
    current_corpus: float = 0
    monthly_sip: float = 0
    step_up_pct: float = 0


class HoldingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Optional[str] = Field(default=None, max_length=60)
    asset_class: str = Field(max_length=20)
    value: float


class PortfolioIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    holdings: list[HoldingIn] = Field(min_length=1, max_length=30)
    target: Optional[dict[str, float]] = None


class RecommendIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    band: Optional[str] = None
    include_mean_variance: bool = False
    include_equity_sleeve_example: bool = False


class GoalPlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    goal_amount: float = Field(gt=0)
    years: float = Field(gt=0, le=60)
    current_savings: float = Field(default=0, ge=0)
    monthly_sip: float = Field(default=0, ge=0)
    band: Optional[str] = None
    annual_return_pct: Optional[float] = None
    annual_volatility_pct: Optional[float] = None


# ---------------------------------------------------------------- helpers
def error_body(status: int, message: str, **extra) -> dict:
    body = {"simulated": True, "notice": config.SIMULATED_NOTICE, "error": {"status": status, "message": message}}
    body["error"].update(extra)
    return body


def bearer(authorization: Optional[str]) -> str:
    if not authorization or not authorization.lower().startswith("bearer ") or len(authorization) < 12:
        raise HTTPException(401, "missing bearer token")
    return authorization[7:].strip()


def passthrough(reply: Reply) -> JSONResponse:
    """Return a module's answer (including its error envelope) with its original status code."""
    return JSONResponse(status_code=reply.status, content=reply.data)


def create_app(registry: Registry | None = None, store: Store | None = None,
               chat_rate: tuple[int, int] | None = None, login_rate: tuple[int, int] | None = None,
               agent_memory_path=None, explainer=None) -> FastAPI:
    registry = registry or Registry()
    store = store or Store(config.DB_PATH)
    limiter = RateLimiter()
    chat_rate = chat_rate or config.CHAT_RATE
    login_rate = login_rate or config.LOGIN_RATE

    agent = Agent(registry, store, agent_memory_path, explainer=explainer) if Agent is not None else None

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        if agent is not None:
            await agent.aclose()  # closes the agent's SQLite memory connection so the process can exit

    app = FastAPI(title="FinTech Assistant - Phase 6 gateway (SIMULATED)", version="1.0",
                  description=config.SIMULATED_BANNER, lifespan=lifespan)
    app.state.registry, app.state.store = registry, store

    app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_credentials=False,
                       allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
                       allow_headers=["Authorization", "Content-Type", "Idempotency-Key"])

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    # -------------------------------------------------- error handlers (uniform {"error": {...}} shape)
    @app.exception_handler(HTTPException)
    async def http_exc(_: Request, exc: HTTPException):
        return JSONResponse(status_code=exc.status_code, content=error_body(exc.status_code, str(exc.detail)),
                            headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_exc(_: Request, exc: RequestValidationError):
        # Never echo the submitted values back (a login body contains a password).
        errors = [{"loc": [str(x) for x in e.get("loc", [])], "msg": e.get("msg")} for e in exc.errors()]
        return JSONResponse(status_code=422, content=error_body(422, "validation error", errors=errors))

    @app.exception_handler(ModuleOffline)
    async def offline_exc(_: Request, exc: ModuleOffline):
        label = config.MODULES[exc.module].label
        return JSONResponse(status_code=503, content=error_body(
            503, f"The {label} module is offline ({exc.reason}).", module=exc.module, module_offline=True))

    @app.exception_handler(AuthExpired)
    async def auth_exc(_: Request, exc: AuthExpired):
        return JSONResponse(status_code=401, content=error_body(401, "invalid or expired token"),
                            headers={"WWW-Authenticate": "Bearer"})

    @app.exception_handler(UpstreamError)
    async def upstream_exc(_: Request, exc: UpstreamError):
        return JSONResponse(status_code=502, content=error_body(
            502, f"{exc.module}: {exc.message}", module=exc.module, upstream_status=exc.status))

    def client_ip(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    async def call(module: str, method: str, path: str, *, token: str | None = None, json_body: Any = None,
                   params: dict | None = None, headers: dict | None = None) -> Reply:
        return await registry[module].request(method, path, token=token, json_body=json_body,
                                              params=params, headers=headers)

    # -------------------------------------------------- health
    @app.get("/health")
    async def health():
        modules = await registry.health_all()
        online = sum(1 for m in modules.values() if m["status"] == "online")
        return {"gateway": "ok", "simulated": True, "notice": config.SIMULATED_NOTICE,
                "modules_online": online, "modules_total": len(modules), "modules": modules,
                "disclaimer": config.SIMULATED_BANNER}

    # -------------------------------------------------- auth + account
    @app.post("/auth/login")
    async def login(body: LoginIn, request: Request):
        limiter.check(f"login-ip:{client_ip(request)}", *login_rate)
        limiter.check(f"login-user:{body.username.lower()}", *login_rate)
        # The body is forwarded and never logged; the gateway stores no passwords.
        return passthrough(await call("payments", "POST", "/auth/login",
                                      json_body={"username": body.username, "password": body.password}))

    @app.post("/auth/register")
    async def register(body: RegisterIn, request: Request):
        limiter.check(f"register-ip:{client_ip(request)}", *login_rate)
        # Forwarded to payments (which validates the password and username rules); never logged or stored here.
        return passthrough(await call("payments", "POST", "/auth/register", json_body=body.model_dump()))

    @app.get("/me")
    async def me(authorization: Optional[str] = Header(None)):
        token = bearer(authorization)
        reply = await call("payments", "GET", "/accounts/me", token=token)
        data = unwrap(reply)
        uid = await identify(registry, token)
        return {"simulated": True, "notice": config.SIMULATED_NOTICE, "disclaimer": config.SIMULATED_BANNER,
                "data": {"user_id": uid, "account": data, "saved_risk_band": store.get_band(uid)}}

    @app.get("/accounts")
    async def accounts(authorization: Optional[str] = Header(None)):
        return passthrough(await call("payments", "GET", "/accounts/me", token=bearer(authorization)))

    @app.get("/beneficiaries")
    async def beneficiaries(authorization: Optional[str] = Header(None)):
        return passthrough(await call("payments", "GET", "/beneficiaries", token=bearer(authorization)))

    @app.post("/beneficiaries")
    async def add_beneficiary(body: BeneficiaryIn, authorization: Optional[str] = Header(None)):
        return passthrough(await call("payments", "POST", "/beneficiaries", token=bearer(authorization),
                                      json_body=body.model_dump()))

    # -------------------------------------------------- transactions + payments
    @app.get("/transactions")
    async def transactions(request: Request, authorization: Optional[str] = Header(None)):
        allowed = {"status", "type", "category", "date_from", "date_to", "limit", "offset"}
        params = {k: v for k, v in request.query_params.items() if k in allowed}
        return passthrough(await call("payments", "GET", "/transactions", token=bearer(authorization), params=params))

    @app.get("/transactions/{txn_id}")
    async def transaction(txn_id: int, authorization: Optional[str] = Header(None)):
        return passthrough(await call("payments", "GET", f"/transactions/{txn_id}", token=bearer(authorization)))

    @app.post("/transfer")
    async def transfer(body: TransferIn, authorization: Optional[str] = Header(None),
                       idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key")):
        token = bearer(authorization)
        if not idempotency_key:
            raise HTTPException(422, "Idempotency-Key header is required")
        return passthrough(await call("payments", "POST", "/payments/transfer", token=token,
                                      json_body=body.model_dump(exclude_none=True),
                                      headers={"Idempotency-Key": idempotency_key}))

    @app.post("/bill")
    async def pay_bill(body: BillPayIn, authorization: Optional[str] = Header(None),
                       idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key")):
        token = bearer(authorization)
        if not idempotency_key:
            raise HTTPException(422, "Idempotency-Key header is required")
        return passthrough(await call("payments", "POST", "/payments/bill", token=token,
                                      json_body=body.model_dump(), headers={"Idempotency-Key": idempotency_key}))

    @app.post("/precheck")
    async def precheck(body: TransferIn, authorization: Optional[str] = Header(None)):
        return passthrough(await call("payments", "POST", "/payments/precheck", token=bearer(authorization),
                                      json_body=body.model_dump(exclude_none=True)))

    @app.get("/reminders")
    async def reminders(authorization: Optional[str] = Header(None)):
        return passthrough(await call("payments", "GET", "/reminders", token=bearer(authorization)))

    @app.post("/reminders/{reminder_id}/done")
    async def reminder_done(reminder_id: int, authorization: Optional[str] = Header(None)):
        return passthrough(await call("payments", "POST", f"/reminders/{reminder_id}/done", token=bearer(authorization)))

    @app.get("/bills")
    async def bills(status: Optional[str] = None, authorization: Optional[str] = Header(None)):
        return passthrough(await call("payments", "GET", "/bills", token=bearer(authorization),
                                      params={"status": status} if status else None))

    @app.post("/bills")
    async def create_bill(body: BillIn, authorization: Optional[str] = Header(None)):
        return passthrough(await call("payments", "POST", "/bills", token=bearer(authorization),
                                      json_body=body.model_dump()))

    # -------------------------------------------------- admin (role enforced by the payments module)
    @app.post("/admin/review/{txn_id}")
    async def admin_review(txn_id: int, body: ReviewIn, authorization: Optional[str] = Header(None)):
        return passthrough(await call("payments", "POST", f"/admin/review/{txn_id}", token=bearer(authorization),
                                      json_body=body.model_dump(exclude_none=True)))

    @app.post("/admin/reverse/{txn_id}")
    async def admin_reverse(txn_id: int, body: ReverseIn, authorization: Optional[str] = Header(None)):
        return passthrough(await call("payments", "POST", f"/admin/reverse/{txn_id}", token=bearer(authorization),
                                      json_body=body.model_dump(exclude_none=True)))

    @app.get("/admin/audit")
    async def admin_audit(limit: int = Query(50, ge=1, le=500), authorization: Optional[str] = Header(None)):
        return passthrough(await call("payments", "GET", "/admin/audit", token=bearer(authorization),
                                      params={"limit": limit}))

    @app.get("/admin/audit/verify")
    async def admin_verify(authorization: Optional[str] = Header(None)):
        return passthrough(await call("payments", "GET", "/admin/audit/verify", token=bearer(authorization)))

    # -------------------------------------------------- budget analysis of the user's own payments
    @app.get("/analyze-me")
    async def analyze_me(authorization: Optional[str] = Header(None)):
        token = bearer(authorization)
        analysis, meta = await orchestrator.analyze_user(registry, token, store=store)
        return {"simulated": True, "notice": config.SIMULATED_NOTICE, "meta": meta, "data": analysis,
                "disclaimer": (analysis or {}).get("disclaimer") or config.BUDGET_FALLBACK_DISCLAIMER}

    # -------------------------------------------------- personal finance: manual entries, budget, yearly summary
    def pf_error(exc: personal.PersonalError) -> HTTPException:
        return HTTPException(422, str(exc))

    def entry_fields(body: EntryIn) -> tuple:
        try:
            return (personal.check_date(body.entry_date), body.kind, personal.to_paise(body.amount),
                    body.description.strip(), personal.check_category(body.category))
        except personal.PersonalError as exc:
            raise pf_error(exc)

    def pf_envelope(data: Any) -> dict:
        return {"simulated": True, "notice": config.SIMULATED_NOTICE, "data": data}

    # bank-statement CSV import (preview and consented import); routes live in src/phase6/statement_routes.py
    statement_routes.register(app, registry=registry, store=store, identify=identify, bearer=bearer, envelope=pf_envelope)

    @app.get("/entries")
    async def list_entries(month: Optional[str] = None, authorization: Optional[str] = Header(None)):
        uid = await identify(registry, bearer(authorization))
        if month and not personal.MONTH_RE.match(month):
            raise HTTPException(422, "month must be YYYY-MM")
        items = store.list_entries(uid, month=month)
        return pf_envelope({"items": items, "total": len(items), "categories": personal.CATEGORIES})

    @app.post("/entries", status_code=201)
    async def add_entry(body: EntryIn, authorization: Optional[str] = Header(None)):
        uid = await identify(registry, bearer(authorization))
        return pf_envelope(store.add_entry(uid, *entry_fields(body)))

    @app.put("/entries/{entry_id}")
    async def update_entry(entry_id: int, body: EntryIn, authorization: Optional[str] = Header(None)):
        uid = await identify(registry, bearer(authorization))
        row = store.update_entry(uid, entry_id, *entry_fields(body))
        if row is None:
            raise HTTPException(404, "entry not found")
        return pf_envelope(row)

    @app.delete("/entries/{entry_id}")
    async def delete_entry(entry_id: int, authorization: Optional[str] = Header(None)):
        uid = await identify(registry, bearer(authorization))
        if not store.delete_entry(uid, entry_id):
            raise HTTPException(404, "entry not found")
        return pf_envelope({"deleted": entry_id})

    @app.get("/budget")
    async def get_budget(authorization: Optional[str] = Header(None)):
        uid = await identify(registry, bearer(authorization))
        return pf_envelope({"limits": store.get_limits(uid), "categories": personal.CATEGORIES,
                            "limit_type": "amount"})

    @app.put("/budget")
    async def put_budget(body: LimitsIn, authorization: Optional[str] = Header(None)):
        uid = await identify(registry, bearer(authorization))
        try:
            paise = personal.check_limits(body.limits)
        except personal.PersonalError as exc:
            raise pf_error(exc)
        return pf_envelope({"limits": store.replace_limits(uid, paise), "categories": personal.CATEGORIES,
                            "limit_type": "amount"})

    @app.get("/yearly")
    async def yearly(year: Optional[str] = None, authorization: Optional[str] = Header(None)):
        token = bearer(authorization)
        uid = await identify(registry, token)
        from datetime import date as _date
        year = year or str(_date.today().year)
        try:
            payments, _ = await orchestrator.fetch_completed_transactions(registry, token)
            return pf_envelope(personal.yearly_summary(year, store.list_entries(uid, year=year), payments))
        except personal.PersonalError as exc:
            raise pf_error(exc)

    # -------------------------------------------------- investments
    @app.get("/risk-questions")
    async def risk_questions():
        return passthrough(await call("investments", "GET", "/risk-questions"))

    @app.get("/risk-profile")
    async def saved_risk_profile(authorization: Optional[str] = Header(None)):
        uid = await identify(registry, bearer(authorization))
        return {"saved": store.get_band(uid), "disclaimer": config.DISCLAIMER}

    @app.post("/risk-profile")
    async def risk_profile(body: RiskAnswersIn, authorization: Optional[str] = Header(None)):
        uid = await identify(registry, bearer(authorization))  # validated by payments before anything is saved
        reply = await call("investments", "POST", "/risk-profile", json_body=body.model_dump())
        data = reply.data
        if reply.ok and isinstance(data, dict) and isinstance(data.get("band"), str):
            score = data.get("score") if isinstance(data.get("score"), (int, float)) else None
            data = dict(data, band_saved=True, saved=store.save_band(uid, data["band"], score))
        return JSONResponse(status_code=reply.status, content=data)

    async def band_or_saved(authorization: Optional[str], band: Optional[str]) -> Optional[str]:
        if band:
            return band
        if not authorization:
            return None
        saved = store.get_band(await identify(registry, bearer(authorization)))
        return saved["band"] if saved else None

    @app.post("/recommend")
    async def recommend(body: RecommendIn, authorization: Optional[str] = Header(None)):
        band = await band_or_saved(authorization, body.band)
        if not band:
            raise HTTPException(409, "No saved risk band. Complete the risk questionnaire first.")
        payload = body.model_dump(exclude_none=True)
        payload["band"] = band
        return passthrough(await call("investments", "POST", "/recommend", json_body=payload))

    @app.post("/goal-plan")
    async def goal_plan(body: GoalPlanIn, authorization: Optional[str] = Header(None)):
        payload = body.model_dump(exclude_none=True)
        if not payload.get("band") and not (body.annual_return_pct is not None and body.annual_volatility_pct is not None):
            band = await band_or_saved(authorization, None)
            if not band:
                raise HTTPException(409, "No saved risk band. Complete the risk questionnaire first.")
            payload["band"] = band
        return passthrough(await call("investments", "POST", "/goal-plan", json_body=payload))

    # -------------------------------------------------- assistant sources + chat
    @app.get("/assistant/sources")
    async def assistant_sources():
        return passthrough(await call("assistant", "GET", "/sources"))

    # -------------------------------------------------- loan / EMI (pure maths in the gateway, no login needed)
    @app.post("/loan/calc")
    async def loan_calc(body: LoanIn):
        try:
            return loan_engine.calculate(body.loan_type, body.principal, body.annual_rate_pct, body.tenure_months(),
                                         extra_monthly=body.extra_monthly, lump_sum=body.lump_sum,
                                         lump_sum_month=body.lump_sum_month)
        except (loan_engine.LoanError, ValueError) as exc:
            raise HTTPException(422, str(exc))

    @app.post("/loan/compare")
    async def loan_compare(body: LoanCompareIn):
        try:
            return loan_engine.compare([o.model_dump() for o in body.offers])
        except (loan_engine.LoanError, ValueError) as exc:
            raise HTTPException(422, str(exc))

    # -------------------------------------------------- planning maths (SIP, retirement, portfolio): pure code, no login
    def _plan(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (planning.PlanningError, ValueError) as exc:
            raise HTTPException(422, str(exc))

    @app.post("/planning/sip")
    async def planning_sip(body: SipIn):
        return _plan(planning.sip_projection, body.monthly, body.annual_return_pct, body.years, body.step_up_pct)

    @app.post("/planning/sip-compare")
    async def planning_sip_compare(body: SipCompareIn):
        return _plan(planning.sip_compare, body.amounts, body.annual_return_pct, body.years)

    @app.post("/planning/retirement")
    async def planning_retirement(body: RetirementIn):
        return _plan(planning.retirement, **body.model_dump())

    @app.post("/planning/portfolio")
    async def planning_portfolio(body: PortfolioIn):
        return _plan(planning.portfolio_analysis, [h.model_dump() for h in body.holdings], body.target)

    @app.post("/chat")
    async def chat(body: ChatIn, request: Request, authorization: Optional[str] = Header(None)):
        limiter.check(f"chat:{client_ip(request)}", *chat_rate)
        token = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else None
        try:
            return await orchestrator.handle_chat(body.message, body.history, token, registry=registry, store=store)
        except AuthExpired:
            raise HTTPException(401, "invalid or expired token", headers={"WWW-Authenticate": "Bearer"})

    if agent is not None:
        # -------------------------------------------------- LangGraph agent chat (same rules as /chat, plus memory)
        def bearer_token(authorization: Optional[str]) -> Optional[str]:
            return authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else None

        @app.post("/chat/agent")
        async def chat_agent(body: ChatIn, request: Request, authorization: Optional[str] = Header(None)):
            limiter.check(f"chat:{client_ip(request)}", *chat_rate)
            try:
                return await agent.run(body.message, bearer_token(authorization))
            except AuthExpired:
                raise HTTPException(401, "invalid or expired token", headers={"WWW-Authenticate": "Bearer"})

        @app.get("/chat/agent/history")
        async def chat_agent_history(authorization: Optional[str] = Header(None)):
            token = bearer_token(authorization)
            if not token:
                raise HTTPException(401, "login required", headers={"WWW-Authenticate": "Bearer"})
            try:
                return {"data": {"turns": await agent.history(token)}}
            except AuthExpired:
                raise HTTPException(401, "invalid or expired token", headers={"WWW-Authenticate": "Bearer"})
            except ModuleOffline as exc:
                raise HTTPException(503, f"{exc}")

        @app.delete("/chat/agent/history")
        async def chat_agent_forget(authorization: Optional[str] = Header(None)):
            token = bearer_token(authorization)
            if not token:
                raise HTTPException(401, "login required", headers={"WWW-Authenticate": "Bearer"})
            try:
                await agent.forget(token)
            except AuthExpired:
                raise HTTPException(401, "invalid or expired token", headers={"WWW-Authenticate": "Bearer"})
            return {"data": {"forgotten": True}}

    return app


def _default_explainer():
    """Phase 7: set EXPLAINER_URL=http://127.0.0.1:8005 to let the fine-tuned model write the explanation text.
    Unset (the default) keeps the verified template text. Every LLM text still has to pass the number validator."""
    import os
    url = os.getenv("EXPLAINER_URL")
    if not url:
        return None
    from src.phase7.llm_service import make_explainer
    return make_explainer(url)


app = create_app(explainer=_default_explainer())
