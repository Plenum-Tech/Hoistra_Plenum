"""A decision on an invoice line is only the caller's company's to make (14 Dec 2026).

POST /api/contract-performance/invoices/{verification_id}/lines/decide took a verification id
and decided the line with no company check, so an id from another company decided its line.
It now asks access.assert_owned first, as /energy/anomalies/{id}/act does. The Value Ledger's
invoice lines now offer this decision, which is why it was looked at.
"""
from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from fastapi import HTTPException

from src.api.routes import contract_performance as routes

MINE, THEIRS = uuid4(), uuid4()


def _run(monkeypatch, vid, owned=None, decided=None):
    owned = [] if owned is None else owned
    decided = [] if decided is None else decided

    async def assert_owned(session, scope, table, row_id, *, action="read", id_column="id"):
        owned.append((table, str(row_id), action))
        if row_id == THEIRS:
            raise HTTPException(status_code=404, detail={"ok": False, "reason": "not_found"})

    async def decide(session, verification_id, *, line_id, decision, pm_notes=None):
        decided.append((str(verification_id), line_id, decision))
        return {"ok": True, "decision": decision}

    monkeypatch.setattr(routes.access, "assert_owned", assert_owned)
    monkeypatch.setattr(routes.invoice_svc, "decide_invoice_line", decide)
    body = routes.InvoiceLineDecisionRequest(line_id="L1", decision="challenge")
    out = asyncio.run(routes.decide_line(vid, body, session=object(), s=object()))
    return out, owned, decided


def test_deciding_your_own_line_is_checked_then_saved(monkeypatch):
    out, owned, decided = _run(monkeypatch, MINE)
    assert owned == [("invoice_verifications", str(MINE), "decide on")]
    assert decided == [(str(MINE), "L1", "challenge")]
    assert out["ok"] is True


def test_another_companys_line_is_not_found_and_nothing_is_decided(monkeypatch):
    decided: list = []
    with pytest.raises(HTTPException) as e:
        _run(monkeypatch, THEIRS, decided=decided)
    assert e.value.status_code == 404
    assert decided == []
