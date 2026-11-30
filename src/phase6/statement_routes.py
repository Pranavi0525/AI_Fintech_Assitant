"""Gateway routes for bank-statement CSV import. Registered from app/gateway_main.py with one call.

POST /statements/preview  validates the CSV and returns counts, a sample, rejected rows and a summary. Saves NOTHING.
POST /statements/import   needs consent=true; re-validates the CSV on the server and saves only the accepted rows.

Imported rows become ordinary manual entries of the authenticated user (same table as /entries), so they merge into
/analyze-me automatically and can be edited or deleted like any manual entry. Re-uploading the same file imports
nothing (duplicates are matched against stored entries), which also makes a retry after a failure safe.

Simulated demo: no bank credentials are requested or stored, and nothing here talks to a bank.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from fastapi import Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import statement

log = logging.getLogger("gateway.statements")

PREVIEW_SAMPLE = 50
REJECT_DETAILS = 25
RETENTION_NOTE = ("Imported rows are stored as your own manual entries in this app's local gateway database, tied to "
                  "your account. You can edit or delete any of them at any time. No bank login is used.")


class StatementIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    csv_text: str = Field(..., max_length=1_300_000)
    mapping: Optional[dict[str, str]] = None
    consent: bool = False


def register(app, *, registry, store, identify: Callable, bearer: Callable, envelope: Callable[[Any], dict]) -> None:
    def run(body: StatementIn, existing: list, sample: int | None) -> dict:
        try:
            return statement.preview(body.csv_text, existing_entries=existing, mapping=body.mapping, sample=sample)
        except statement.StatementError as exc:
            raise HTTPException(422, str(exc))

    @app.post("/statements/preview")
    async def statements_preview(body: StatementIn, authorization: Optional[str] = Header(None)):
        uid = await identify(registry, bearer(authorization))
        result = run(body, store.list_entries(uid), PREVIEW_SAMPLE)
        return envelope({**result, "retention_note": RETENTION_NOTE})

    @app.post("/statements/import")
    async def statements_import(body: StatementIn, authorization: Optional[str] = Header(None)):
        uid = await identify(registry, bearer(authorization))
        if not body.consent:
            raise HTTPException(422, "consent is required: confirm that you want these rows stored in your account")
        result = run(body, store.list_entries(uid), None)       # the server re-validates; client rows are never trusted
        rows = result["accepted"]
        imported = 0
        try:
            for r in rows:
                store.add_entry(uid, r["entry_date"], r["kind"], r["amount_paise"], r["description"], None)
                imported += 1
        except Exception:                                       # noqa: BLE001 - report progress, never internals
            log.exception("statement import stopped after %s of %s rows", imported, len(rows))
            raise HTTPException(500, f"Import stopped after {imported} of {len(rows)} rows. Upload the same file again: "
                                     "rows already saved are recognised as duplicates, so nothing is saved twice.")
        return envelope({
            "imported": imported,
            "duplicates_skipped": result["counts"]["duplicates"],
            "rejected": result["counts"]["rejected"],
            "rejected_sample": result["rejected"][:REJECT_DETAILS],
            "summary": result["summary"],
            "retention_note": RETENTION_NOTE,
        })
