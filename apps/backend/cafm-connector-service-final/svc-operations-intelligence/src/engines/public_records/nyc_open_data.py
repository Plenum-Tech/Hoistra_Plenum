"""New York City's public registers for a building (4 Dec 2026).

A building is known to the city by its tax lot (BBL, borough-block-lot) and its building number (BIN).
`find` gets them from the address with the city's own geosearch (NYC Planning Labs, no key), or
takes them as given; service.py stores them, reads the registers below and keeps the latest read per
source. All sources are NYC Open Data (Socrata) datasets - public, no login:

    dob_violations   Department of Buildings violations by BIN (active / resolved / dismissed)
    ecb_violations   Environmental Control Board (OATH) violations by BIN, penalties and balance due
    hpd_violations   Housing Preservation & Development violations by BBL (residential buildings)
    facades          Facade Inspection & Safety Program (Local Law 11) filings by BIN
    ll84             Local Law 84 energy and water benchmarking by BBL, every report year
    acris            ACRIS property records by BBL: deeds (ownership chain) and mortgages
    dof_assessment   Department of Finance market and assessed value, tax class

The datasets are the city's; a field missing from a row reads as None, never as zero.
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime
from typing import Any

import httpx

from ...config import settings
from ...core.logging import get_logger

log = get_logger(__name__)

SOCRATA = "https://data.cityofnewyork.us/resource"
GEOSEARCH = "https://geosearch.planninglabs.nyc/v2/search"
_UA = "HoistraPublicRecords/1.0"
_TIMEOUT = 30.0

DATASETS = {
    "pluto": "64uk-42ks",
    "dob_violations": "3h2n-5cm9",
    "ecb_violations": "6bgk-3dad",
    "hpd_violations": "wvxf-dwi5",
    "facades": "xubg-57si",
    "ll84": "5zyy-y8am",
    "acris_legals": "8h5j-fqxa",
    "acris_master": "bnx9-e6tj",
    "acris_parties": "636b-3b5g",
    "dof_assessment": "8y4t-faws",
}
SOURCES = ("dob_violations", "ecb_violations", "hpd_violations", "facades", "ll84", "acris", "dof_assessment")
SOURCE_LABELS = {
    "dob_violations": "NYC Department of Buildings violations",
    "ecb_violations": "NYC Environmental Control Board (OATH) violations",
    "hpd_violations": "NYC Housing Preservation & Development violations",
    "facades": "NYC facade inspections (Local Law 11 / FISP)",
    "ll84": "NYC energy and water benchmarking (Local Law 84)",
    "acris": "NYC property records (ACRIS): deeds and mortgages",
    "dof_assessment": "NYC Department of Finance assessment",
}
BOROUGHS = {"1": "Manhattan", "2": "Bronx", "3": "Brooklyn", "4": "Queens", "5": "Staten Island"}
_DEED = ("DEED", "DEEDO", "DEED, LE", "DEED, RC", "CORRD")
_MORTGAGE = ("MTGE", "M&CON", "SPRD", "CORRM")
#: Agreements on the lot (easements, IDA, consolidation agreements) - counted, never read as mortgages.
_AGREEMENT = ("AGMT",)
_SATISFACTION = ("SAT", "PSAT")
LIST_LIMIT = 15


def _coord(v):
    """A latitude or longitude at full precision (two decimals is a kilometre out)."""
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


class PublicRecordsError(Exception):
    pass


# ── the HTTP side ─────────────────────────────────────────────────────────────────────────

def _headers() -> dict[str, str]:
    h = {"User-Agent": _UA, "Accept": "application/json"}
    if settings.nyc_open_data_app_token:
        h["X-App-Token"] = settings.nyc_open_data_app_token
    return h


async def _socrata(client: httpx.AsyncClient, dataset: str, where: str, *, limit: int = 1000,
                   order: str | None = None, select: str | None = None) -> list[dict[str, Any]]:
    params = {"$where": where, "$limit": str(limit)}
    if order:
        params["$order"] = order
    if select:
        params["$select"] = select
    resp = await client.get(f"{SOCRATA}/{DATASETS[dataset]}.json", params=params, headers=_headers())
    if resp.status_code >= 400:
        raise PublicRecordsError(f"{dataset} answered HTTP {resp.status_code}: {resp.text[:160]}")
    data = resp.json()
    return data if isinstance(data, list) else []


def _q(v: str) -> str:
    """A value inside a SoQL string literal."""
    return str(v).replace("'", "''")


def split_bbl(bbl: str) -> tuple[str, str, str]:
    """'1008350041' -> ('1', '835', '41'): ACRIS keeps block and lot without leading zeros."""
    b = "".join(ch for ch in str(bbl) if ch.isdigit())
    if len(b) != 10:
        raise PublicRecordsError(f"A BBL is 10 digits (borough, 5-digit block, 4-digit lot); got {bbl!r}.")
    return b[0], str(int(b[1:6])), str(int(b[6:]))


def _d(v: Any) -> str | None:
    """A city date ('20090605', '2024-05-30T00:00:00.000') as ISO, or None."""
    if not v:
        return None
    s = str(v)
    try:
        if len(s) == 8 and s.isdigit():
            return date(int(s[:4]), int(s[4:6]), int(s[6:])).isoformat()
        return datetime.fromisoformat(s.replace("Z", "")[:19]).date().isoformat()
    except ValueError:
        return None


def _n(v: Any) -> float | None:
    try:
        return round(float(v), 2) if v not in (None, "", "Not Available") else None
    except (TypeError, ValueError):
        return None


# ── finding the building ──────────────────────────────────────────────────────────────────

async def geosearch(address: str, client: httpx.AsyncClient | None = None) -> dict[str, Any] | None:
    """The city's best match for an address: label, BBL, BIN, coordinates. None when nothing matches."""
    own = client is None
    client = client or httpx.AsyncClient(timeout=_TIMEOUT)
    try:
        resp = await client.get(GEOSEARCH, params={"text": address, "size": "1"}, headers={"User-Agent": _UA})
        if resp.status_code >= 400:
            raise PublicRecordsError(f"geosearch answered HTTP {resp.status_code}")
        feats = (resp.json() or {}).get("features") or []
    finally:
        if own:
            await client.aclose()
    if not feats:
        return None
    f = feats[0]
    pad = ((f.get("properties") or {}).get("addendum") or {}).get("pad") or {}
    coords = (f.get("geometry") or {}).get("coordinates") or [None, None]
    if not pad.get("bbl"):
        return None
    return {"label": (f.get("properties") or {}).get("label"), "bbl": pad.get("bbl"), "bin": pad.get("bin"),
            "longitude": coords[0], "latitude": coords[1]}


async def find(client: httpx.AsyncClient, *, address: str | None = None, bbl: str | None = None,
               bin_: str | None = None) -> dict[str, Any] | None:
    """The BBL (parcel_id), BIN, label and coordinates for a New York City address, or for a BBL as given
    (completed from the tax-lot register). None when the address matches nothing."""
    if bbl:
        split_bbl(bbl)
        found: dict[str, Any] = {"bbl": "".join(ch for ch in bbl if ch.isdigit()), "bin": bin_, "matched_from": "bbl"}
        rows = await _socrata(client, "pluto", f"bbl='{_q(found['bbl'])}'", limit=1)
        if rows:
            found["label"] = rows[0].get("address")
            found["latitude"], found["longitude"] = _coord(rows[0].get("latitude")), _coord(rows[0].get("longitude"))
    elif address:
        hit = await geosearch(address, client)
        if hit is None:
            return None
        found = {**hit, "matched_from": "address"}
    else:
        return None
    if bin_:
        found["bin"] = bin_
    found["parcel_id"] = found["bbl"]
    found["borough"] = BOROUGHS.get(found["bbl"][0])
    return found


# ── the registers ─────────────────────────────────────────────────────────────────────────

async def fetch_dob(client: httpx.AsyncClient, *, bin_: str | None, **_: Any) -> dict[str, Any]:
    if not bin_:
        return {"skipped": "no BIN"}
    rows = await _socrata(client, "dob_violations", f"bin='{_q(bin_)}'", limit=5000)
    active = [r for r in rows if "ACTIVE" in str(r.get("violation_category", "")).upper()]
    def shape(r: dict[str, Any]) -> dict[str, Any]:
        return {"number": r.get("number"), "issued": _d(r.get("issue_date")), "type": " ".join(str(r.get("violation_type") or "").split()),
                "category": r.get("violation_category"), "description": r.get("description"), "device": r.get("device_number")}
    active.sort(key=lambda r: r.get("issue_date") or "", reverse=True)
    summary = {"total": len(rows), "active": len(active),
               "resolved_or_dismissed": len(rows) - len(active),
               "latest_issued": max((_d(r.get("issue_date")) or "" for r in rows), default=None) or None}
    return {"summary": summary, "records": [shape(r) for r in active[:LIST_LIMIT]]}


async def fetch_ecb(client: httpx.AsyncClient, *, bin_: str | None, **_: Any) -> dict[str, Any]:
    if not bin_:
        return {"skipped": "no BIN"}
    rows = await _socrata(client, "ecb_violations", f"bin='{_q(bin_)}'", limit=5000)
    open_ = [r for r in rows if str(r.get("ecb_violation_status", "")).upper() not in ("RESOLVE", "RESOLVED")]
    open_.sort(key=lambda r: r.get("issue_date") or "", reverse=True)
    summary = {"total": len(rows), "open": len(open_), "resolved": len(rows) - len(open_),
               "penalties_imposed_usd": round(sum(_n(r.get("penality_imposed")) or 0 for r in rows), 2),
               "balance_due_usd": round(sum(max(_n(r.get("balance_due")) or 0, 0) for r in rows), 2)}
    return {"summary": summary, "records": [{
        "number": r.get("ecb_violation_number"), "issued": _d(r.get("issue_date")), "status": r.get("ecb_violation_status"),
        "severity": r.get("severity"), "type": r.get("violation_type"), "description": r.get("violation_description"),
        "hearing": r.get("hearing_status"), "penalty_usd": _n(r.get("penality_imposed")), "balance_due_usd": _n(r.get("balance_due"))}
        for r in open_[:LIST_LIMIT]]}


async def fetch_hpd(client: httpx.AsyncClient, *, bbl: str, **_: Any) -> dict[str, Any]:
    rows = await _socrata(client, "hpd_violations", f"bbl='{_q(bbl)}'", limit=5000)
    open_ = [r for r in rows if str(r.get("violationstatus", "")).lower() == "open"]
    by_class: dict[str, int] = {}
    for r in open_:
        by_class[r.get("class") or "?"] = by_class.get(r.get("class") or "?", 0) + 1
    open_.sort(key=lambda r: r.get("inspectiondate") or "", reverse=True)
    return {"summary": {"total": len(rows), "open": len(open_), "open_by_class": by_class,
                        "note": "HPD covers residential buildings; an office building has none."},
            "records": [{"id": r.get("violationid"), "class": r.get("class"), "inspected": _d(r.get("inspectiondate")),
                         "status": r.get("currentstatus"), "description": r.get("novdescription")} for r in open_[:LIST_LIMIT]]}


async def fetch_facades(client: httpx.AsyncClient, *, bin_: str | None, **_: Any) -> dict[str, Any]:
    if not bin_:
        return {"skipped": "no BIN"}
    rows = await _socrata(client, "facades", f"bin='{_q(bin_)}'", limit=500)
    def cyc(r: dict[str, Any]) -> int:
        try:
            return int(r.get("cycle") or 0)
        except ValueError:
            return 0
    rows.sort(key=lambda r: (cyc(r), r.get("sequence_no") or ""), reverse=True)
    latest = rows[0] if rows else None
    fines = sum((_n(r.get("late_filing_amt")) or 0) + (_n(r.get("failure_to_file_amt")) or 0)
                + (_n(r.get("failure_to_correct_amt")) or 0) for r in rows)
    return {"summary": {"filings": len(rows), "latest_cycle": cyc(latest) if latest else None,
                        "latest_filing_status": latest.get("filing_status") if latest else None,
                        "latest_current_status": latest.get("current_status") if latest else None,
                        "penalties_recorded_usd": round(fines, 2)},
            "records": [{"cycle": cyc(r), "tr6": r.get("tr6_no"), "filing_type": r.get("filing_type"),
                         "filing_status": r.get("filing_status"), "current_status": r.get("current_status"),
                         "late_filing_usd": _n(r.get("late_filing_amt")), "failure_to_file_usd": _n(r.get("failure_to_file_amt")),
                         "failure_to_correct_usd": _n(r.get("failure_to_correct_amt"))} for r in rows[:LIST_LIMIT]]}


def ll84_due(today: date, latest_year: int | None) -> dict[str, Any]:
    """Local Law 84: a calendar year's benchmarking is due by 1 May of the next year."""
    due_year = today.year - 1 if today >= date(today.year, 5, 1) else today.year - 2
    nxt = date(today.year if today < date(today.year, 5, 1) else today.year + 1, 5, 1)
    return {"latest_filed_year": latest_year, "year_now_due": due_year, "filed_for_due_year": bool(latest_year and latest_year >= due_year),
            "next_deadline": nxt.isoformat(), "next_deadline_covers_year": nxt.year - 1}


async def fetch_ll84(client: httpx.AsyncClient, *, bbl: str, today: date, **_: Any) -> dict[str, Any]:
    rows = await _socrata(client, "ll84", f"nyc_borough_block_and_lot like '%{_q(bbl)}%'", limit=50)
    years = []
    for r in rows:
        try:
            y = int(r.get("report_year") or 0)
        except ValueError:
            continue
        years.append({"report_year": y, "property": r.get("property_name"), "energy_star_score": _n(r.get("energy_star_score")),
                      "site_eui_kbtu_ft2": _n(r.get("site_eui_kbtu_ft")), "weather_normalized_site_eui": _n(r.get("weather_normalized_site_eui")),
                      "national_median_site_eui": _n(r.get("national_median_site_eui")),
                      "ghg_tco2e_location_based": _n(r.get("total_location_based_ghg")), "occupancy_pct": _n(r.get("occupancy"))})
    years.sort(key=lambda y: y["report_year"], reverse=True)
    latest = years[0] if years else None
    return {"summary": {"filings": len(years), "latest": latest,
                        "deadline": ll84_due(today, latest["report_year"] if latest else None)},
            "records": years}


async def fetch_acris(client: httpx.AsyncClient, *, bbl: str, **_: Any) -> dict[str, Any]:
    boro, block, lot = split_bbl(bbl)
    legals = await _socrata(client, "acris_legals", f"borough='{boro}' AND block='{block}' AND lot='{lot}'",
                            limit=2000, select="document_id")
    ids = sorted({r["document_id"] for r in legals if r.get("document_id")})
    wanted = _DEED + _MORTGAGE + _SATISFACTION + _AGREEMENT
    masters: list[dict[str, Any]] = []
    for i in range(0, len(ids), 150):
        chunk = ",".join(f"'{_q(x)}'" for x in ids[i:i + 150])
        types = ",".join(f"'{_q(t)}'" for t in wanted)
        masters += await _socrata(client, "acris_master", f"document_id in({chunk}) AND doc_type in({types})", limit=1000)
    masters.sort(key=lambda m: m.get("document_date") or m.get("recorded_datetime") or "", reverse=True)
    keep = [m for m in masters if m.get("doc_type") in _DEED][:LIST_LIMIT] + \
           [m for m in masters if m.get("doc_type") in _MORTGAGE][:LIST_LIMIT] + \
           [m for m in masters if m.get("doc_type") in _SATISFACTION][:LIST_LIMIT]
    parties: dict[str, dict[str, list[str]]] = {}
    keep_ids = [m["document_id"] for m in keep]
    for i in range(0, len(keep_ids), 150):
        chunk = ",".join(f"'{_q(x)}'" for x in keep_ids[i:i + 150])
        for p in await _socrata(client, "acris_parties", f"document_id in({chunk})", limit=2000, select="document_id,party_type,name"):
            side = "party1" if str(p.get("party_type")) == "1" else "party2"
            parties.setdefault(p["document_id"], {"party1": [], "party2": []})[side].append(p.get("name") or "")

    def doc(m: dict[str, Any], one: str, two: str) -> dict[str, Any]:
        ps = parties.get(m["document_id"], {"party1": [], "party2": []})
        return {"document_id": m["document_id"], "type": m.get("doc_type"), "date": _d(m.get("document_date")),
                "recorded": _d(m.get("recorded_datetime")), "amount_usd": _n(m.get("document_amt")),
                one: sorted(set(ps["party1"]))[:4], two: sorted(set(ps["party2"]))[:4]}

    deeds = [doc(m, "from", "to") for m in keep if m.get("doc_type") in _DEED]
    mortgages = [doc(m, "borrower", "lender") for m in keep if m.get("doc_type") in _MORTGAGE]
    sats = [doc(m, "borrower", "lender") for m in keep if m.get("doc_type") in _SATISFACTION]
    return {"summary": {"documents_on_lot": len(ids), "deeds": sum(1 for m in masters if m.get("doc_type") in _DEED),
                        "mortgages": sum(1 for m in masters if m.get("doc_type") in _MORTGAGE),
                        "satisfactions": sum(1 for m in masters if m.get("doc_type") in _SATISFACTION),
                        "agreements": sum(1 for m in masters if m.get("doc_type") in _AGREEMENT),
                        "latest_deed": deeds[0] if deeds else None, "latest_mortgage": mortgages[0] if mortgages else None},
            "records": {"deeds": deeds, "mortgages": mortgages, "satisfactions": sats}}


async def fetch_dof(client: httpx.AsyncClient, *, bbl: str, **_: Any) -> dict[str, Any]:
    rows = await _socrata(client, "dof_assessment", f"parid='{_q(bbl)}'", limit=20, order="year DESC")
    def year(r: dict[str, Any]) -> int:
        try:
            return int(r.get("year") or 0)
        except ValueError:
            return 0
    rows.sort(key=year, reverse=True)
    hist = [{"year": year(r), "market_value_usd": _n(r.get("curmkttot")), "assessed_value_usd": _n(r.get("curacttot")),
             "taxable_value_usd": _n(r.get("curtxbtot")), "tax_class": r.get("curtaxclass")} for r in rows]
    return {"summary": {"latest": hist[0] if hist else None, "years": len(hist),
                        "appeal_rule": "Assessments are appealed to the NYC Tax Commission; its filing deadline is "
                                       "published each year (usually 1 March for tax classes 2 and 4, 15 March for "
                                       "class 1) - confirm the current year's date with the Tax Commission."},
            "records": hist}


_FETCH = {"dob_violations": fetch_dob, "ecb_violations": fetch_ecb, "hpd_violations": fetch_hpd,
          "facades": fetch_facades, "ll84": fetch_ll84, "acris": fetch_acris, "dof_assessment": fetch_dof}


ANSWER_RULES = [
    "These are New York City's public registers, read live from NYC Open Data; name the register and when it was read.",
    "DOB 'active' violations and ECB violations not resolved are the open ones; resolved and dismissed are history.",
    "LL84: a calendar year's benchmarking is due by 1 May of the next year (deadline.year_now_due, filed_for_due_year).",
    "ACRIS deeds give the ownership chain (from -> to, newest first); mortgages give lender and recorded amount only - "
    "never an interest rate or remaining balance, which the city does not hold.",
    "Department of Finance market value is the city's assessment figure, not a valuation.",
]


async def fetch_all(ids: dict[str, Any], today: date, sources: tuple[str, ...] = SOURCES
                    ) -> list[tuple[str, dict[str, Any] | None, str | None]]:
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        async def one(src: str) -> tuple[str, dict[str, Any] | None, str | None]:
            try:
                return src, await _FETCH[src](client, bbl=ids["bbl"], bin_=ids.get("bin"), today=today), None
            except Exception as exc:  # noqa: BLE001 - one register down never empties the others
                log.warning("public_records.fetch_failed", source=src, error=str(exc)[:200])
                return src, None, str(exc)[:300]
        return list(await asyncio.gather(*(one(s) for s in sources if s in _FETCH)))
