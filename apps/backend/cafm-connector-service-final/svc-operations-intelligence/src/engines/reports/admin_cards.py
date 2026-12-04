"""Every company's scheduled report cards, for the Super Admin console (1 Dec 2026).

A card re-asks the orchestrator on its own cadence whether or not anyone reads it, and each
refresh is a paid model run. One card set to every hour ran 21 times in a day and filled the
Sessions page with copies of the same question; only its owner could pause it, and the page
had no pause at all. The platform operator sees every card here with what it costs, and can
pause or remove it. Nothing else about the card - its question, its answers - is changed.

Cost comes from the traces: a refresh asks the orchestrator with session id
``report-<first 8 of the card id>-<epoch>`` (cards._ask_orchestrator), and Hoist Traces records
each turn's model cost under that id.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ...models.reports import ReportCard
from .cards import DAYS

#: How far back runs and cost are counted.
WINDOW_DAYS = 30
_SESSION_PREFIX = "report-"


def runs_per_day(refresh: Any) -> float:
    """How many refreshes a cadence asks for in a day, on average."""
    r = refresh if isinstance(refresh, dict) else {}
    try:
        if r.get("every_minutes"):
            return 1440.0 / max(1, int(r["every_minutes"]))
        if r.get("daily_at"):
            return 1.0
        if isinstance(r.get("days"), list):
            return len({int(d) for d in r["days"]}) / 7.0
        if r.get("monthly_day"):
            return 1.0 / 30.0
    except (TypeError, ValueError):
        return 0.0
    return 0.0


def refresh_label(refresh: Any) -> str:
    """The cadence as a person says it: "Every 1 hr", "Daily at 02:00", "Mon, Thu at 14:00"."""
    r = refresh if isinstance(refresh, dict) else {}
    try:
        if r.get("every_minutes"):
            n = int(r["every_minutes"])
            if n % 1440 == 0:
                return "Every day" if n == 1440 else f"Every {n // 1440} days"
            if n % 60 == 0:
                return f"Every {n // 60} hr"
            return f"Every {n} min"
        if r.get("daily_at"):
            return f"Daily at {r['daily_at']}"
        if isinstance(r.get("days"), list):
            days = ", ".join(DAYS[int(d)] for d in sorted({int(d) for d in r["days"]}) if 0 <= int(d) <= 6)
            return f"{days or 'No days'} at {r.get('time') or '14:00'}"
        if r.get("monthly_day"):
            return f"Monthly on day {int(r['monthly_day'])} at {r.get('time') or '06:00'}"
    except (TypeError, ValueError, IndexError):
        pass
    return "Not set"


async def _trace_costs(session: AsyncSession) -> dict[str, dict[str, Any]] | None:
    """Runs and model cost per card over the window, keyed by the card id's first 8 characters.
    None when the trace table is not in this database (the cost columns then read "—")."""
    present = (await session.execute(text(
        "SELECT to_regclass('plenum_cafm.agent_trace_turns') IS NOT NULL"))).scalar()
    if not present:
        return None
    rows = (await session.execute(text(f"""
        SELECT substring(session_id FROM {len(_SESSION_PREFIX) + 1} FOR 8) AS k,
               count(*) AS runs, coalesce(sum(cost_usd), 0) AS cost,
               count(cost_usd) AS costed, max(started_at) AS last_at
          FROM plenum_cafm.agent_trace_turns
         WHERE session_id LIKE :prefix
           AND started_at >= now() - make_interval(days => :days)
         GROUP BY 1"""), {"prefix": _SESSION_PREFIX + "%", "days": WINDOW_DAYS})).mappings().all()
    return {r["k"]: dict(r) for r in rows}


def _iso(v: Any) -> str | None:
    return v.isoformat() if v is not None else None


async def list_all_cards(session: AsyncSession, *, include_removed: bool = False) -> dict[str, Any]:
    """Every card on the platform, newest-costing first, with what it has cost and will cost."""
    where = "" if include_removed else "WHERE c.removed_at IS NULL"
    rows = (await session.execute(text(f"""
        SELECT c.id, c.name, c.prompt, c.organization_id, o.name AS organization_name,
               c.owner_user_id, u.email AS owner_email, r.name AS report_name,
               c.refresh, c.timezone, c.enabled, c.status, c.source_page,
               c.last_run_at, c.next_run_at, c.last_error, c.created_at, c.removed_at
          FROM plenum_cafm.report_cards c
          LEFT JOIN plenum_cafm.organizations o ON o.id = c.organization_id
          LEFT JOIN plenum_cafm.users u ON u.id = c.owner_user_id
          LEFT JOIN plenum_cafm.reports r ON r.id = c.report_id
          {where}
         ORDER BY c.created_at DESC"""))).mappings().all()
    costs = await _trace_costs(session)
    cards: list[dict[str, Any]] = []
    for c in rows:
        cid = str(c["id"])
        t = (costs or {}).get(cid[:8]) or {}
        runs = int(t.get("runs") or 0)
        cost = float(t.get("cost") or 0) if costs is not None else None
        avg = (cost / int(t["costed"])) if cost is not None and t.get("costed") else None
        active = bool(c["enabled"]) and c["removed_at"] is None
        per_day = runs_per_day(c["refresh"])
        cards.append({
            "id": cid, "name": c["name"], "prompt": c["prompt"],
            "organization_id": str(c["organization_id"]) if c["organization_id"] else None,
            "organization_name": c["organization_name"],
            "owner_user_id": str(c["owner_user_id"]) if c["owner_user_id"] else None,
            "owner_email": c["owner_email"], "report_name": c["report_name"],
            "refresh": c["refresh"], "refresh_label": refresh_label(c["refresh"]),
            "timezone": c["timezone"], "runs_per_day": round(per_day, 3),
            "enabled": bool(c["enabled"]), "status": c["status"],
            "removed": c["removed_at"] is not None, "source_page": c["source_page"],
            "last_run_at": _iso(c["last_run_at"]), "next_run_at": _iso(c["next_run_at"]) if active else None,
            "last_error": c["last_error"], "created_at": _iso(c["created_at"]),
            "removed_at": _iso(c["removed_at"]),
            "runs_30d": runs if costs is not None else None,
            "cost_30d_usd": round(cost, 4) if cost is not None else None,
            "avg_cost_per_run_usd": round(avg, 4) if avg is not None else None,
            # What it will spend in 30 days at its cadence, at what its runs have cost on
            # average. Unknown until it has a costed run; nothing while paused or removed.
            "projected_30d_usd": (round(avg * per_day * 30, 2) if avg is not None else None) if active else 0.0,
        })
    active_cards = [c for c in cards if c["enabled"] and not c["removed"]]
    return {
        "ok": True, "window_days": WINDOW_DAYS, "costs_read": costs is not None,
        "cards": cards,
        "totals": {
            "cards": len(cards), "active": len(active_cards),
            "paused": sum(1 for c in cards if not c["enabled"] and not c["removed"]),
            "runs_per_day": round(sum(c["runs_per_day"] for c in active_cards), 2),
            "cost_30d_usd": round(sum(c["cost_30d_usd"] or 0 for c in cards), 2) if costs is not None else None,
            "projected_30d_usd": round(sum(c["projected_30d_usd"] or 0 for c in active_cards), 2),
        },
    }


async def get_any_card(session: AsyncSession, card_id: UUID) -> ReportCard | None:
    """One card whoever owns it - the operator's read, never offered to a company user."""
    return (await session.execute(select(ReportCard).where(ReportCard.id == card_id))).scalar_one_or_none()
