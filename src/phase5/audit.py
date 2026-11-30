"""Append-only, hash-chained audit log (SHA-256 of the previous row inside each row)."""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json

from . import config, db

GENESIS = "0" * 64
_SENSITIVE = ("password", "token", "secret", "fernet", "jwt", "authorization",
              "account_number", "api_key", "private_key")


def _clean(obj):
    """Redact anything that looks like a credential before it is written."""
    if isinstance(obj, dict):
        return {k: ("[REDACTED]" if any(s in str(k).lower() for s in _SENSITIVE) else _clean(v))
                for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    return obj


def compute_hash(prev_hash, ts, actor, action, entity, details_json) -> str:
    raw = "|".join([prev_hash, ts, actor, action, entity, details_json])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _append(conn, actor, action, entity, details) -> int:
    ts = db.utcnow()
    details_json = json.dumps(_clean(details or {}), sort_keys=True,
                              separators=(",", ":"), default=str)
    last = conn.execute("SELECT row_hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
    prev_hash = last["row_hash"] if last else GENESIS
    row_hash = compute_hash(prev_hash, ts, actor, action, entity, details_json)
    cur = conn.execute(
        "INSERT INTO audit_log(ts, actor, action, entity, details, prev_hash, row_hash) "
        "VALUES (?,?,?,?,?,?,?)",
        (ts, actor, action, entity, details_json, prev_hash, row_hash))
    return cur.lastrowid


def log_event(actor, action, entity, details=None, conn=None) -> int:
    """Write one chained row. Joins the caller's transaction if one is open."""
    own = conn is None
    if own:
        conn = db.connect()
    try:
        if conn.in_transaction:
            return _append(conn, str(actor), action, entity, details)
        with db.transaction(conn):
            return _append(conn, str(actor), action, entity, details)
    finally:
        if own:
            conn.close()


def verify_chain(conn=None) -> dict:
    """Walk the chain; report the first broken row (if any)."""
    own = conn is None
    if own:
        conn = db.connect()
    try:
        rows = conn.execute("SELECT * FROM audit_log ORDER BY id").fetchall()
    finally:
        if own:
            conn.close()
    expected_prev = GENESIS
    for n, r in enumerate(rows, start=1):
        if r["prev_hash"] != expected_prev:
            return {"ok": False, "checked": n, "first_broken_id": r["id"],
                    "reason": "prev_hash does not match the previous row"}
        calc = compute_hash(r["prev_hash"], r["ts"], r["actor"], r["action"],
                            r["entity"], r["details"])
        if not hmac.compare_digest(calc, r["row_hash"]):
            return {"ok": False, "checked": n, "first_broken_id": r["id"],
                    "reason": "row content does not match its stored hash"}
        expected_prev = r["row_hash"]
    return {"ok": True, "checked": len(rows), "first_broken_id": None, "reason": None}


def last_events(n=20, conn=None) -> list:
    own = conn is None
    if own:
        conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT id, ts, actor, action, entity, details, row_hash FROM audit_log "
            "ORDER BY id DESC LIMIT ?", (int(n),)).fetchall()
    finally:
        if own:
            conn.close()
    out = []
    for r in reversed(rows):
        d = dict(r)
        try:
            d["details"] = json.loads(d["details"])
        except ValueError:
            pass
        out.append(d)
    return out


def main():
    ap = argparse.ArgumentParser(description="Print the last N SIMULATED audit events")
    ap.add_argument("--last", type=int, default=20)
    ap.add_argument("--verify", action="store_true", help="also verify the hash chain")
    args = ap.parse_args()
    print(config.DISCLAIMER)
    for e in last_events(args.last):
        det = json.dumps(e["details"], sort_keys=True)
        print(f"#{e['id']:<4} {e['ts']}  {e['actor']:<14} {e['action']:<28} {e['entity']:<14} {det[:90]}")
    if args.verify:
        print("chain:", verify_chain())


if __name__ == "__main__":
    main()