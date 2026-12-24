"""The Value Ledger's lines: every priced finding, one line each, with its stage.

What the Value Ledger track lists (Hoistra v2, 14 Dec 2026). The Home card's totals come from
``value_ledger.read_value_summary``; this read is the same records one line at a time, each
with where it is, what it is evidenced by, who decided it and how far it has got:

    detected   the platform found it and nobody has decided anything
    actioned   somebody decided: an anomaly acknowledged, an invoice line challenged
    realised   the money or the risk is gone: the anomaly marked resolved (with what was
               done and by whom), the line rejected
    verified   a finance system has confirmed it — set nowhere here, because no finance
               system writes back yet; a realised line stays realised until one does

A stage is read from the record's own status, never inferred. Nothing here writes.

One saving, one line, by the same rules the summary's totals use:
  * energy — per meter its largest priced finding, and per building and fuel the one reading
    of the supply (supply meters, or the floor meters, or the asset meters) that is largest;
  * vendors — per vendor and month the larger of the flagged invoice lines and the
    cost-variance alert, because an over-rate bill raises both;
  * risk — a risk a person recorded with its figure and where the figure comes from
    (value_risk.py). Nothing computes a penalty avoided, so nothing here derives one.

An invoice line approved as charged, or whose flag was dismissed, is no longer a saving and is
not listed. A capex line (repair instead of replace) is an estimate: low confidence, and the
client never counts it as delivered. Each source is read in its own savepoint; one that cannot
be read is named in ``unread`` and the others still answer.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from . import money
from .auth import access
from .value_ledger import (
    _grab_rows, _iso, _num, invoice_line_building, period_window, scope_money, variance_building,
)

MAX_LINES = 400

_ENERGY_STAGE = {"open": "detected", "acknowledged": "actioned", "monitoring": "actioned",
                 "expected": "actioned", "resolved": "realised", "closed": "realised"}
_INVOICE_STAGE = {None: "detected", "": "detected", "challenge": "actioned", "reject": "realised"}


def _window(year: int | None, period: str | None, now: datetime) -> tuple[datetime, datetime]:
    start, end, _ = period_window(period, now) if period else (None, None, None)
    if start is None:
        yr = int(year or now.year)
        start, end = datetime(yr, 1, 1, tzinfo=timezone.utc), datetime(yr + 1, 1, 1, tzinfo=timezone.utc)
    return start, end


def _words(code: Any) -> str:
    return str(code or "").replace("_", " ").strip().capitalize()


def shape_lines(raw: dict[str, Any], held: money.Held | None = None) -> dict[str, Any]:
    """The raw rows as ledger lines. Pure, so the tests need no database. A line converted from
    another currency says what its own record holds, or it could not be checked against it."""
    was = (held or money.Held()).was
    lines: list[dict[str, Any]] = []
    unread: list[str] = []

    def rows(key: str) -> list[dict[str, Any]]:
        got = raw.get(key)
        if isinstance(got, dict) and got.get("error"):
            unread.append(key)
            return []
        return got if isinstance(got, list) else []

    for r in rows("energy"):
        amount = _num(r.get("amount"))
        if not amount or amount <= 0:
            continue
        stage = _ENERGY_STAGE.get(str(r.get("status") or "open").lower(), "detected")
        note = str(r.get("note") or "").strip()
        lines.append({
            "id": "EN-" + str(r.get("id")), "cat": "energy",
            # Named by the meter's own number when it has one; never by a uuid.
            "what": _words(r.get("what")) + (" — meter " + str(r["meter_ref"]) if r.get("meter_ref") else ""),
            "where": r.get("building") or "Building not recorded",
            "building_id": r.get("building_id"),
            "owner": r.get("owner"),
            "evidence": {"type": "meter", "ref": str(r.get("meter_ref") or "Meter readings")[:36]},
            "stage": stage,
            "amount": round(amount, 2), "confidence": 3,
            # A resolved line says what the person who resolved it said was done.
            "basis": ("resolved · " + note[:160] + was(r.get("building_id"), r.get("held"))) if stage == "realised" and note
            else "measured excess, a year at the meter's tariff" + was(r.get("building_id"), r.get("held")),
            "at": _iso(r.get("at")),
        })

    # Per vendor and month, whichever of the two describes the overrun for more: the invoice
    # lines flagged against the rate schedule, or the cost-variance alert on the same work.
    inv = [r for r in rows("invoice") if (_num(r.get("amount")) or 0) > 0
           and str(r.get("pm_decision") or "").lower() != "approve"]
    var = [r for r in rows("variance") if (_num(r.get("amount")) or 0) > 0]
    inv_by: dict[tuple[str, str], float] = {}
    for r in inv:
        k = (str(r.get("vendor_id") or ""), str(r.get("mth") or ""))
        inv_by[k] = inv_by.get(k, 0.0) + float(_num(r.get("amount")) or 0)
    var_by = {(str(r.get("vendor_id") or ""), str(r.get("mth") or "")): float(_num(r.get("amount")) or 0)
              for r in var}
    merged = 0
    for r in inv:
        k = (str(r.get("vendor_id") or ""), str(r.get("mth") or ""))
        if k in var_by and var_by[k] > inv_by.get(k, 0.0):
            continue
        decision = str(r.get("pm_decision") or "").lower() or None
        lines.append({
            "id": "INV-" + str(r.get("id")), "cat": "vendor",
            "what": str(r.get("what") or "Invoice line over the rate schedule"),
            "where": r.get("vendor") or "Vendor not recorded",
            "vendor_id": r.get("vendor_id"),
            "verification_id": r.get("verification_id"),
            "line_key": r.get("line_key"),
            "owner": r.get("owner"),
            "evidence": {"type": "invoice", "ref": str(r.get("ref") or r.get("id"))[:36]},
            "stage": _INVOICE_STAGE.get(decision, "detected"),
            "amount": round(float(_num(r.get("amount")) or 0), 2), "confidence": 3,
            "basis": {"challenge": "dispute raised", "reject": "line rejected"}.get(
                decision or "", "billed over the contracted rate") + was(r.get("building_id"), r.get("held")),
            "at": _iso(r.get("at")),
        })
    for r in var:
        k = (str(r.get("vendor_id") or ""), str(r.get("mth") or ""))
        if k in inv_by:
            merged += 1
            if inv_by[k] >= var_by[k]:
                continue
        lines.append({
            "id": "VAR-" + str(r.get("id")), "cat": "vendor",
            "what": "Work cost over its estimate · " + str(r.get("mth") or "")[:7],
            "where": r.get("vendor") or "Vendor not recorded",
            "vendor_id": r.get("vendor_id"),
            "owner": None,
            "evidence": {"type": "workorder", "ref": "variance " + str(r.get("mth") or "")[:7]},
            "stage": "detected",
            "amount": round(float(_num(r.get("amount")) or 0), 2), "confidence": 2,
            "basis": "actual cost against the estimate",
            "at": _iso(r.get("mth")),
        })

    for r in rows("capex"):
        amount = _num(r.get("preserved"))
        if not amount or amount <= 0:
            continue
        status = str(r.get("status") or "open").lower()
        if status == "dismissed":
            continue
        lines.append({
            "id": "CAP-" + str(r.get("id")), "cat": "capex",
            "what": str(r.get("what") or "Repair instead of replace"),
            "where": r.get("building") or "Building not recorded",
            "building_id": r.get("building_id"),
            "owner": None,
            "evidence": {"type": "workorder", "ref": "recommendation"},
            "stage": "detected" if status == "open" else "actioned",
            "amount": round(amount, 2), "confidence": 1,
            "basis": "estimate · replacement cost less repair cost" + was(r.get("building_id"), r.get("held")),
            "at": _iso(r.get("at")),
        })

    # A risk a person put a figure on (engines/value_risk.py): staged from its own status, and
    # its basis is where they said the figure comes from. A stated figure, so never "High".
    for r in rows("risk"):
        amount = _num(r.get("amount"))
        if not amount or amount <= 0:
            continue
        status = str(r.get("status") or "detected").lower()
        note = str(r.get("note") or "").strip()
        basis = (str(r.get("basis") or "").strip() or "stated figure") + was(r.get("building_id"), r.get("held"))
        lines.append({
            "id": "RSK-" + str(r.get("id")), "cat": "risk",
            "what": str(r.get("what") or "Risk"),
            "where": r.get("building") or "Building not recorded",
            "building_id": r.get("building_id"),
            "owner": r.get("owner"),
            "evidence": {"type": "certificate", "ref": str(r.get("ref") or "Risk record")[:36]},
            "stage": status if status in ("detected", "actioned", "realised") else "detected",
            "amount": round(amount, 2), "confidence": 2,
            "basis": (basis + " · removed: " + note[:160]) if status == "realised" and note else basis,
            "at": _iso(r.get("at")),
        })

    lines.sort(key=lambda x: -x["amount"])
    capped = len(lines) > MAX_LINES
    return {"lines": lines[:MAX_LINES], "merged_overlaps": merged, "unread": unread,
            "capped": capped, "total_lines": len(lines)}


async def read_value_lines(
    session: AsyncSession, *, organization_id: UUID | None,
    building_ids: tuple[UUID, ...] | None = None,
    year: int | None = None, period: str | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    start, end = _window(year, period, now)
    base: dict[str, Any] = {"y0": start, "y1": end, "y0d": start.date(), "y1d": end.date()}
    org = ""
    if organization_id is not None:
        org = " AND organization_id = CAST(:org AS uuid)"
        base["org"] = str(organization_id)
    apred, aparams = access.building_predicate(building_ids, "a.building_id", prefix="ascope")
    bpred_r, bparams = access.building_predicate(building_ids, "r.building_id", prefix="rscope")
    vpred_l, vparams = access.vendor_predicate(building_ids, "l.vendor_id", prefix="lscope")
    vpred_c, cparams = access.vendor_predicate(building_ids, "c.vendor_id", prefix="cscope")
    ipred, iparams = access.building_predicate(building_ids, "i.building_id", prefix="iscope")
    org_a = org.replace("organization_id", "a.organization_id")
    org_l = org.replace("organization_id", "l.organization_id")
    org_c = org.replace("organization_id", "c.organization_id")
    org_r = org.replace("organization_id", "r.organization_id")
    name = ("COALESCE(to_jsonb(b) ->> 'building_name', to_jsonb(b) ->> 'name', "
            "to_jsonb(b) ->> 'building_code')")

    # Converted into the scope's currency in the read itself: the largest line, the order and the
    # total are all of one money.
    held = await scope_money(session, organization_id, building_ids)
    base.update(held.params)
    line_bld, var_bld = invoice_line_building("l"), variance_building("c")

    raw: dict[str, Any] = {}
    # The summary's own selection (value_ledger.py): per meter the largest priced finding,
    # then per building and fuel the role whose findings sum highest.
    raw["energy"] = await _grab_rows(session, f"""
        WITH per_meter_top AS (
            SELECT DISTINCT ON (COALESCE(a.meter_id::text, a.id::text))
                   a.id::text AS id, COALESCE(a.meter_id::text, a.id::text) AS grp,
                   a.meter_id::text AS meter, a.anomaly_type AS what, a.building_id,
                   a.financial_gbp * {held.rate_sql("a.building_id")} AS amount, a.financial_gbp AS held, a.status, a.detected_at AS at, a.pm_reason AS note,
                   COALESCE(to_jsonb(a) ->> 'acted_by', to_jsonb(a) ->> 'acknowledged_by') AS owner
              FROM plenum_cafm.energy_anomalies a
             WHERE a.status NOT IN ('superseded','dismissed') AND a.financial_gbp IS NOT NULL
               AND a.detected_at >= :y0 AND a.detected_at < :y1{org_a}{apred}
             ORDER BY COALESCE(a.meter_id::text, a.id::text), a.financial_gbp DESC
        ),
        placed AS (
            SELECT t.*,
                   -- The number a person knows the meter by; its uuid is not one.
                   COALESCE(to_jsonb(m) ->> 'mpan', to_jsonb(m) ->> 'mprn') AS meter_ref,
                   COALESCE(m.building_id::text, 'solo:' || t.grp) AS bkey,
                   COALESCE(m.meter_type, 'unknown') AS fuel,
                   CASE WHEN m.id IS NULL OR m.is_sub_meter IS NOT TRUE THEN 'supply'
                        WHEN m.asset_id IS NOT NULL THEN 'asset'
                        ELSE 'floor' END AS role
              FROM per_meter_top t
              LEFT JOIN plenum_cafm.energy_meters m ON m.id::text = t.grp
        ),
        per_role AS (SELECT bkey, fuel, role, sum(amount) AS d FROM placed GROUP BY 1, 2, 3),
        winner AS (
            SELECT DISTINCT ON (bkey, fuel) bkey, fuel, role
              FROM per_role ORDER BY bkey, fuel, d DESC
        )
        SELECT p.id, p.meter, p.meter_ref, p.what, p.building_id::text AS building_id, {name} AS building,
               p.amount, p.held, p.status, p.at, p.owner, p.note
          FROM placed p
          JOIN winner w ON w.bkey = p.bkey AND w.fuel = p.fuel AND w.role = p.role
          LEFT JOIN plenum_cafm.buildings b ON b.building_id = p.building_id
         ORDER BY p.amount DESC
         LIMIT {MAX_LINES}
    """, {**base, **aparams})

    raw["invoice"] = await _grab_rows(session, f"""
        SELECT l.id::text AS id, COALESCE(l.description, l.invoice_ref, l.wo_code) AS what,
               COALESCE(l.invoice_ref, l.wo_code) AS ref,
               l.delta_gbp * {held.rate_sql(line_bld)} AS amount, l.delta_gbp AS held,
               {line_bld if held.foreign else "NULL"} AS building_id, l.created_at AS at,
               -- The decision on the line, from where the platform records it. Nothing writes
               -- invoice_lines.pm_decision: the line decision (lines/decide) is kept on the
               -- verification's lines_json, and the approvals item the flag raised is approved
               -- (the dispute goes to the vendor) or dismissed (the line stands as charged).
               COALESCE(NULLIF(l.pm_decision, ''), NULLIF(j.e ->> 'decision', ''),
                        CASE q.status WHEN 'dismissed' THEN 'approve'
                                      WHEN 'approved' THEN 'challenge'
                                      WHEN 'handoff_ready' THEN 'challenge'
                                      WHEN 'sent' THEN 'challenge' END) AS pm_decision,
               l.vendor_id::text AS vendor_id,
               -- What a decision on this line is addressed by (POST .../lines/decide).
               l.invoice_verification_id::text AS verification_id,
               COALESCE(j.e ->> 'line_id', l.line_ref) AS line_key,
               date_trunc('month', l.created_at)::date::text AS mth,
               COALESCE(to_jsonb(v) ->> 'vendor_name', to_jsonb(v) ->> 'name') AS vendor,
               COALESCE(to_jsonb(l) ->> 'pm_decided_by', to_jsonb(l) ->> 'decided_by') AS owner
          FROM plenum_cafm.invoice_lines l
          LEFT JOIN plenum_cafm.vendors v ON v.id::text = l.vendor_id::text
          LEFT JOIN plenum_cafm.invoice_verifications iv ON iv.id = l.invoice_verification_id
          LEFT JOIN LATERAL (
              SELECT x.e
                FROM jsonb_array_elements(CASE WHEN jsonb_typeof(iv.lines_json) = 'array'
                                               THEN iv.lines_json ELSE '[]'::jsonb END)
                     WITH ORDINALITY AS x(e, n)
               WHERE COALESCE(x.e ->> 'line_id', x.e ->> 'id') = l.line_ref
                  OR (COALESCE(x.e ->> 'line_id', x.e ->> 'id') IS NULL AND x.n = l.line_no)
               LIMIT 1
          ) j ON TRUE
          LEFT JOIN plenum_cafm.approvals_queue_items q
                 ON q.id::text = COALESCE(to_jsonb(l) -> 'raw_metadata' ->> 'approvals_queue_id',
                                          j.e ->> 'approvals_queue_id')
         WHERE l.match_status = 'flagged' AND l.delta_gbp IS NOT NULL
           AND l.created_at >= :y0 AND l.created_at < :y1{org_l}{vpred_l}
         ORDER BY amount DESC
         LIMIT {MAX_LINES}
    """, {**base, **vparams})

    raw["variance"] = await _grab_rows(session, f"""
        SELECT min(c.id::text) AS id, c.vendor_id::text AS vendor_id,
               date_trunc('month', c.score_month)::date::text AS mth,
               sum(c.total_delta * {held.rate_sql(var_bld)}) AS amount,
               max(COALESCE(to_jsonb(v) ->> 'vendor_name', to_jsonb(v) ->> 'name')) AS vendor
          FROM plenum_cafm.cost_variance_alerts c
          LEFT JOIN plenum_cafm.vendors v ON v.id::text = c.vendor_id::text
         WHERE c.score_month >= :y0d AND c.score_month < :y1d{org_c}{vpred_c}
         GROUP BY 2, 3
         ORDER BY 4 DESC
         LIMIT {MAX_LINES}
    """, {**base, **cparams})

    raw["capex"] = await _grab_rows(session, f"""
        SELECT r.id::text AS id, r.summary AS what, r.status, r.created_at AS at,
               greatest(r.replace_cost_gbp - COALESCE(r.repair_cost_gbp, 0), 0)
                   * {held.rate_sql("r.building_id")} AS preserved,
               greatest(r.replace_cost_gbp - COALESCE(r.repair_cost_gbp, 0), 0) AS held,
               r.building_id::text AS building_id, {name} AS building
          FROM plenum_cafm.energy_recommendations r
          LEFT JOIN plenum_cafm.buildings b ON b.building_id::text = r.building_id::text
         WHERE r.replace_cost_gbp IS NOT NULL
           AND r.created_at >= :y0 AND r.created_at < :y1{org_r}{bpred_r}
         ORDER BY r.replace_cost_gbp * {held.rate_sql("r.building_id")} DESC
         LIMIT {MAX_LINES}
    """, {**base, **bparams})

    bpred_k, kparams = access.building_predicate(building_ids, "k.building_id", prefix="kscope")
    raw["risk"] = await _grab_rows(session, f"""
        SELECT k.id::text AS id, k.title AS what, k.status, k.basis,
               k.amount_gbp * {held.rate_sql("k.building_id")} AS amount, k.amount_gbp AS held,
               k.evidence_ref AS ref, k.outcome_note AS note,
               COALESCE(k.decided_by, k.recorded_by) AS owner,
               COALESCE(k.decided_at, k.recorded_at) AS at,
               k.building_id::text AS building_id, {name} AS building
          FROM plenum_cafm.value_risk_lines k
          LEFT JOIN plenum_cafm.buildings b ON b.building_id = k.building_id
         WHERE k.recorded_at >= :y0 AND k.recorded_at < :y1{org.replace("organization_id", "k.organization_id")}{bpred_k}
         ORDER BY amount DESC
         LIMIT {MAX_LINES}
    """, {**base, **kparams})

    # Actual spend by building, for the Finance view: invoice lines through their invoice's
    # building. No budget ledger exists, so there is no budget to set it against.
    # A line names its invoice by reference, unique within a company (invoices has no `id` and
    # invoice_lines no `invoice_id`: the old join never ran and the panel was always unread -
    # 15 Dec 2026 pre-push check). Narrowed by the invoice's own building, not the vendor's: a
    # vendor serving a building outside the bar would otherwise bring that building's spend in.
    raw_spend = await _grab_rows(session, f"""
        SELECT {name} AS building, sum(l.line_total * {held.rate_sql("i.building_id")}) AS actual
          FROM plenum_cafm.invoice_lines l
          JOIN plenum_cafm.invoices i ON i.invoice_ref = l.invoice_ref
                                     AND i.organization_id = l.organization_id
          JOIN plenum_cafm.buildings b ON b.building_id = i.building_id
         WHERE l.line_total IS NOT NULL
           AND l.created_at >= :y0 AND l.created_at < :y1{org_l}{ipred}
         GROUP BY 1 ORDER BY 2 DESC LIMIT 12
    """, {**base, **iparams})

    out = shape_lines(raw, held)
    spend_unread = isinstance(raw_spend, dict)
    out.update({
        "ok": True, "currency": held.currency, "converted_from": held.codes(building_ids), "as_of": now.isoformat(),
        "window": {"from": start.isoformat(), "to": end.isoformat(), "period": period or "ytd"},
        "scoped_to_buildings": building_ids is not None,
        # No finance system writes a confirmation back yet, so nothing can be verified.
        "finance_connected": False,
        "spend_by_building": [] if spend_unread else [
            {"building": r.get("building") or "Building not recorded", "actual": round(float(_num(r.get("actual")) or 0), 2)}
            for r in raw_spend if (_num(r.get("actual")) or 0) > 0],
        "spend_unread": spend_unread,
    })
    return out
