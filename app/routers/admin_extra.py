"""GET /admin/transactions: admin-only list of every user's transactions."""
from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.routers.payments import SimulatedRoute, ok, require_admin
from src.phase5 import admin_list

router = APIRouter(route_class=SimulatedRoute, tags=["phase5-simulated-payments"])


@router.get("/admin/transactions")
def admin_transactions(status: Optional[str] = None, limit: int = Query(50, ge=1, le=100),
                       offset: int = Query(0, ge=0), admin: dict = Depends(require_admin)):
    return ok(admin_list.list_all_transactions(status, limit, offset))