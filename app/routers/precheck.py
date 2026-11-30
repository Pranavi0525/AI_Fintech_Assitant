"""POST /payments/precheck: same body as /payments/transfer, no Idempotency-Key needed,
moves no money. Reuses the Phase 5 envelope, auth and error handling."""
from fastapi import APIRouter, Depends

from app.routers.payments import SimulatedRoute, TransferIn, current_user, ok
from src.phase5 import precheck

router = APIRouter(route_class=SimulatedRoute, tags=["phase5-simulated-payments"])


@router.post("/payments/precheck")
def payments_precheck(body: TransferIn, user: dict = Depends(current_user)):
    return ok(precheck.precheck_transfer(user["id"], body.beneficiary_id, body.amount, body.description))