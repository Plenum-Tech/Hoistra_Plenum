"""Queensland's building licence register, read by licence number (25 Dec 2026).

QBCC publishes three lists on data.qld.gov.au (free, no key; commercial use allowed with the
source named). Its own notes say what each one is:
- the main list is today's register: every licence not cancelled, SUSPENDED ONES INCLUDED;
- the other two are events since 1 July (the financial year), not today's status: a licence
  stays there after it is reinstated, and one suspended before 1 July is not there at all.
So a match proves the licence exists and whose it is, never that it is in force today, and a
suspension found is "recorded on that day", for a person to open the register about. If any
list cannot be read there is no answer: a missing list must not read as "nothing recorded".
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx

from ....core.logging import get_logger
from ..register_links import state_code
from ..verification_sources import normalize_country

log = get_logger(__name__)

QBCC_API = "https://www.data.qld.gov.au/api/3/action/datastore_search"
QBCC_LISTS = {
    "licensed": "25608781-b28c-44f8-8545-0ab18d84082f",
    "suspended": "6b17df01-f939-4639-99b1-16bc4ed468a6",
    "cancelled": "cf1a4b7a-f9e0-448f-83d1-6379e1ce71a2",
}
QBCC_SOURCE = "Queensland Building and Construction Commission, data.qld.gov.au"
QBCC_SEARCH = "https://my.qbcc.qld.gov.au/myQBCC/s/qbcc-licensee-register"
TIMEOUT_S = 8.0

#: The types whose Queensland licence is on this register. True where every licence of the type
#: is: for the others a number that is missing may be a worker's own licence, kept elsewhere.
QBCC_TYPES = {
    "AU_BUILDING_CONTRACTOR_LICENCE": True,
    "AU_PLUMBING_GASFITTING_LICENCE": False,
    "AU_FIRE_PROTECTION_ACCREDITATION": False,
}


def qbcc_applies(code: Any, country: Any, state: Any) -> bool:
    """True for a Queensland certificate of a type this register holds."""
    return (normalize_country(country) == "AU" and state_code(state, "AU") == "QLD"
            and str(code or "").strip().upper() in QBCC_TYPES)


_NUMBER_RE = re.compile(r"^(?:QBCC|BSA|LICEN[CS]E|LIC|NUMBER|NO|[\s.:#\-])*(\d{4,9})$", re.I)
_COMPANY_WORDS = {"pty", "ltd", "limited", "proprietary", "the", "co", "company", "inc", "trust",
                  "trustee", "for", "as", "plc", "llp"}


def licence_number(value: Any) -> str | None:
    """"QBCC Lic No. 1091096" -> "1091096"; None for anything that is not a QBCC number."""
    m = _NUMBER_RE.match(str(value or "").strip())
    return m.group(1).lstrip("0") or None if m else None


def _digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _day(iso: str) -> str:
    """2026-11-29 -> 29 Nov 2026, as every other date on the page is written."""
    try:
        return f"{date.fromisoformat(iso):%d %b %Y}".lstrip("0")
    except ValueError:
        return iso


def _year_start() -> str:
    """The day the two event lists begin: the last 1 July in Queensland (UTC+10, no summer time)."""
    now = (datetime.now(timezone.utc) + timedelta(hours=10)).date()
    return f"1 July {now.year if now.month >= 7 else now.year - 1}"


def _recorded(num: str, holder: str, kind: str, day: str, listed: bool) -> str:
    what = "suspension" if kind == "suspended" else "cancellation"
    said = f"Queensland recorded a {what} of licence {num} ({holder})" + (f" on {_day(day)}" if day else "")
    if not listed:
        return said + ". It is no longer on the current register"
    return said + ". It is still on the register, so open it to see today's status"


def _name_key(name: Any) -> list[str]:
    words = re.sub(r"[^a-z0-9 ]", "", str(name or "").lower().replace("&", " and ").replace("-", " ")).split()
    return sorted(w for w in words if w not in _COMPANY_WORDS)


def same_firm(row: dict[str, Any], *, name: str | None, abn: str | None) -> bool:
    """The register's licensee is the firm on our certificate: same ABN or ACN, or same name.

    A company's ABN ends in its ACN, so either one settles it. Without a number the names must
    be the same words; a near miss is a person's call, not this function's.
    """
    if abn:
        if _digits(row.get("ABN")) == abn or (_digits(row.get("ACN")) and _digits(row.get("ACN")) == abn[2:]):
            return True
    ours = _name_key(name)
    return bool(ours) and ours == _name_key(row.get("Licensee Name"))


async def _read_list(client: httpx.AsyncClient, resource: str, number: str) -> list[dict[str, Any]]:
    resp = await client.get(QBCC_API, params={
        "resource_id": resource, "filters": json.dumps({"Licence Number": number}), "limit": 50})
    resp.raise_for_status()
    body = resp.json()
    if not body.get("success"):
        raise ValueError("the register answered without success")
    # The filter is the register's own; checked again so an ignored filter can never pass off
    # somebody else's licence as this one.
    return [r for r in (body.get("result") or {}).get("records") or []
            if str(r.get("Licence Number") or "").strip() == number]


async def check_qbcc(*, number: Any, name: str | None, abn: str | None = None,
                     client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """{outcome, evidence}. outcome: confirmed | name_differs | no_name | suspended | cancelled |
    not_found | bad_number | unavailable. Never raises."""
    num = licence_number(number)
    evidence: dict[str, Any] = {"source_name": QBCC_SOURCE, "source_url": QBCC_SEARCH,
                                "licence_number": num}
    if not num:
        return {"outcome": "bad_number", "evidence": {
            **evidence, "message": "The number on this certificate is not a Queensland licence number"}}
    own = client is None
    http = client or httpx.AsyncClient(timeout=TIMEOUT_S, headers={"User-Agent": "Mozilla/5.0 (compatible; reader)"})
    try:
        keys = list(QBCC_LISTS)
        rows = dict(zip(keys, await asyncio.gather(*(_read_list(http, QBCC_LISTS[k], num) for k in keys))))
    except Exception as exc:  # noqa: BLE001 — a register that is down is "not checked", never a finding
        log.warning("qbcc.unavailable", error=str(exc)[:200])
        return {"outcome": "unavailable", "evidence": {
            **evidence, "message": "The Queensland register did not answer. Try again later"}}
    finally:
        if own:
            await http.aclose()

    found = rows["cancelled"] or rows["suspended"] or rows["licensed"]
    if not found:
        return {"outcome": "not_found", "evidence": {
            **evidence, "message": f"Licence {num} is not on the Queensland register. "
                                   "Check the number; it may also have been cancelled"}}
    holder = str(found[0].get("Licensee Name") or "").strip()
    evidence["register_name"] = holder
    evidence["licence_classes"] = sorted({str(r.get("Licence Class Type")) for r in found if r.get("Licence Class Type")})
    for kind in ("cancelled", "suspended"):
        if rows[kind]:
            day = max(str(r.get("Status Date") or "")[:10] for r in rows[kind])
            evidence["register_status"], evidence["register_status_date"] = kind, day or None
            return {"outcome": kind, "evidence": {
                **evidence, "message": _recorded(num, holder, kind, day, bool(rows["licensed"]))}}
    evidence["register_status"] = "licensed"
    if any(same_firm(r, name=name, abn=abn) for r in found):
        return {"outcome": "confirmed", "evidence": {
            **evidence, "message": f"Licence {num} is on the register and held by {holder}. "
                                   f"No suspension or cancellation recorded since {_year_start()}"}}
    if not _name_key(name):
        return {"outcome": "no_name", "evidence": {
            **evidence, "message": f"Licence {num} is held by {holder}. This certificate names no firm to compare"}}
    return {"outcome": "name_differs", "evidence": {
        **evidence, "our_name": name,
        "message": f"Licence {num} is held by {holder}, not {name}"}}
