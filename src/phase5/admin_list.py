"""Read-only admin listing of ALL users' transactions (for the review queue).
Simulated payments for demonstration only."""
from __future__ import annotations

from . import db, services


def list_all_transactions(status=None, limit=50, offset=0) -> dict:
    where, args = [], []
    if status:
        if status.upper() not in services.STATUSES:
            raise services.ServiceError("unknown status filter", 422)
        where.append("t.status=?")
        args.append(status.upper())
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    limit, offset = max(1, min(int(limit), 100)), max(0, int(offset))
    with db.session() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM transactions t {clause}", args).fetchone()[0]
        rows = conn.execute(
            f"SELECT t.*, u.username AS username FROM transactions t "
            f"JOIN users u ON u.id = t.user_id {clause} "
            f"ORDER BY t.created_at DESC, t.id DESC LIMIT ? OFFSET ?", args + [limit, offset]).fetchall()
    items = []
    for r in rows:
        v = services._txn_view(r)
        v["username"] = r["username"]
        items.append(v)
    return {"items": items, "total": total, "limit": limit, "offset": offset}