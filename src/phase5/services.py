"""Business logic for the SIMULATED bank. Fraud check runs BEFORE money moves.
Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system."""
from __future__ import annotations

import calendar
import hashlib
import json
import re
import secrets
import sqlite3
from datetime import date, datetime, timedelta, timezone

from . import audit, categorize_hook, config, db, fraud_hook, security

STATUSES = ("COMPLETED", "BLOCKED", "PENDING_REVIEW", "FAILED", "REVERSED")
TYPES = ("TRANSFER", "BILL_PAYMENT")
_USERNAME_RE = re.compile(r"^[a-z0-9_]{3,32}$")
_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{8,80}$")
_ACCT_RE = re.compile(r"^[A-Za-z0-9]{6,20}$")


class ServiceError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message, self.status = message, status


# ------------------------------------------------------------------ helpers
def _amount_to_paise(amount) -> int:
    try:
        return db.to_paise(amount)
    except ValueError as exc:
        raise ServiceError(str(exc), 422)


def _username(conn, user_id) -> str:
    row = conn.execute("SELECT username FROM users WHERE id=?", (user_id,)).fetchone()
    return row["username"] if row else f"user:{user_id}"


def _account_of(conn, user_id):
    row = conn.execute("SELECT * FROM accounts WHERE user_id=?", (user_id,)).fetchone()
    if not row:
        raise ServiceError("account not found", 404)
    return row


def _require_admin(conn, user_id):
    row = conn.execute("SELECT id, username, role FROM users WHERE id=?", (user_id,)).fetchone()
    if not row or row["role"] != "admin":
        raise ServiceError("admin role required", 403)
    return row


def _new_account_number(conn) -> str:
    while True:
        num = "SIM0" + f"{secrets.randbelow(10 ** 10):010d}"
        if not conn.execute("SELECT 1 FROM accounts WHERE account_number=?", (num,)).fetchone():
            return num


def _txn_view(row, replay=False) -> dict:
    try:
        reasons = json.loads(row["fraud_reasons"]) if row["fraud_reasons"] else []
    except ValueError:
        reasons = []
    return {"id": row["id"], "user_id": row["user_id"], "type": row["type"], "status": row["status"],
            "amount": db.fmt_amount(row["amount_paise"]), "amount_paise": row["amount_paise"],
            "currency": config.CURRENCY, "to": row["to_label"], "category": row["category"],
            "fraud_score": row["fraud_score"], "fraud_decision": row["fraud_decision"],
            "fraud_reasons": reasons, "note": row["note"], "created_at": row["created_at"],
            "updated_at": row["updated_at"], "idempotent_replay": replay, "simulated": True}


def _bill_view(row) -> dict:
    return {"id": row["id"], "biller": row["biller"], "due_date": row["due_date"],
            "amount": db.fmt_amount(row["amount_paise"]), "amount_paise": row["amount_paise"],
            "status": row["status"], "recurring": bool(row["recurring"]),
            "paid_txn_id": row["paid_txn_id"], "simulated": True}


def _insert_txn(conn, **f) -> int:
    now = db.utcnow()
    f["created_at"] = now
    f["updated_at"] = now
    cols = ",".join(f)
    marks = ",".join(f":{k}" for k in f)
    return conn.execute(f"INSERT INTO transactions ({cols}) VALUES ({marks})", f).lastrowid


def _debit(conn, account_id, paise) -> None:
    cur = conn.execute("UPDATE accounts SET balance_paise = balance_paise - ? "
                       "WHERE id=? AND balance_paise >= ?", (paise, account_id, paise))
    if cur.rowcount != 1:
        raise ServiceError("insufficient funds", 409)


def _credit(conn, account_id, paise) -> None:
    conn.execute("UPDATE accounts SET balance_paise = balance_paise + ? WHERE id=?",
                 (paise, account_id))


def _add_month(d: date) -> date:
    y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _create_reminder(conn, user_id, bill_id, due: date) -> None:
    remind_on = due - timedelta(days=config.DEFAULT_REMIND_DAYS_BEFORE)
    conn.execute("INSERT INTO reminders(user_id, bill_id, remind_on, status, created_at) "
                 "VALUES (?,?,?,'OPEN',?)", (user_id, bill_id, remind_on.isoformat(), db.utcnow()))


# ------------------------------------------------------------------ users
def register(username, password, full_name, role="user", opening_balance_paise=None,
             account_number=None) -> dict:
    uname = (username or "").strip().lower()
    if not _USERNAME_RE.match(uname):
        raise ServiceError("username must be 3-32 chars of a-z, 0-9 or underscore", 422)
    if role not in ("user", "admin"):
        raise ServiceError("invalid role", 422)
    problem = security.password_problem(password)
    if problem:
        raise ServiceError(problem, 422)
    name = (full_name or "").strip()
    if not 1 <= len(name) <= 80:
        raise ServiceError("full_name must be 1-80 characters", 422)
    opening = config.OPENING_BALANCE_PAISE if opening_balance_paise is None else int(opening_balance_paise)
    if opening < 0:
        raise ServiceError("opening balance cannot be negative", 422)
    pw_hash = security.hash_password(password)  # slow on purpose; done outside the DB lock
    with db.session() as conn:
        try:
            with db.transaction(conn):
                uid = conn.execute(
                    "INSERT INTO users(username, full_name, password_hash, role, created_at) "
                    "VALUES (?,?,?,?,?)", (uname, name, pw_hash, role, db.utcnow())).lastrowid
                number = account_number or _new_account_number(conn)
                conn.execute("INSERT INTO accounts(user_id, account_number, balance_paise, currency, "
                             "created_at) VALUES (?,?,?,?,?)",
                             (uid, number, opening, config.CURRENCY, db.utcnow()))
                audit.log_event(uname, "USER_REGISTERED", f"user:{uid}",
                                {"role": role, "opening_balance_paise": opening, "simulated": True},
                                conn=conn)
        except sqlite3.IntegrityError:
            raise ServiceError("username already exists", 409)
    return {"id": uid, "username": uname, "full_name": name, "role": role, "simulated": True}


def login(username, password) -> dict:
    uname = (username or "").strip().lower()
    password = password if isinstance(password, str) and len(password) <= 128 else ""
    with db.session() as conn:
        user = conn.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone()
        if user is None:
            security.verify_password(password, security.dummy_hash())  # equalise timing
            audit.log_event(uname[:32] or "unknown", "LOGIN_FAILED", "user:unknown",
                            {"reason": "unknown user"}, conn=conn)
            raise ServiceError("invalid username or password", 401)
        remaining = security.lock_seconds_remaining(user)
        if remaining > 0:
            audit.log_event(uname, "LOGIN_REJECTED_LOCKED", f"user:{user['id']}",
                            {"seconds_remaining": remaining}, conn=conn)
            raise ServiceError(f"account temporarily locked; try again in {remaining} seconds", 423)
        if not security.verify_password(password, user["password_hash"]):
            locked = security.record_failed_login(conn, user["id"])
            audit.log_event(uname, "LOGIN_FAILED", f"user:{user['id']}",
                            {"reason": "bad password", "locked_now": locked}, conn=conn)
            if locked:
                raise ServiceError("too many failed attempts; account temporarily locked", 423)
            raise ServiceError("invalid username or password", 401)
        security.clear_failed_logins(conn, user["id"])
        token = security.create_access_token(user["id"], user["username"], user["role"])
        audit.log_event(uname, "LOGIN_SUCCESS", f"user:{user['id']}", {}, conn=conn)
        return {"access_token": token, "token_type": "bearer",
                "expires_in": config.JWT_EXPIRY_MINUTES * 60,
                "user": {"id": user["id"], "username": user["username"], "role": user["role"]}}


def get_account(user_id) -> dict:
    with db.session() as conn:
        a = _account_of(conn, user_id)
        return {"account_number_masked": security.mask_account(a["account_number"]),
                "balance": db.fmt_amount(a["balance_paise"]), "balance_paise": a["balance_paise"],
                "currency": a["currency"], "simulated": True}


# ------------------------------------------------------------------ beneficiaries
def add_beneficiary(user_id, name, account_number) -> dict:
    name = (name or "").strip()
    number = (account_number or "").strip()
    if not 1 <= len(name) <= 60:
        raise ServiceError("name must be 1-60 characters", 422)
    if not _ACCT_RE.match(number):
        raise ServiceError("account_number must be 6-20 letters/digits (use SIMULATED demo values)", 422)
    try:
        enc = security.encrypt_field(number)
    except security.SecurityError as exc:
        raise ServiceError(str(exc), 503)
    masked = security.mask_account(number)
    with db.session() as conn:
        with db.transaction(conn):
            internal = conn.execute("SELECT id FROM accounts WHERE account_number=?",
                                    (number,)).fetchone()
            bid = conn.execute(
                "INSERT INTO beneficiaries(user_id, name, account_number_enc, account_masked, "
                "internal_account_id, created_at) VALUES (?,?,?,?,?,?)",
                (user_id, name, enc, masked, internal["id"] if internal else None,
                 db.utcnow())).lastrowid
            audit.log_event(_username(conn, user_id), "BENEFICIARY_ADDED", f"beneficiary:{bid}",
                            {"name": name, "account_masked": masked,
                             "internal": bool(internal)}, conn=conn)
    return {"id": bid, "name": name, "account_masked": masked, "simulated": True}


def list_beneficiaries(user_id) -> list:
    with db.session() as conn:
        rows = conn.execute("SELECT id, name, account_masked, internal_account_id FROM beneficiaries "
                            "WHERE user_id=? ORDER BY id", (user_id,)).fetchall()
    return [{"id": r["id"], "name": r["name"], "account_masked": r["account_masked"],
             "simulated": True} for r in rows]


# ------------------------------------------------------------------ payment core
def _validate_key(key) -> str:
    if not isinstance(key, str) or not _KEY_RE.match(key):
        raise ServiceError("Idempotency-Key must be 8-80 chars of letters, digits, . _ : -", 422)
    return key


def _req_hash(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def _find_idem(conn, user_id, key, req_hash):
    row = conn.execute("SELECT * FROM transactions WHERE user_id=? AND idempotency_key=?",
                       (user_id, key)).fetchone()
    if not row:
        return None
    if row["request_hash"] != req_hash:
        raise ServiceError("Idempotency-Key was already used with a different request", 409)
    return _txn_view(row, replay=True)


def _today_transfer_total(conn, account_id) -> int:
    start = datetime.now(timezone.utc).strftime("%Y-%m-%d") + "T00:00:00+00:00"
    return conn.execute(
        "SELECT COALESCE(SUM(amount_paise),0) FROM transactions WHERE from_account_id=? "
        "AND type='TRANSFER' AND status IN ('COMPLETED','PENDING_REVIEW') AND created_at >= ?",
        (account_id, start)).fetchone()[0]


def _precheck(conn, account_id, ptype, paise):
    if paise > config.PER_TXN_LIMIT_PAISE:
        return "per-transaction limit exceeded"
    if ptype == "TRANSFER" and (_today_transfer_total(conn, account_id) + paise
                                > config.DAILY_TRANSFER_LIMIT_PAISE):
        return "daily transfer limit exceeded"
    bal = conn.execute("SELECT balance_paise FROM accounts WHERE id=?", (account_id,)).fetchone()[0]
    if bal < paise:
        return "insufficient funds"
    return None


def _finalize_bill_paid(conn, bill_id, txn_id) -> None:
    bill = conn.execute("SELECT * FROM bills WHERE id=?", (bill_id,)).fetchone()
    conn.execute("UPDATE bills SET status='PAID', paid_txn_id=? WHERE id=?", (txn_id, bill_id))
    if bill["recurring"]:
        nxt = _add_month(date.fromisoformat(bill["due_date"]))
        new_id = conn.execute(
            "INSERT INTO bills(user_id, biller, due_date, amount_paise, status, recurring, created_at) "
            "VALUES (?,?,?,?, 'PENDING', 1, ?)",
            (bill["user_id"], bill["biller"], nxt.isoformat(), bill["amount_paise"],
             db.utcnow())).lastrowid
        _create_reminder(conn, bill["user_id"], new_id, nxt)


def _commit_payment(conn, user_id, acct, ptype, key, req_hash, paise, dest, status, note,
                    fraud, category, flags):
    actor = _username(conn, user_id)
    with db.transaction(conn):
        replay = _find_idem(conn, user_id, key, req_hash)
        if replay:
            return replay
        if status == "COMPLETED":  # state may have changed while the fraud call was in flight
            problem = _precheck(conn, acct["id"], ptype, paise)
            if problem:
                status, note = "FAILED", problem + " (re-checked at commit)"
        txn_id = _insert_txn(
            conn, user_id=user_id, idempotency_key=key, request_hash=req_hash,
            from_account_id=acct["id"], to_account_id=dest["account_id"],
            beneficiary_id=dest["beneficiary_id"], bill_id=dest["bill_id"], to_label=dest["label"],
            amount_paise=paise, type=ptype, status=status, category=category,
            fraud_score=fraud.score if fraud else None,
            fraud_decision=fraud.decision if fraud else "NOT_SCREENED",
            fraud_reasons=json.dumps(fraud.reasons) if fraud else "[]", note=note)
        if status == "COMPLETED":
            _debit(conn, acct["id"], paise)
            if dest["account_id"]:
                _credit(conn, dest["account_id"], paise)
        if dest["bill_id"]:
            if status == "COMPLETED":
                _finalize_bill_paid(conn, dest["bill_id"], txn_id)
            elif status == "PENDING_REVIEW":
                conn.execute("UPDATE bills SET status='PROCESSING' WHERE id=?", (dest["bill_id"],))
        if fraud and fraud.decision == "UNAVAILABLE":
            audit.log_event(actor, "FRAUD_SERVICE_UNAVAILABLE", f"txn:{txn_id}",
                            {"message": "fraud service unavailable", "error": fraud.error,
                             "outcome": "held for review (fail-safe)"}, conn=conn)
        audit.log_event(actor, f"TXN_{status}", f"txn:{txn_id}", {
            "type": ptype, "amount_paise": paise, "to": dest["label"], "note": note,
            "fraud_score": fraud.score if fraud else None,
            "fraud_decision": fraud.decision if fraud else "NOT_SCREENED",
            "fraud_source": fraud.source if fraud else None,
            "fraud_model": fraud.model if fraud else None, "fraud_flags": flags,
            "simulated": True}, conn=conn)
        row = conn.execute("SELECT * FROM transactions WHERE id=?", (txn_id,)).fetchone()
    return _txn_view(row)


def _execute_payment(user_id, ptype, key, req_hash, paise, prepare, description=None) -> dict:
    with db.session() as conn:
        replay = _find_idem(conn, user_id, key, req_hash)
        if replay:
            audit.log_event(_username(conn, user_id), "IDEMPOTENT_REPLAY", f"txn:{replay['id']}",
                            {"idempotency_key": key}, conn=conn)
            return replay
        acct = _account_of(conn, user_id)
        dest = prepare(conn, acct)
        problem = _precheck(conn, acct["id"], ptype, paise)
        if problem:  # rejected before any fraud call; nothing moves
            return _commit_payment(conn, user_id, acct, ptype, key, req_hash, paise, dest,
                                   "FAILED", problem, None, None, [])
        # FRAUD CHECK FIRST (no DB lock held during the HTTP call)
        payload, flags = fraud_hook.build_payload(ptype, paise, acct["id"], acct["balance_paise"],
                                                  dest["kind"], dest["name_dest"],
                                                  dest["dest_old_paise"])
        fraud = fraud_hook.check_fraud(payload)
        flags = flags + fraud.flags
        category = categorize_hook.categorize(description or dest["label"], paise)
        status = {"ALLOW": "COMPLETED", "REVIEW": "PENDING_REVIEW",
                  "BLOCK": "BLOCKED"}.get(fraud.decision, "PENDING_REVIEW")
        note = {"BLOCKED": "blocked by fraud check",
                "PENDING_REVIEW": ("held: fraud service unavailable" if fraud.decision == "UNAVAILABLE"
                                   else "held for admin review")}.get(status)
        return _commit_payment(conn, user_id, acct, ptype, key, req_hash, paise, dest,
                               status, note, fraud, category, flags)


def transfer(user_id, beneficiary_id, amount, idempotency_key, description=None) -> dict:
    key = _validate_key(idempotency_key)
    paise = _amount_to_paise(amount)
    req_hash = _req_hash("TRANSFER", beneficiary_id, paise)

    def prepare(conn, acct):
        ben = conn.execute("SELECT * FROM beneficiaries WHERE id=? AND user_id=?",
                           (beneficiary_id, user_id)).fetchone()
        if not ben:
            raise ServiceError("beneficiary not found", 404)
        if ben["internal_account_id"]:
            d = conn.execute("SELECT * FROM accounts WHERE id=?", (ben["internal_account_id"],)).fetchone()
            if d["id"] == acct["id"]:
                audit.log_event(_username(conn, user_id), "TRANSFER_REJECTED", f"user:{user_id}",
                                {"reason": "self-transfer"}, conn=conn)
                raise ServiceError("self-transfer is not allowed", 422)
            return {"kind": "internal", "label": ben["name"], "beneficiary_id": ben["id"],
                    "account_id": d["id"], "bill_id": None,
                    "name_dest": fraud_hook.customer_name(d["id"]), "dest_old_paise": d["balance_paise"]}
        return {"kind": "external", "label": ben["name"], "beneficiary_id": ben["id"],
                "account_id": None, "bill_id": None,
                "name_dest": fraud_hook.external_name(ben["id"]), "dest_old_paise": None}

    return _execute_payment(user_id, "TRANSFER", key, req_hash, paise, prepare, description)


def pay_bill(user_id, bill_id, idempotency_key) -> dict:
    key = _validate_key(idempotency_key)
    with db.session() as conn:
        bill = conn.execute("SELECT * FROM bills WHERE id=? AND user_id=?", (bill_id, user_id)).fetchone()
    if not bill:
        raise ServiceError("bill not found", 404)
    paise = bill["amount_paise"]
    req_hash = _req_hash("BILL_PAYMENT", bill_id, paise)

    def prepare(conn, acct):
        b = conn.execute("SELECT * FROM bills WHERE id=? AND user_id=?", (bill_id, user_id)).fetchone()
        if b["status"] != "PENDING":
            raise ServiceError(f"bill is already {b['status']}", 409)
        return {"kind": "merchant", "label": b["biller"], "beneficiary_id": None, "account_id": None,
                "bill_id": b["id"], "name_dest": fraud_hook.merchant_name(b["biller"]),
                "dest_old_paise": None}

    return _execute_payment(user_id, "BILL_PAYMENT", key, req_hash, paise, prepare, bill["biller"])


# ------------------------------------------------------------------ admin actions
def review_decision(admin_id, txn_id, decision, note=None) -> dict:
    decision = (decision or "").upper()
    if decision not in ("APPROVE", "REJECT"):
        raise ServiceError("decision must be APPROVE or REJECT", 422)
    with db.session() as conn:
        admin = _require_admin(conn, admin_id)
        with db.transaction(conn):
            t = conn.execute("SELECT * FROM transactions WHERE id=?", (txn_id,)).fetchone()
            if not t:
                raise ServiceError("transaction not found", 404)
            if t["status"] != "PENDING_REVIEW":
                raise ServiceError(f"transaction is {t['status']}, not PENDING_REVIEW", 409)
            if t["user_id"] == admin_id:
                raise ServiceError("admins cannot review their own transactions", 403)
            tail = f": {note}" if note else ""
            if decision == "APPROVE":
                try:
                    _debit(conn, t["from_account_id"], t["amount_paise"])
                    if t["to_account_id"]:
                        _credit(conn, t["to_account_id"], t["amount_paise"])
                    new_status, new_note = "COMPLETED", f"approved by {admin['username']}{tail}"
                except ServiceError:
                    new_status, new_note = "FAILED", "insufficient funds at approval time"
            else:
                new_status, new_note = "BLOCKED", f"rejected by {admin['username']}{tail}"
            conn.execute("UPDATE transactions SET status=?, note=?, updated_at=? WHERE id=?",
                         (new_status, new_note, db.utcnow(), txn_id))
            if t["bill_id"]:
                if new_status == "COMPLETED":
                    _finalize_bill_paid(conn, t["bill_id"], txn_id)
                else:
                    conn.execute("UPDATE bills SET status='PENDING' WHERE id=?", (t["bill_id"],))
            audit.log_event(admin["username"], f"TXN_REVIEW_{decision}", f"txn:{txn_id}",
                            {"result_status": new_status, "note": new_note}, conn=conn)
            row = conn.execute("SELECT * FROM transactions WHERE id=?", (txn_id,)).fetchone()
        return _txn_view(row)


def reverse_transaction(admin_id, txn_id, reason=None) -> dict:
    with db.session() as conn:
        admin = _require_admin(conn, admin_id)
        with db.transaction(conn):
            t = conn.execute("SELECT * FROM transactions WHERE id=?", (txn_id,)).fetchone()
            if not t:
                raise ServiceError("transaction not found", 404)
            if t["status"] != "COMPLETED":
                raise ServiceError("only COMPLETED transactions can be reversed", 409)
            if t["to_account_id"]:
                try:
                    _debit(conn, t["to_account_id"], t["amount_paise"])
                except ServiceError:
                    raise ServiceError("receiver has insufficient funds to reverse this transfer", 409)
            _credit(conn, t["from_account_id"], t["amount_paise"])
            conn.execute("UPDATE transactions SET status='REVERSED', note=?, updated_at=? WHERE id=?",
                         (f"reversed by {admin['username']}" + (f": {reason}" if reason else ""),
                          db.utcnow(), txn_id))
            if t["bill_id"]:
                conn.execute("UPDATE bills SET status='PENDING', paid_txn_id=NULL WHERE id=?",
                             (t["bill_id"],))
            audit.log_event(admin["username"], "TXN_REVERSED", f"txn:{txn_id}",
                            {"amount_paise": t["amount_paise"], "reason": reason}, conn=conn)
            row = conn.execute("SELECT * FROM transactions WHERE id=?", (txn_id,)).fetchone()
        return _txn_view(row)


# ------------------------------------------------------------------ queries
def list_transactions(user_id, status=None, txn_type=None, category=None, date_from=None,
                      date_to=None, limit=20, offset=0) -> dict:
    where, args = ["user_id=?"], [user_id]
    if status:
        if status.upper() not in STATUSES:
            raise ServiceError("unknown status filter", 422)
        where.append("status=?"); args.append(status.upper())
    if txn_type:
        if txn_type.upper() not in TYPES:
            raise ServiceError("unknown type filter", 422)
        where.append("type=?"); args.append(txn_type.upper())
    if category:
        where.append("category=?"); args.append(category)
    try:
        if date_from:
            where.append("created_at >= ?"); args.append(date.fromisoformat(date_from).isoformat() + "T00:00:00+00:00")
        if date_to:
            where.append("created_at <= ?"); args.append(date.fromisoformat(date_to).isoformat() + "T23:59:59+00:00")
    except ValueError:
        raise ServiceError("dates must be YYYY-MM-DD", 422)
    limit, offset = max(1, min(int(limit), 100)), max(0, int(offset))
    clause = " AND ".join(where)
    with db.session() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM transactions WHERE {clause}", args).fetchone()[0]
        rows = conn.execute(f"SELECT * FROM transactions WHERE {clause} ORDER BY created_at DESC, id DESC "
                            f"LIMIT ? OFFSET ?", args + [limit, offset]).fetchall()
    return {"items": [_txn_view(r) for r in rows], "total": total, "limit": limit, "offset": offset}


def get_transaction(user_id, txn_id, is_admin=False) -> dict:
    with db.session() as conn:
        row = conn.execute("SELECT * FROM transactions WHERE id=?", (txn_id,)).fetchone()
    if not row or (row["user_id"] != user_id and not is_admin):
        raise ServiceError("transaction not found", 404)
    return _txn_view(row)


# ------------------------------------------------------------------ bills and reminders
def schedule_bill(user_id, biller, amount, due_date, recurring=False) -> dict:
    name = (biller or "").strip()
    if not 1 <= len(name) <= 60:
        raise ServiceError("biller must be 1-60 characters", 422)
    paise = _amount_to_paise(amount)
    try:
        due = date.fromisoformat(due_date)
    except (TypeError, ValueError):
        raise ServiceError("due_date must be YYYY-MM-DD", 422)
    with db.session() as conn:
        with db.transaction(conn):
            bill_id = conn.execute(
                "INSERT INTO bills(user_id, biller, due_date, amount_paise, status, recurring, created_at) "
                "VALUES (?,?,?,?, 'PENDING', ?, ?)",
                (user_id, name, due.isoformat(), paise, 1 if recurring else 0, db.utcnow())).lastrowid
            _create_reminder(conn, user_id, bill_id, due)
            audit.log_event(_username(conn, user_id), "BILL_SCHEDULED", f"bill:{bill_id}",
                            {"biller": name, "amount_paise": paise, "due_date": due.isoformat(),
                             "recurring": bool(recurring)}, conn=conn)
        return _bill_view(conn.execute("SELECT * FROM bills WHERE id=?", (bill_id,)).fetchone())


def list_bills(user_id, status=None) -> list:
    q, args = "SELECT * FROM bills WHERE user_id=?", [user_id]
    if status:
        if status.upper() not in ("PENDING", "PROCESSING", "PAID"):
            raise ServiceError("unknown status filter", 422)
        q += " AND status=?"; args.append(status.upper())
    with db.session() as conn:
        return [_bill_view(r) for r in conn.execute(q + " ORDER BY due_date, id", args).fetchall()]


def mark_reminder(user_id, reminder_id, status="DONE") -> dict:
    status = (status or "").upper()
    if status not in ("OPEN", "DONE"):
        raise ServiceError("status must be OPEN or DONE", 422)
    with db.session() as conn:
        with db.transaction(conn):
            cur = conn.execute("UPDATE reminders SET status=? WHERE id=? AND user_id=?",
                               (status, reminder_id, user_id))
            if cur.rowcount != 1:
                raise ServiceError("reminder not found", 404)
            audit.log_event(_username(conn, user_id), "REMINDER_MARKED", f"reminder:{reminder_id}",
                            {"status": status}, conn=conn)
    return {"id": reminder_id, "status": status, "simulated": True}