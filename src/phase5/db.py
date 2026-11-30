"""SQLite schema and helpers for the SIMULATED bank. Money is integer paise."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS sim_meta (
    key TEXT PRIMARY KEY, value TEXT NOT NULL,
    simulated INTEGER NOT NULL DEFAULT 1 CHECK (simulated = 1)
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user','admin')),
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    simulated INTEGER NOT NULL DEFAULT 1 CHECK (simulated = 1)
);
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
    account_number TEXT NOT NULL UNIQUE,
    balance_paise INTEGER NOT NULL CHECK (balance_paise >= 0),
    currency TEXT NOT NULL DEFAULT 'INR',
    created_at TEXT NOT NULL,
    simulated INTEGER NOT NULL DEFAULT 1 CHECK (simulated = 1)
);
CREATE TABLE IF NOT EXISTS beneficiaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL,
    account_number_enc TEXT NOT NULL,
    account_masked TEXT NOT NULL,
    internal_account_id INTEGER REFERENCES accounts(id),
    created_at TEXT NOT NULL,
    simulated INTEGER NOT NULL DEFAULT 1 CHECK (simulated = 1)
);
CREATE TABLE IF NOT EXISTS bills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    biller TEXT NOT NULL,
    due_date TEXT NOT NULL,
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','PROCESSING','PAID')),
    recurring INTEGER NOT NULL DEFAULT 0,
    paid_txn_id INTEGER,
    created_at TEXT NOT NULL,
    simulated INTEGER NOT NULL DEFAULT 1 CHECK (simulated = 1)
);
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    from_account_id INTEGER NOT NULL REFERENCES accounts(id),
    to_account_id INTEGER REFERENCES accounts(id),
    beneficiary_id INTEGER REFERENCES beneficiaries(id),
    bill_id INTEGER REFERENCES bills(id),
    to_label TEXT NOT NULL,
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    type TEXT NOT NULL CHECK (type IN ('TRANSFER','BILL_PAYMENT')),
    status TEXT NOT NULL CHECK (status IN ('COMPLETED','BLOCKED','PENDING_REVIEW','FAILED','REVERSED')),
    category TEXT,
    fraud_score REAL,
    fraud_decision TEXT,
    fraud_reasons TEXT,
    note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    simulated INTEGER NOT NULL DEFAULT 1 CHECK (simulated = 1),
    UNIQUE (user_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_txn_user_created ON transactions(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_txn_status ON transactions(status);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    bill_id INTEGER NOT NULL REFERENCES bills(id),
    remind_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','DONE')),
    created_at TEXT NOT NULL,
    simulated INTEGER NOT NULL DEFAULT 1 CHECK (simulated = 1)
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    entity TEXT NOT NULL,
    details TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    row_hash TEXT NOT NULL,
    simulated INTEGER NOT NULL DEFAULT 1 CHECK (simulated = 1)
);
CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
"""

# No sessions/refresh table: auth is a stateless short-lived JWT (no refresh tokens).
_READY: set = set()


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(path=None) -> sqlite3.Connection:
    """New connection (autocommit mode; use transaction() for atomic blocks)."""
    p = Path(path or config.DB_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    key = str(p.resolve())
    if key not in _READY:
        conn.executescript(SCHEMA)
        conn.execute("INSERT OR IGNORE INTO sim_meta(key, value) VALUES ('notice', ?)",
                     (config.DISCLAIMER,))
        _READY.add(key)
    return conn


def init_db(path=None) -> Path:
    conn = connect(path)
    conn.close()
    return Path(path or config.DB_PATH)


@contextmanager
def session(path=None):
    conn = connect(path)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection):
    """BEGIN IMMEDIATE ... COMMIT, ROLLBACK on any exception (debit+credit are atomic)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def to_paise(value) -> int:
    """Validate a rupee amount (positive, max 2 decimals) and return integer paise."""
    if value is None or isinstance(value, bool):
        raise ValueError("amount must be a number")
    try:
        d = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("amount must be a number")
    if not d.is_finite():
        raise ValueError("amount must be a finite number")
    if d <= 0:
        raise ValueError("amount must be positive")
    if d > config.MAX_AMOUNT_RUPEES:
        raise ValueError("amount is too large")
    if d != d.quantize(Decimal("0.01")):
        raise ValueError("amount can have at most 2 decimal places")
    return int(d * 100)


def fmt_amount(paise: int) -> str:
    return f"{paise // 100}.{paise % 100:02d}"


def fmt_inr(paise: int) -> str:
    return f"INR {paise // 100:,}.{paise % 100:02d}"