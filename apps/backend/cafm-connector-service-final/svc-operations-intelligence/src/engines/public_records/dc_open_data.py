"""Washington DC's public registers for a building (4 Dec 2026).

DC knows a building by its square-suffix-lot (SSL), e.g. "0348    0834". `find` turns an address into
the SSL with the city's Address Points (the Master Address Repository, an ArcGIS layer - no key). Every
source is an Open Data DC (ArcGIS REST) layer, public, no login:

    dc_benchmarking  Building Energy Benchmarking (DOEE), every reporting year: ENERGY STAR score, EUI, GHG
    dc_beps          Building Energy Performance Standards: the standard, the building's metric, meets or not,
                     its compliance pathway
    dc_tax           Integrated Tax System Public Extract (OTR): owner, assessment, tax class and rate, annual tax
                     and unpaid balance, last sale and deed date, mortgage company
    dc_sales         Property sales (CAMA): sale dates and prices
    dc_permits       Building permits (DOB, formerly DCRA) for this and the two previous years

DC does not publish building-code violations or recorder-of-deeds documents as open data; the answer
rules say so rather than letting a missing register read as "no violations".
"""
from __future__ import annotations

import asyncio
import re
import time
from datetime import date, datetime, timezone
from typing import Any

import httpx

from ...core.logging import get_logger

log = get_logger(__name__)

_UA = "HoistraPublicRecords/1.0"
_TIMEOUT = 45.0
_DCGIS = "https://maps2.dcgis.dc.gov/dcgis/rest/services"
LAYERS = {
    "address_points": f"{_DCGIS}/DCGIS_DATA/Location_WebMercator/FeatureServer/0",
    "dc_benchmarking": f"{_DCGIS}/DCGIS_DATA/Environment_Energy_WebMercator/FeatureServer/45",
    "dc_beps": f"{_DCGIS}/DCGIS_DATA/Environment_Energy_WebMercator/FeatureServer/75",
    "dc_sales": f"{_DCGIS}/DCGIS_DATA/Property_and_Land_WebMercator/FeatureServer/57",
    "permits_server": f"{_DCGIS}/FEEDS/DCRA/FeatureServer",
}
#: The tax extract is republished under a dated service name (ITSPE_08172026 ...), so it is found through
#: the open-data catalogue and remembered for a day; this is the last one seen.
ITSPE_FALLBACK = "https://services.arcgis.com/neT9SoYxizqTHZPH/arcgis/rest/services/ITSPE_08172026/FeatureServer/0"
CATALOGUE = "https://opendata.dc.gov/api/search/v1/collections/dataset/items"
SOURCES = ("dc_benchmarking", "dc_beps", "dc_tax", "dc_sales", "dc_permits")
SOURCE_LABELS = {
    "dc_benchmarking": "DC building energy benchmarking (DOEE)",
    "dc_beps": "DC Building Energy Performance Standards (BEPS)",
    "dc_tax": "DC Integrated Tax System public extract (OTR)",
    "dc_sales": "DC property sales (CAMA)",
    "dc_permits": "DC building permits (Department of Buildings)",
}
ANSWER_RULES = [
    "These are Washington DC's public registers, read live from Open Data DC; name the register and when it was read.",
    "DC publishes no building-code violations or recorded deeds as open data: say so - never 'no violations'.",
    "BEPS: meets_beps says whether the building meets the standard; the first BEPS compliance cycle runs to the end of "
    "2026 - confirm dates with DOEE before quoting a deadline.",
    "Benchmarking: a calendar year's report is due to DOEE in the spring of the next year (1 April in recent years) - "
    "confirm the current year's date with DOEE.",
    "The tax extract's assessment is the city's figure, not a valuation; mortgage_company is the lender of record only.",
    "Sales come from the assessor's register; a sale price of 0 or none is a non-market transfer.",
]
LIST_LIMIT = 15
_ABBR = {"AVE": "AVENUE", "AV": "AVENUE", "ST": "STREET", "BLVD": "BOULEVARD", "RD": "ROAD", "DR": "DRIVE",
         "PL": "PLACE", "CT": "COURT", "TER": "TERRACE", "PKWY": "PARKWAY", "CIR": "CIRCLE", "SQ": "SQUARE",
         "HWY": "HIGHWAY", "LN": "LANE", "BR": "BRIDGE"}
_QUAD = ("NW", "NE", "SW", "SE")
_itspe_cache: dict[str, Any] = {"url": None, "at": 0.0}


def _coord(v):
    """A latitude or longitude at full precision (two decimals is a kilometre out)."""
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


class PublicRecordsError(Exception):
    pass


# ── helpers ───────────────────────────────────────────────────────────────────────────────

def ssl_key(ssl: str | None) -> str:
    """'0348    0834' / '0348 0834' -> '03480834': SSLs are written with varying spaces."""
    return re.sub(r"\s+", "", str(ssl or "")).upper()


def ssl_parts(ssl: str) -> tuple[str, str, str]:
    """(square, suffix, lot) from an SSL as written ('0348    0834', '5047N 0012')."""
    s = str(ssl).upper().strip()
    m = re.match(r"^(?:PAR\s*)?(\d{4})\s*([A-Z]?)\s+(\d{4})$", s) or re.match(r"^(\d{4})([A-Z]?)(\d{4})$", s.replace(" ", ""))
    if not m:
        raise PublicRecordsError(f"A DC SSL is a 4-digit square, an optional suffix letter and a 4-digit lot; got {ssl!r}.")
    return m.group(1), m.group(2), m.group(3)


def ssl_where(ssl: str, field: str = "SSL") -> str:
    sq, suf, lot = ssl_parts(ssl)
    return f"{field} LIKE '%{sq}%{suf}%{lot}%'" if suf else f"{field} LIKE '%{sq}%{lot}%'"


def holds_ssl(value: Any, ssl: str) -> bool:
    """A row's SSL field names this lot - it may list several ('0348 0832; 0348 0834')."""
    want = ssl_key(ssl)
    return any(ssl_key(part) == want for part in str(value or "").split(";"))


def normalise_address(address: str) -> str:
    """'1001 Pennsylvania Ave NW, Washington, DC 20004' -> '1001 PENNSYLVANIA AVENUE NW' (Address Points' form)."""
    s = re.sub(r"[.,#]", " ", str(address).upper())
    s = re.sub(r"\b(WASHINGTON|DISTRICT OF COLUMBIA)\b.*$", "", s)
    s = re.sub(r"\bDC\b.*$", "", s)
    words = [_ABBR.get(w, w) for w in s.split()]
    out = []
    for w in words:
        out.append(w)
        if w in _QUAD:
            break
    return " ".join(out).strip()


def _n(v: Any) -> float | None:
    try:
        return round(float(v), 2) if v not in (None, "", "Not Available", "NA") else None
    except (TypeError, ValueError):
        return None


def _epoch(v: Any) -> str | None:
    """ArcGIS dates are epoch milliseconds; the tax extract writes ISO text."""
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v / 1000, tz=timezone.utc).date().isoformat()
    s = str(v)
    return s[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", s) else None


async def _query(client: httpx.AsyncClient, layer_url: str, where: str, *, fields: str = "*",
                 order: str | None = None, limit: int = 1000) -> list[dict[str, Any]]:
    params = {"where": where, "outFields": fields, "returnGeometry": "false", "f": "json",
              "resultRecordCount": str(limit)}
    if order:
        params["orderByFields"] = order
    resp = await client.get(f"{layer_url}/query", params=params, headers={"User-Agent": _UA})
    if resp.status_code >= 400:
        raise PublicRecordsError(f"{layer_url.rsplit('/', 3)[-3]} answered HTTP {resp.status_code}")
    body = resp.json()
    if "error" in body:
        raise PublicRecordsError(f"query refused: {body['error'].get('message')} {body['error'].get('details') or ''}"[:200])
    return [f.get("attributes") or {} for f in body.get("features") or []]


# ── finding the building ──────────────────────────────────────────────────────────────────

async def find(client: httpx.AsyncClient, *, address: str | None = None, ssl: str | None = None) -> dict[str, Any] | None:
    """The SSL, address and coordinates for a DC address, or for an SSL as given."""
    if ssl:
        ssl_parts(ssl)
        rows = await _query(client, LAYERS["address_points"], ssl_where(ssl), limit=5)
        rows = [r for r in rows if holds_ssl(r.get("SSL"), ssl)] or rows
        r = rows[0] if rows else {}
        return {"parcel_id": r.get("SSL") or ssl, "label": r.get("ADDRESS"), "latitude": _coord(r.get("LATITUDE")),
                "longitude": _coord(r.get("LONGITUDE")), "ward": r.get("WARD"), "matched_from": "ssl"}
    norm = normalise_address(address or "")
    if not norm:
        return None
    q = norm.replace("'", "''")
    rows = await _query(client, LAYERS["address_points"], f"ADDRESS = '{q}'", limit=5)
    if not rows:
        num = norm.split()[0]
        rest = " ".join(norm.split()[1:2])
        rows = await _query(client, LAYERS["address_points"],
                            f"ADDRESS LIKE '{num.replace(chr(39), '')} {rest.replace(chr(39), '')}%'", limit=5)
    rows = [r for r in rows if r.get("SSL") and str(r.get("SSL")).strip()]
    if not rows:
        return None
    r = rows[0]
    return {"parcel_id": r.get("SSL"), "label": r.get("ADDRESS"), "latitude": _coord(r.get("LATITUDE")),
            "longitude": _coord(r.get("LONGITUDE")), "ward": r.get("WARD"), "matched_from": "address"}


# ── the registers ─────────────────────────────────────────────────────────────────────────

async def fetch_benchmarking(client: httpx.AsyncClient, *, ssl: str, **_: Any) -> dict[str, Any]:
    rows = [r for r in await _query(client, LAYERS["dc_benchmarking"], ssl_where(ssl), order="REPORTINGYEAR DESC", limit=60)
            if holds_ssl(r.get("SSL"), ssl)]
    years = [{"report_year": r.get("REPORTINGYEAR"), "status": r.get("REPORTSTATUS"), "property": r.get("PROPERTYNAME"),
              "property_type": r.get("PRIMARYPROPERTYTYPE_SELFSELECT"), "energy_star_score": _n(r.get("ENERGYSTARSCORE")),
              "site_eui_kbtu_ft2": _n(r.get("SITEEUI_KBTU_FT")), "ghg_tco2e": _n(r.get("TOTGHGEMISSIONS_METRICTONSCO2E")),
              "gross_floor_area_ft2": _n(r.get("REPORTEDBUILDINGGROSSFLOORAREA")),
              "enforcement_action": r.get("ENFORCEMENT_ACTION") or None} for r in rows]
    years.sort(key=lambda y: y["report_year"] or 0, reverse=True)
    latest = years[0] if years else None
    return {"summary": {"filings": len(years), "latest": latest,
                        "years_in_compliance": sum(1 for y in years if "compliance" in str(y["status"] or "").lower()
                                                   and "not" not in str(y["status"] or "").lower()),
                        "enforcement_actions": [y for y in years if y["enforcement_action"]][:5]},
            "records": years}


async def fetch_beps(client: httpx.AsyncClient, *, ssl: str, **_: Any) -> dict[str, Any]:
    rows = [r for r in await _query(client, LAYERS["dc_beps"], ssl_where(ssl), limit=20) if holds_ssl(r.get("SSL"), ssl)]
    recs = [{"property": r.get("PROPERTYNAME"), "property_group": r.get("BEPS_PROPERTY_GROUP"),
             "metric_type": r.get("BEPS_METRIC_TYPE"), "standard": _n(r.get("BEPS")),
             "building_metric": _n(r.get("PROPERTY_BEPS_METRIC")), "metric_year": r.get("PROPERTY_BEPS_METRIC_YEAR"),
             "distance_from_standard": r.get("DISTANCE_FROM_BEPS_ESTIMATED"),
             "performance_requirement": r.get("PERFORMANCE_REQUIREMENT_EST"),
             "meets_beps": r.get("MEETS_BEPS"), "compliance_pathway": r.get("APPROVED_COMPLIANCE_PATHWAY"),
             "updated": _epoch(r.get("LASTUPDATE"))} for r in rows]
    return {"summary": {"covered": bool(recs), "result": recs[0] if recs else None,
                        "meets": (("does not" not in str(recs[0]["meets_beps"]).lower()) if recs and recs[0]["meets_beps"] else None)},
            "records": recs}


async def _itspe_url(client: httpx.AsyncClient) -> str:
    if _itspe_cache["url"] and time.time() - _itspe_cache["at"] < 86400:
        return _itspe_cache["url"]
    url = ITSPE_FALLBACK
    try:
        resp = await client.get(CATALOGUE, params={"q": "Integrated Tax System Public Extract", "limit": "5"},
                                headers={"User-Agent": _UA})
        for f in (resp.json() or {}).get("features") or []:
            p = f.get("properties") or {}
            if str(p.get("title", "")).strip().lower() == "integrated tax system public extract" and p.get("url"):
                url = str(p["url"]).rstrip("/")
                url = url if re.search(r"/\d+$", url) else url + "/0"
                break
    except Exception as exc:  # noqa: BLE001 - the last known service still answers
        log.warning("public_records.dc_itspe_lookup_failed", error=str(exc)[:200])
    _itspe_cache.update(url=url, at=time.time())
    return url


async def fetch_tax(client: httpx.AsyncClient, *, ssl: str, **_: Any) -> dict[str, Any]:
    url = await _itspe_url(client)
    rows = [r for r in await _query(client, url, ssl_where(ssl), limit=5) if holds_ssl(r.get("SSL"), ssl)]
    if not rows:
        return {"summary": {"found": False}, "records": []}
    r = rows[0]
    rec = {"owner": r.get("OWNERNAME"), "care_of": r.get("CAREOFNAME"), "premise_address": r.get("PREMISEADD"),
           "property_type": r.get("PROPTYPE"), "land_area_ft2": _n(r.get("LANDAREA")),
           "assessment_usd": _n(r.get("NEWTOTAL") or r.get("ASSESSMENT")), "prior_assessment_usd": _n(r.get("OLDTOTAL")),
           "land_usd": _n(r.get("NEWLAND")), "improvements_usd": _n(r.get("NEWIMPR")),
           "tax_class": r.get("CLASSTYPE"), "tax_rate_pct": _n(r.get("TAXRATE")), "annual_tax_usd": _n(r.get("ANNUALTAX")),
           "balance_due_usd": _n(r.get("TOTBALAMT")), "last_payment": _epoch(r.get("LASTPAYDT")),
           "next_due": _epoch(r.get("DUEDATE1")), "amount_due_next": _n(r.get("AMTDUE1")),
           "last_sale_date": _epoch(r.get("SALEDATE")), "last_sale_price_usd": _n(r.get("SALEPRICE")),
           "sale_type": r.get("SALETYPE"), "deed_date": _epoch(r.get("DEEDDATE")), "mortgage_company": r.get("MORTGAGECO"),
           "extract_date": _epoch(r.get("EXTRACTDAT"))}
    change = None
    if rec["assessment_usd"] and rec["prior_assessment_usd"]:
        change = round(100 * (rec["assessment_usd"] - rec["prior_assessment_usd"]) / rec["prior_assessment_usd"], 1)
    return {"summary": {"found": True, **rec, "assessment_change_pct": change, "source_service": url.rsplit("/", 3)[-3]},
            "records": [rec]}


async def fetch_sales(client: httpx.AsyncClient, *, ssl: str, **_: Any) -> dict[str, Any]:
    rows = [r for r in await _query(client, LAYERS["dc_sales"], ssl_where(ssl), order="SALE_DATE DESC", limit=100)
            if holds_ssl(r.get("SSL"), ssl)]
    sales = [{"date": _epoch(r.get("SALE_DATE")), "price_usd": _n(r.get("SALE_PRICE")), "qualified": r.get("QUALIFIED"),
              "sale_code": r.get("SALE_CODE"), "current_owner": str(r.get("SALE_CURR_OWNER")) == "1"} for r in rows]
    sales.sort(key=lambda s: s["date"] or "", reverse=True)
    priced = [s for s in sales if s["price_usd"]]
    return {"summary": {"sales": len(sales), "latest": sales[0] if sales else None,
                        "latest_priced": priced[0] if priced else None},
            "records": sales[:LIST_LIMIT]}


async def _permit_layers(client: httpx.AsyncClient, today: date) -> list[tuple[int, str]]:
    resp = await client.get(LAYERS["permits_server"], params={"f": "json"}, headers={"User-Agent": _UA})
    layers = (resp.json() or {}).get("layers") or []
    want = {str(today.year), str(today.year - 1), str(today.year - 2)}
    return [(int(layer["id"]), layer["name"]) for layer in layers
            if any(y in str(layer.get("name", "")) for y in want) and "permit" in str(layer.get("name", "")).lower()]


async def fetch_permits(client: httpx.AsyncClient, *, ssl: str, today: date, **_: Any) -> dict[str, Any]:
    layers = await _permit_layers(client, today)
    found: list[dict[str, Any]] = []
    for lid, _name in layers:
        rows = await _query(client, f"{LAYERS['permits_server']}/{lid}", ssl_where(ssl), limit=500,
                            fields="PERMIT_ID,ISSUE_DATE,PERMIT_TYPE_NAME,PERMIT_SUBTYPE_NAME,APPLICATION_STATUS_NAME,DESC_OF_WORK,FEES_PAID,SSL")
        found += [r for r in rows if holds_ssl(r.get("SSL"), ssl)]
    seen: dict[str, dict[str, Any]] = {}
    for r in found:
        seen[r.get("PERMIT_ID") or str(len(seen))] = r
    permits = [{"permit": r.get("PERMIT_ID"), "issued": _epoch(r.get("ISSUE_DATE")), "type": r.get("PERMIT_TYPE_NAME"),
                "subtype": r.get("PERMIT_SUBTYPE_NAME"), "status": r.get("APPLICATION_STATUS_NAME"),
                "work": (r.get("DESC_OF_WORK") or "")[:200] or None, "fees_usd": _n(r.get("FEES_PAID"))} for r in seen.values()]
    permits.sort(key=lambda p: p["issued"] or "", reverse=True)
    by_status: dict[str, int] = {}
    by_subtype: dict[str, int] = {}
    for p in permits:
        by_status[p["status"] or "?"] = by_status.get(p["status"] or "?", 0) + 1
        by_subtype[p["subtype"] or "?"] = by_subtype.get(p["subtype"] or "?", 0) + 1
    return {"summary": {"permits": len(permits), "years_read": sorted({n[-4:] for _, n in layers}),
                        "by_status": by_status, "by_subtype": by_subtype},
            "records": permits[:LIST_LIMIT]}


FETCH = {"dc_benchmarking": fetch_benchmarking, "dc_beps": fetch_beps, "dc_tax": fetch_tax,
         "dc_sales": fetch_sales, "dc_permits": fetch_permits}


async def fetch_all(ids: dict[str, Any], today: date, sources: tuple[str, ...] = SOURCES
                    ) -> list[tuple[str, dict[str, Any] | None, str | None]]:
    ssl = ids.get("parcel_id")
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        async def one(src: str) -> tuple[str, dict[str, Any] | None, str | None]:
            try:
                return src, await FETCH[src](client, ssl=ssl, today=today), None
            except Exception as exc:  # noqa: BLE001 - one register down never empties the others
                log.warning("public_records.fetch_failed", source=src, error=str(exc)[:200])
                return src, None, str(exc)[:300]
        return list(await asyncio.gather(*(one(s) for s in sources if s in FETCH)))
