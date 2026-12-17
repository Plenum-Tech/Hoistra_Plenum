"""Three maintenance reads the records always held but no tool could answer (4 Dec 2026).

A property tester asked, among 78 stakeholder questions, for work-order completion times, the planned
maintenance schedule (done vs pending), whether inefficient equipment had missed its planned visits,
and which warranties had expired. Her six buildings hold 2,075 completed work orders with completion
times and 1,575 planned visits; the answers still said "not available", because the only tools were
row listings (capped) and a document search. Each read here is one scoped aggregate:

    read_turnaround    completion time (average, median, 90th percentile) overall, by work-order type,
                       by equipment category and by building; each group's share of all and of open
                       work orders; completions per day over the last 30 days that have data
    read_ppm_schedule  planned visits by status (completed, pending, overdue, missed, deferred) overall,
                       by building and by month; what is due next; what was missed; and the assets with
                       an energy anomaly set against their missed, deferred or late visits
    read_warranties    how many assets carry a warranty date, which have expired (by month) and which
                       expire within a year - and, when none carry one, says exactly that

Scoped to the caller's company and buildings like every other read; columns are probed, not assumed
(hoistra_test and plenum_agent disagree on the work-order shape). Reads only, each section in its
own savepoint, so one unreadable section never empties the rest.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.logging import get_logger
from .value_ledger import _grab, _grab_rows, _num, _wo_type_column
from .value_savings import _DONE, _bscope

log = get_logger(__name__)

#: Completion-time questions look back a year by default.
DEFAULT_DAYS = 365
#: The per-day completion series: the last N days that hold any completion, not the last N calendar
#: days - an imported register that ends last week would otherwise read as "nothing completed".
DAILY_DAYS = 30
#: How far ahead "due next" looks, and how far a warranty counts as expiring soon.
DUE_AHEAD_DAYS = 30
EXPIRING_DAYS = 365
LIMIT = 40

_COMPLETED = "('completed','complete','done','closed')"
_MISSED = "('missed','overdue','not done','skipped')"
_DEFERRED = "('deferred','postponed','rescheduled')"


async def _columns(session: AsyncSession, table: str) -> set[str]:
    try:
        async with session.begin_nested():
            rows = (await session.execute(text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'plenum_cafm' AND table_name = :t"), {"t": table})).scalars().all()
        return {str(r) for r in rows}
    except Exception:  # noqa: BLE001
        return set()


def _first(cols: set[str], *names: str) -> list[str]:
    return [n for n in names if n in cols]


def _hours(v: Any) -> float | None:
    f = _num(v)
    return round(f, 1) if f is not None else None


def _pct(part: int, whole: int) -> float | None:
    return round(100.0 * part / whole, 1) if whole else None


# ── work-order turnaround ─────────────────────────────────────────────────────────────────

async def read_turnaround(session: AsyncSession, *, organization_id: UUID | None,
                          building_ids: tuple[UUID, ...] | None = None, building_id: UUID | None = None,
                          period_from: date | None = None, period_to: date | None = None,
                          today: date | None = None) -> dict[str, Any]:
    t = today or date.today()
    start = period_from or (t - timedelta(days=DEFAULT_DAYS))
    end = period_to or (t + timedelta(days=1))
    org = str(organization_id) if organization_id else None
    scope_ids = (building_id,) if building_id is not None else building_ids
    w_scope, w_p = _bscope(scope_ids, "w.building_id")
    cols = await _columns(session, "work_orders")
    # When the job was raised: the reported time where the register has one. created_at is when the
    # row reached Hoistra - an import stamps every row with the import's own day.
    raised = _first(cols, "reported_at", "raised_at", "created_at")
    done = _first(cols, "completed_at", "closed_at")
    out: dict[str, Any] = {
        "ok": True, "as_of": t.isoformat(), "period_from": start.isoformat(),
        "period_to": (end - timedelta(days=1)).isoformat(), "building_scoped": scope_ids is not None,
        "measured_from": raised[0] if raised else None, "measured_to": done[0] if done else None}
    if not raised or not done:
        out["ok"] = False
        out["error"] = "The work-order register has no raised or completed time to measure from."
        return out
    r_expr = f"coalesce({', '.join('w.' + c for c in raised)})"
    d_expr = f"coalesce({', '.join('w.' + c for c in done)})"
    hrs = f"extract(epoch from ({d_expr} - {r_expr})) / 3600.0"
    type_col = await _wo_type_column(session)
    type_expr = f"nullif(trim(w.{type_col}), '')" if type_col else "NULL"
    cat_expr = ("coalesce(nullif(trim(w.asset_category), ''), nullif(trim(a.category), ''), ac.name)"
                if "asset_category" in cols else "coalesce(nullif(trim(a.category), ''), ac.name)")
    org_w = " AND w.organization_id::text = :o" if org else ""
    base = {"o": org, "a": start, "b": end, **w_p}
    frm = f"""FROM plenum_cafm.work_orders w
              LEFT JOIN plenum_cafm.assets a ON a.id::text = w.asset_id::text
              LEFT JOIN plenum_cafm.asset_categories ac ON ac.id = a.category_id
              LEFT JOIN plenum_cafm.buildings b ON b.building_id::text = w.building_id::text
             WHERE {r_expr} >= :a AND {r_expr} < :b{org_w}{w_scope}"""
    is_open = f"lower(coalesce(w.status, '')) NOT IN {_DONE}"
    ok_time = f"{d_expr} IS NOT NULL AND {d_expr} >= {r_expr}"
    # Jobs that name no building are the company's, so they are counted, but no per-building report
    # can show them. On 15 Dec 2026 the chat spent a turn reconciling this total (10,370, 2,075 open)
    # with the per-building reports (7,813, 136 open): 3,606 imported jobs had no building.
    no_bld = "count(*) FILTER (WHERE w.building_id IS NULL)" if "building_id" in cols else "0"
    agg = f"""count(*) AS total,
              {no_bld} AS no_bld,
              count(*) FILTER (WHERE {is_open} AND {'w.building_id IS NULL' if 'building_id' in cols else 'FALSE'}) AS no_bld_open,
              count(*) FILTER (WHERE {is_open}) AS open,
              count(*) FILTER (WHERE {ok_time}) AS completed,
              avg({hrs}) FILTER (WHERE {ok_time}) AS avg_h,
              percentile_cont(0.5) WITHIN GROUP (ORDER BY {hrs}) FILTER (WHERE {ok_time}) AS median_h,
              percentile_cont(0.9) WITHIN GROUP (ORDER BY {hrs}) FILTER (WHERE {ok_time}) AS p90_h"""

    tot = await _grab(session, f"SELECT {agg} {frm}", base)
    if "error" in tot:
        return {**out, "ok": False, "error": tot["error"]}
    total, open_n = int(tot["total"] or 0), int(tot["open"] or 0)
    out["totals"] = {"work_orders": total, "open": open_n, "completed_with_time": int(tot["completed"] or 0),
                     "avg_completion_hours": _hours(tot["avg_h"]), "median_completion_hours": _hours(tot["median_h"]),
                     "p90_completion_hours": _hours(tot["p90_h"])}
    without = int(tot.get("no_bld") or 0)
    if without:
        out["totals"]["without_a_building"] = without
        out["totals"]["open_without_a_building"] = int(tot.get("no_bld_open") or 0)

    async def grouped(expr: str, key: str) -> list[dict[str, Any]] | dict[str, Any]:
        rows = await _grab_rows(session, f"SELECT {expr} AS g, {agg} {frm} GROUP BY 1 ORDER BY count(*) DESC LIMIT {LIMIT}", base)
        if isinstance(rows, dict):
            return rows
        return [{key: r["g"] or "Not recorded", "work_orders": int(r["total"]), "share_of_all_pct": _pct(int(r["total"]), total),
                 "open": int(r["open"]), "share_of_open_pct": _pct(int(r["open"]), open_n),
                 "completed_with_time": int(r["completed"]), "avg_completion_hours": _hours(r["avg_h"]),
                 "median_completion_hours": _hours(r["median_h"])} for r in rows]

    out["by_type"] = await grouped(type_expr, "type")
    out["by_equipment_category"] = await grouped(cat_expr, "category")
    out["by_building"] = await grouped("coalesce(b.name, w.building_code)", "building")

    # Completions per day: the last DAILY_DAYS days that hold a completion inside the period.
    rows = await _grab_rows(session, f"""
        SELECT d, n FROM (
          SELECT ({d_expr})::date AS d, count(*) AS n {frm} AND {ok_time}
           GROUP BY 1 ORDER BY 1 DESC LIMIT {DAILY_DAYS}) x ORDER BY d""", base)
    if isinstance(rows, dict):
        out["completions_per_day"] = rows
    else:
        days = [{"date": r["d"].isoformat(), "completed": int(r["n"])} for r in rows]
        out["completions_per_day"] = days
        if days:
            span = (date.fromisoformat(days[-1]["date"]) - date.fromisoformat(days[0]["date"])).days + 1
            out["completions_per_day_summary"] = {
                "from": days[0]["date"], "to": days[-1]["date"], "calendar_days": span,
                "days_with_completions": len(days), "completed": sum(x["completed"] for x in days),
                "average_per_calendar_day": round(sum(x["completed"] for x in days) / span, 1) if span else None}
    out["answer_rules"] = [
        "Completion time runs from when the job was reported (measured_from) to when it was completed; say so once.",
        "Quote average AND median: a few long jobs pull the average up. Hours under 48 read as hours, longer as days.",
        "share_of_all_pct is the category's share of every work order in scope; share_of_open_pct its share of the open ones.",
        "Equipment category comes from the work order or its asset; 'Not recorded' is a real group, not an error.",
        "completions_per_day covers the last days that hold completions; name its date range, it may end before today."]
    if without:
        out["answer_rules"].append(
            f"{without} of these work orders ({out['totals']['open_without_a_building']} of the open ones) name no building. "
            "They are counted here and cannot appear in any per-building figure, so a per-building report totals less by that "
            "number: say so in one line instead of treating the two totals as a conflict.")
    return out


# ── planned maintenance schedule ──────────────────────────────────────────────────────────

async def read_ppm_schedule(session: AsyncSession, *, organization_id: UUID | None,
                            building_ids: tuple[UUID, ...] | None = None, building_id: UUID | None = None,
                            period_from: date | None = None, period_to: date | None = None,
                            today: date | None = None) -> dict[str, Any]:
    t = today or date.today()
    start = period_from or (t - timedelta(days=DEFAULT_DAYS))
    end = period_to or (t + timedelta(days=DEFAULT_DAYS))
    org = str(organization_id) if organization_id else None
    scope_ids = (building_id,) if building_id is not None else building_ids
    a_scope, a_p = _bscope(scope_ids, "a.building_id")
    org_p = " AND p.organization_id::text = :o" if org else ""
    base = {"o": org, "a": start, "b": end, "t": t, "ahead": t + timedelta(days=DUE_AHEAD_DAYS), **a_p}
    st = "lower(coalesce(p.status, ''))"
    # One state per visit. A scheduled visit whose date has passed without completion is overdue.
    state = f"""CASE WHEN {st} IN {_COMPLETED} OR p.completed_date IS NOT NULL THEN 'completed'
                     WHEN {st} IN {_MISSED} THEN 'missed'
                     WHEN {st} IN {_DEFERRED} OR coalesce(p.deferred, false) THEN 'deferred'
                     WHEN p.scheduled_date < :t THEN 'overdue'
                     ELSE 'pending' END"""
    frm = f"""FROM plenum_cafm.ppm_visits p
              JOIN plenum_cafm.assets a ON a.id::text = p.asset_id::text
              LEFT JOIN plenum_cafm.buildings b ON b.building_id::text = a.building_id::text
             WHERE p.scheduled_date >= :a AND p.scheduled_date < :b{org_p}{a_scope}"""
    out: dict[str, Any] = {"ok": True, "as_of": t.isoformat(), "period_from": start.isoformat(),
                           "period_to": (end - timedelta(days=1)).isoformat(), "building_scoped": scope_ids is not None}
    counts = f"""count(*) AS total,
                 count(*) FILTER (WHERE ({state}) = 'completed') AS completed,
                 count(*) FILTER (WHERE ({state}) = 'completed' AND p.within_tolerance IS FALSE) AS completed_late,
                 count(*) FILTER (WHERE ({state}) = 'pending') AS pending,
                 count(*) FILTER (WHERE ({state}) = 'overdue') AS overdue,
                 count(*) FILTER (WHERE ({state}) = 'missed') AS missed,
                 count(*) FILTER (WHERE ({state}) = 'deferred') AS deferred"""

    def shape(r: dict[str, Any]) -> dict[str, Any]:
        due = int(r["completed"]) + int(r["missed"]) + int(r["overdue"])
        return {"visits": int(r["total"]), "completed": int(r["completed"]), "completed_late": int(r["completed_late"]),
                "pending": int(r["pending"]), "overdue": int(r["overdue"]), "missed": int(r["missed"]),
                "deferred": int(r["deferred"]), "completion_rate_pct": _pct(int(r["completed"]), due)}

    tot = await _grab(session, f"SELECT {counts} {frm}", base)
    if "error" in tot:
        return {**out, "ok": False, "error": tot["error"]}
    out["totals"] = shape(tot)
    rows = await _grab_rows(session, f"SELECT coalesce(b.name, a.building_code, p.building_code) AS g, {counts} {frm} GROUP BY 1 ORDER BY 1", base)
    out["by_building"] = rows if isinstance(rows, dict) else [{"building": r["g"] or "Not recorded", **shape(r)} for r in rows]
    rows = await _grab_rows(session, f"SELECT to_char(p.scheduled_date, 'YYYY-MM') AS g, {counts} {frm} GROUP BY 1 ORDER BY 1", base)
    out["by_month"] = rows if isinstance(rows, dict) else [{"month": r["g"], **shape(r)} for r in rows]

    visit_cols = f"""p.ppm_ref, p.task, p.frequency, p.scheduled_date, p.completed_date, p.deferred_to, p.deferral_reason,
                     coalesce(p.vendor_name, '') AS vendor, a.asset_code, a.asset_name,
                     coalesce(b.name, a.building_code, p.building_code) AS building, ({state}) AS state"""

    def visit(r: dict[str, Any]) -> dict[str, Any]:
        return {"asset": r["asset_code"], "name": r["asset_name"], "building": r["building"], "task": r["task"] or r["ppm_ref"],
                "frequency": r["frequency"], "scheduled": r["scheduled_date"].isoformat() if r["scheduled_date"] else None,
                "completed": r["completed_date"].isoformat() if r["completed_date"] else None,
                "deferred_to": r["deferred_to"].isoformat() if r["deferred_to"] else None,
                "deferral_reason": r["deferral_reason"], "vendor": r["vendor"] or None, "state": r["state"]}

    rows = await _grab_rows(session, f"""SELECT {visit_cols} {frm} AND ({state}) = 'pending' AND p.scheduled_date < :ahead
                                          ORDER BY p.scheduled_date LIMIT {LIMIT}""", base)
    out["due_next_30_days"] = rows if isinstance(rows, dict) else [visit(r) for r in rows]
    rows = await _grab_rows(session, f"""SELECT {visit_cols} {frm} AND ({state}) IN ('missed', 'overdue', 'deferred')
                                          ORDER BY p.scheduled_date DESC LIMIT {LIMIT}""", base)
    out["missed_overdue_deferred"] = rows if isinstance(rows, dict) else [visit(r) for r in rows]

    # Inefficient equipment against its planned visits: every asset with an energy anomaly in scope,
    # with its missed, deferred, overdue and late visits - and the same rate among all visited assets,
    # so "4 of 26" can be read against what is normal here.
    rows = await _grab_rows(session, f"""
        WITH v AS (SELECT p.asset_id, ({state}) AS state, p.within_tolerance {frm}),
             per AS (SELECT asset_id, count(*) AS visits,
                            count(*) FILTER (WHERE state IN ('missed', 'deferred', 'overdue')
                                             OR (state = 'completed' AND within_tolerance IS FALSE)) AS slipped
                       FROM v GROUP BY asset_id),
             anom AS (SELECT e.asset_id, count(*) AS anomalies, max(e.metric_pct) AS worst_pct,
                             sum(coalesce(e.annualised_excess_kwh, 0)) AS excess_kwh_year,
                             sum(coalesce(e.financial_gbp, 0)) AS cost_gbp
                        FROM plenum_cafm.energy_anomalies e
                        JOIN plenum_cafm.assets a ON a.id = e.asset_id
                       WHERE e.asset_id IS NOT NULL{" AND a.organization_id::text = :o" if org else ""}{a_scope}
                       GROUP BY e.asset_id)
        SELECT a.asset_code, a.asset_name, coalesce(b.name, a.building_code) AS building,
               anom.anomalies, anom.worst_pct, anom.excess_kwh_year, anom.cost_gbp,
               coalesce(per.visits, 0) AS visits, coalesce(per.slipped, 0) AS slipped,
               (SELECT count(*) FROM per) AS visited_assets,
               (SELECT count(*) FROM per WHERE slipped > 0) AS visited_assets_slipped
          FROM anom JOIN plenum_cafm.assets a ON a.id = anom.asset_id
          LEFT JOIN plenum_cafm.buildings b ON b.building_id::text = a.building_id::text
          LEFT JOIN per ON per.asset_id = anom.asset_id
         ORDER BY coalesce(per.slipped, 0) DESC, anom.cost_gbp DESC NULLS LAST""", base)
    if isinstance(rows, dict):
        out["inefficient_vs_missed"] = rows
    else:
        inefficient = len(rows)
        with_planned = sum(1 for r in rows if int(r["visits"]) > 0)
        slipped = sum(1 for r in rows if int(r["slipped"]) > 0)
        visited = int(rows[0]["visited_assets"]) if rows else 0
        visited_slipped = int(rows[0]["visited_assets_slipped"]) if rows else 0
        out["inefficient_vs_missed"] = {
            "inefficient_assets": inefficient, "with_planned_visits": with_planned,
            "with_missed_deferred_overdue_or_late_visit": slipped,
            "rate_among_inefficient_pct": _pct(slipped, with_planned),
            "rate_among_all_visited_assets_pct": _pct(visited_slipped, visited),
            "visited_assets": visited,
            "assets": [{"asset": r["asset_code"], "name": r["asset_name"], "building": r["building"],
                        "energy_anomalies": int(r["anomalies"]), "worst_spike_pct": _num(r["worst_pct"]),
                        "excess_kwh_a_year": _num(r["excess_kwh_year"]), "anomaly_cost_gbp": _num(r["cost_gbp"]),
                        "planned_visits": int(r["visits"]), "missed_deferred_overdue_or_late": int(r["slipped"])}
                       for r in rows[:LIMIT]]}
    out["answer_rules"] = [
        "pending = scheduled and not yet due; overdue = scheduled date passed without completion; missed and deferred are as the register records them.",
        "completion_rate_pct = completed / (completed + missed + overdue); deferred and pending visits are not yet due.",
        "completed_late = completed outside the contract's tolerance window.",
        "For inefficient equipment against missed maintenance, compare rate_among_inefficient_pct with "
        "rate_among_all_visited_assets_pct: a link is suggested only when the first is clearly higher, and a handful of assets proves nothing.",
        "An energy anomaly is an investigation signal, not a confirmed fault."]
    return out


# ── warranties ────────────────────────────────────────────────────────────────────────────

async def read_warranties(session: AsyncSession, *, organization_id: UUID | None,
                          building_ids: tuple[UUID, ...] | None = None, building_id: UUID | None = None,
                          today: date | None = None) -> dict[str, Any]:
    t = today or date.today()
    org = str(organization_id) if organization_id else None
    scope_ids = (building_id,) if building_id is not None else building_ids
    a_scope, a_p = _bscope(scope_ids, "a.building_id")
    org_a = " AND a.organization_id::text = :o" if org else ""
    base = {"o": org, "t": t, "soon": t + timedelta(days=EXPIRING_DAYS), **a_p}
    # A warranty date is the asset's own, or the latest on its warranty records.
    exp = """coalesce(a.warranty_expiry,
                      (SELECT max(w.expiry_date) FROM plenum_cafm.asset_warranties w WHERE w.asset_id = a.id))"""
    frm = f"""FROM plenum_cafm.assets a
              LEFT JOIN plenum_cafm.buildings b ON b.building_id::text = a.building_id::text
             WHERE TRUE{org_a}{a_scope}"""
    out: dict[str, Any] = {"ok": True, "as_of": t.isoformat(), "building_scoped": scope_ids is not None}
    cov = await _grab(session, f"""SELECT count(*) AS assets, count({exp}) AS dated,
                                          count(*) FILTER (WHERE {exp} < :t) AS expired,
                                          count(*) FILTER (WHERE {exp} >= :t AND {exp} < :soon) AS expiring,
                                          count(*) FILTER (WHERE {exp} >= :soon) AS later {frm}""", base)
    if "error" in cov:
        return {**out, "ok": False, "error": cov["error"]}
    out["coverage"] = {"assets": int(cov["assets"]), "with_warranty_date": int(cov["dated"]),
                       "expired": int(cov["expired"]), "expiring_within_12_months": int(cov["expiring"]),
                       "expiring_later": int(cov["later"])}
    rows = await _grab_rows(session, f"""SELECT coalesce(b.name, a.building_code) AS building, count(*) AS assets,
                                                count({exp}) AS dated, count(*) FILTER (WHERE {exp} < :t) AS expired
                                           {frm} GROUP BY 1 ORDER BY 1""", base)
    out["by_building"] = rows if isinstance(rows, dict) else [
        {"building": r["building"] or "Not recorded", "assets": int(r["assets"]), "with_warranty_date": int(r["dated"]),
         "expired": int(r["expired"])} for r in rows]
    cols = f"""a.asset_code, a.asset_name, coalesce(nullif(trim(a.category), ''), '') AS category,
               coalesce(b.name, a.building_code) AS building, a.manufacturer, {exp} AS expiry"""

    def item(r: dict[str, Any]) -> dict[str, Any]:
        return {"asset": r["asset_code"], "name": r["asset_name"], "category": r["category"] or None,
                "building": r["building"], "manufacturer": r["manufacturer"],
                "expiry": r["expiry"].isoformat(), "expiry_month": r["expiry"].strftime("%B %Y")}

    rows = await _grab_rows(session, f"SELECT {cols} {frm} AND {exp} < :t ORDER BY {exp} DESC LIMIT {LIMIT}", base)
    out["expired"] = rows if isinstance(rows, dict) else [item(r) for r in rows]
    rows = await _grab_rows(session, f"SELECT {cols} {frm} AND {exp} >= :t AND {exp} < :soon ORDER BY {exp} LIMIT {LIMIT}", base)
    out["expiring_within_12_months"] = rows if isinstance(rows, dict) else [item(r) for r in rows]
    rows = await _grab_rows(session, f"""SELECT to_char({exp}, 'YYYY-MM') AS m, count(*) FILTER (WHERE {exp} < :t) AS expired,
                                                count(*) FILTER (WHERE {exp} >= :t) AS expiring
                                           {frm} AND {exp} IS NOT NULL GROUP BY 1 ORDER BY 1""", base)
    out["by_expiry_month"] = rows if isinstance(rows, dict) else [
        {"month": r["m"], "expired": int(r["expired"]), "not_yet_expired": int(r["expiring"])} for r in rows]
    out["answer_rules"] = [
        "Lead with coverage: how many assets carry a warranty date at all. When with_warranty_date is 0, say the "
        "warranty dates are not recorded for these assets - never 'no warranty has expired'.",
        "Expired = expiry date before as_of. Group by expiry month when asked for a schedule.",
        "Assets without a date are unknown, not in warranty."]
    return out
