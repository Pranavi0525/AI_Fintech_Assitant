"""Phase 5 router (SIMULATED payments). Mount elsewhere with:
    from app.routers.payments import router as payments_router
    app.include_router(payments_router)
Every response carries simulated=true and the SIMULATED_NOTICE.
Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system."""
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from src.phase5 import audit, config, db, reminders, security, services


def ok(data, status_code=200):
    return JSONResponse(status_code=status_code, content=jsonable_encoder({
        "simulated": True, "notice": config.SIMULATED_NOTICE,
        "disclaimer": config.DISCLAIMER, "data": data}))


def err(status_code, message, headers=None, extra=None):
    body = {"simulated": True, "notice": config.SIMULATED_NOTICE,
            "error": {"status": status_code, "message": message}}
    if extra:
        body["error"].update(extra)
    return JSONResponse(status_code=status_code, content=jsonable_encoder(body), headers=headers)


class SimulatedRoute(APIRoute):
    """Wraps every error (service, auth, validation) in the SIMULATED envelope."""

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request):
            try:
                return await original(request)
            except services.ServiceError as exc:
                return err(exc.status, exc.message)
            except security.AuthError as exc:
                return err(401, str(exc), headers={"WWW-Authenticate": "Bearer"})
            except HTTPException as exc:
                return err(exc.status_code, str(exc.detail), headers=exc.headers)
            except RequestValidationError as exc:
                errors = [{"loc": list(e.get("loc", [])), "msg": e.get("msg"), "type": e.get("type")}
                          for e in exc.errors()]
                return err(422, "validation error", extra={"errors": errors})
        return handler


router = APIRouter(route_class=SimulatedRoute, tags=["phase5-simulated-payments"])
_bearer = HTTPBearer(auto_error=False)
_HTTP_BY_STATUS = {"COMPLETED": 200, "PENDING_REVIEW": 202, "BLOCKED": 403, "FAILED": 422, "REVERSED": 200}


def current_user(creds: Optional[HTTPAuthorizationCredentials] = Depends(_bearer)) -> dict:
    hdr = {"WWW-Authenticate": "Bearer"}
    if creds is None or creds.scheme.lower() != "bearer":
        raise HTTPException(401, "missing bearer token", headers=hdr)
    try:
        claims = security.verify_token(creds.credentials)
    except security.AuthError:
        raise HTTPException(401, "invalid or expired token", headers=hdr)
    with db.session() as conn:
        row = conn.execute("SELECT id, username, role FROM users WHERE id=?", (claims["uid"],)).fetchone()
    if not row:
        raise HTTPException(401, "invalid or expired token", headers=hdr)
    return {"id": row["id"], "username": row["username"], "role": row["role"]}  # role from DB


def require_admin(user: dict = Depends(current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "admin role required")
    return user


class RegisterIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=80)


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(max_length=64)
    password: str = Field(max_length=128)


class BeneficiaryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60)
    account_number: str = Field(min_length=6, max_length=20)


class TransferIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    beneficiary_id: int
    amount: Decimal
    description: Optional[str] = Field(default=None, max_length=100)


class BillPayIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bill_id: int


class BillIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    biller: str = Field(min_length=1, max_length=60)
    amount: Decimal
    due_date: str
    recurring: bool = False


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str
    note: Optional[str] = Field(default=None, max_length=200)


class ReverseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Optional[str] = Field(default=None, max_length=200)


# ---------------------------------------------------------------- auth + account
@router.post("/auth/register")
def register(body: RegisterIn):
    return ok(services.register(body.username, body.password, body.full_name, role="user"), 201)


@router.post("/auth/login")
def login(body: LoginIn):
    return ok(services.login(body.username, body.password))


@router.get("/accounts/me")
def accounts_me(user: dict = Depends(current_user)):
    return ok(services.get_account(user["id"]))


# ---------------------------------------------------------------- beneficiaries
@router.post("/beneficiaries")
def add_beneficiary(body: BeneficiaryIn, user: dict = Depends(current_user)):
    return ok(services.add_beneficiary(user["id"], body.name, body.account_number), 201)


@router.get("/beneficiaries")
def get_beneficiaries(user: dict = Depends(current_user)):
    return ok(services.list_beneficiaries(user["id"]))


# ---------------------------------------------------------------- payments
@router.post("/payments/transfer")
def pay_transfer(body: TransferIn, idempotency_key: str = Header(..., alias="Idempotency-Key"),
                 user: dict = Depends(current_user)):
    view = services.transfer(user["id"], body.beneficiary_id, body.amount, idempotency_key, body.description)
    return ok(view, _HTTP_BY_STATUS.get(view["status"], 200))


@router.post("/payments/bill")
def pay_bill(body: BillPayIn, idempotency_key: str = Header(..., alias="Idempotency-Key"),
             user: dict = Depends(current_user)):
    view = services.pay_bill(user["id"], body.bill_id, idempotency_key)
    return ok(view, _HTTP_BY_STATUS.get(view["status"], 200))


# ---------------------------------------------------------------- transactions
@router.get("/transactions")
def get_transactions(status: Optional[str] = None, txn_type: Optional[str] = Query(None, alias="type"),
                     category: Optional[str] = None, date_from: Optional[str] = None,
                     date_to: Optional[str] = None, limit: int = Query(20, ge=1, le=100),
                     offset: int = Query(0, ge=0), user: dict = Depends(current_user)):
    return ok(services.list_transactions(user["id"], status, txn_type, category, date_from,
                                         date_to, limit, offset))


@router.get("/transactions/{txn_id}")
def get_transaction(txn_id: int, user: dict = Depends(current_user)):
    return ok(services.get_transaction(user["id"], txn_id, is_admin=user["role"] == "admin"))


# ---------------------------------------------------------------- bills + reminders
@router.post("/bills")
def create_bill(body: BillIn, user: dict = Depends(current_user)):
    return ok(services.schedule_bill(user["id"], body.biller, body.amount, body.due_date, body.recurring), 201)


@router.get("/bills")
def get_bills(status: Optional[str] = None, user: dict = Depends(current_user)):
    return ok(services.list_bills(user["id"], status))


@router.get("/reminders")
def get_reminders(user: dict = Depends(current_user)):
    return ok(reminders.get_reminders(user["id"]))


@router.post("/reminders/{reminder_id}/done")
def reminder_done(reminder_id: int, user: dict = Depends(current_user)):
    return ok(services.mark_reminder(user["id"], reminder_id, "DONE"))


# ---------------------------------------------------------------- admin
@router.post("/admin/review/{txn_id}")
def admin_review(txn_id: int, body: ReviewIn, admin: dict = Depends(require_admin)):
    return ok(services.review_decision(admin["id"], txn_id, body.decision, body.note))


@router.post("/admin/reverse/{txn_id}")
def admin_reverse(txn_id: int, body: ReverseIn, admin: dict = Depends(require_admin)):
    return ok(services.reverse_transaction(admin["id"], txn_id, body.reason))


@router.get("/admin/audit")
def admin_audit(limit: int = Query(50, ge=1, le=500), admin: dict = Depends(require_admin)):
    return ok(audit.last_events(limit))


@router.get("/admin/audit/verify")
def admin_audit_verify(admin: dict = Depends(require_admin)):
    return ok(audit.verify_chain())