"""Tiny SQLite store for the gateway: saved risk band, manual entries and budget limits per user.

Holds no passwords or tokens. The key is the numeric user id taken from a token that the payments
module has just validated (see orchestrator.identify)."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conn()) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS risk_profiles ("
                "user_id INTEGER PRIMARY KEY, band TEXT NOT NULL, score REAL, saved_at TEXT NOT NULL)")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS manual_entries ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, entry_date TEXT NOT NULL, "
                "kind TEXT NOT NULL CHECK (kind IN ('debit','credit')), amount_paise INTEGER NOT NULL CHECK (amount_paise > 0), "
                "description TEXT NOT NULL, category TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
            conn.execute("CREATE INDEX IF NOT EXISTS ix_entries_user_date ON manual_entries(user_id, entry_date)")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS budget_limits ("
                "user_id INTEGER NOT NULL, category TEXT NOT NULL, limit_paise INTEGER NOT NULL CHECK (limit_paise > 0), "
                "updated_at TEXT NOT NULL, PRIMARY KEY (user_id, category))")

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=5)
        conn.row_factory = sqlite3.Row
        return conn

    def get_band(self, user_id: int) -> dict | None:
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT band, score, saved_at FROM risk_profiles WHERE user_id=?",
                               (int(user_id),)).fetchone()
        return dict(row) if row else None

    def save_band(self, user_id: int, band: str, score: float | None = None) -> dict:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with closing(self._conn()) as conn, conn:
            conn.execute(
                "INSERT INTO risk_profiles(user_id, band, score, saved_at) VALUES (?,?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET band=excluded.band, score=excluded.score, "
                "saved_at=excluded.saved_at", (int(user_id), str(band), score, now))
        return {"band": band, "score": score, "saved_at": now}

    # ------------------------------------------------------------ manual entries (always scoped by user_id)
    @staticmethod
    def _entry(row) -> dict:
        d = dict(row)
        d["amount"] = f"{d.pop('amount_paise') / 100:.2f}"
        return d

    def add_entry(self, user_id: int, entry_date: str, kind: str, amount_paise: int, description: str,
                  category: str | None) -> dict:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with closing(self._conn()) as conn, conn:
            cur = conn.execute(
                "INSERT INTO manual_entries(user_id, entry_date, kind, amount_paise, description, category, "
                "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (int(user_id), entry_date, kind, int(amount_paise), description, category, now, now))
            row = conn.execute("SELECT * FROM manual_entries WHERE id=?", (cur.lastrowid,)).fetchone()
        return self._entry(row)

    def get_entry(self, user_id: int, entry_id: int) -> dict | None:
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT * FROM manual_entries WHERE id=? AND user_id=?",
                               (int(entry_id), int(user_id))).fetchone()
        return self._entry(row) if row else None

    def update_entry(self, user_id: int, entry_id: int, entry_date: str, kind: str, amount_paise: int,
                     description: str, category: str | None) -> dict | None:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with closing(self._conn()) as conn, conn:
            cur = conn.execute(
                "UPDATE manual_entries SET entry_date=?, kind=?, amount_paise=?, description=?, category=?, "
                "updated_at=? WHERE id=? AND user_id=?",
                (entry_date, kind, int(amount_paise), description, category, now, int(entry_id), int(user_id)))
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM manual_entries WHERE id=?", (int(entry_id),)).fetchone()
        return self._entry(row)

    def delete_entry(self, user_id: int, entry_id: int) -> bool:
        with closing(self._conn()) as conn, conn:
            cur = conn.execute("DELETE FROM manual_entries WHERE id=? AND user_id=?", (int(entry_id), int(user_id)))
        return cur.rowcount > 0

    def list_entries(self, user_id: int, month: str | None = None, year: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM manual_entries WHERE user_id=?", [int(user_id)]
        if month:
            sql += " AND substr(entry_date,1,7)=?"; args.append(month)
        elif year:
            sql += " AND substr(entry_date,1,4)=?"; args.append(year)
        sql += " ORDER BY entry_date DESC, id DESC LIMIT 2000"
        with closing(self._conn()) as conn:
            rows = conn.execute(sql, args).fetchall()
        return [self._entry(r) for r in rows]

    # ------------------------------------------------------------ budget limits (rupee amounts stored as paise)
    def get_limits(self, user_id: int) -> dict[str, float]:
        with closing(self._conn()) as conn:
            rows = conn.execute("SELECT category, limit_paise FROM budget_limits WHERE user_id=?",
                                (int(user_id),)).fetchall()
        return {r["category"]: r["limit_paise"] / 100 for r in rows}

    def replace_limits(self, user_id: int, limits_paise: dict[str, int]) -> dict[str, float]:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with closing(self._conn()) as conn, conn:
            conn.execute("DELETE FROM budget_limits WHERE user_id=?", (int(user_id),))
            conn.executemany("INSERT INTO budget_limits(user_id, category, limit_paise, updated_at) VALUES (?,?,?,?)",
                             [(int(user_id), c, int(v), now) for c, v in limits_paise.items()])
        return self.get_limits(user_id)
