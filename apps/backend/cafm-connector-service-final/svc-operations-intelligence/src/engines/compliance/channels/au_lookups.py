"""Two Australian services that answer by number with a free key (28 Dec 2026).

    New South Wales licences   api.onegov.nsw.gov.au   NSW_API_KEY + NSW_API_SECRET
        four registers, one account subscribed to each: trades, security, asbestos and
        demolition, high risk work. 2,500 checks a month are free.
    ABN Lookup                 abr.business.gov.au     ABN_LOOKUP_GUID

Written from the services' own published specifications. Without a key neither is asked and
neither is offered: the certificate keeps its link and a person looks it up, as before.

Same rules as au_registers.py: each check answers {outcome, evidence} and never raises; only a
clean match is a yes; a service that is down, or refuses the key, says nothing about the firm.
What is kept from an answer is the holder's name, status, dates and classes. The registers also
hand out addresses and birth dates; those are never stored.
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx

from ....config import settings
from ....core.logging import get_logger
from ..register_links import abn_url, clean_abn, link_for, state_code
from ..verification_sources import normalize_country
from .au_registers import _day, _digits, _name_key, qbcc_applies

log = get_logger(__name__)

TIMEOUT_S = 10.0
_UA = "Mozilla/5.0 (compatible; reader)"

NSW_HOST = "https://api.onegov.nsw.gov.au"
NSW_SOURCE = "NSW Government licence register, api.nsw.gov.au"
ABN_API = "https://abr.business.gov.au/json/AbnDetails.aspx"
ABN_SOURCE = "ABN Lookup, Australian Business Register"
ABN_TYPE = "AU_ABN_REGISTRATION"

#: register: the path of the NSW service. work: what the licence must be for, looked for in the
#: type and classes the register gives. The registers are shared (asbestos with demolition,
#: a guard's licence with a firm's), so a number alone does not say it is the right licence.
#: person: the licence is a worker's, so the vendor's name is not the one to compare.
NSW_TYPES: dict[str, dict[str, Any]] = {
    "AU_BUILDING_CONTRACTOR_LICENCE": {"register": "tradesregister"},
    "AU_ELECTRICAL_CONTRACTOR_LICENCE": {"register": "tradesregister", "work": r"electric"},
    "AU_PLUMBING_GASFITTING_LICENCE": {"register": "tradesregister", "work": r"plumb|drain|gas"},
    "AU_ASBESTOS_REMOVAL_LICENCE": {"register": "asbestosregister", "work": r"asbestos"},
    "AU_SECURITY_MASTER_LICENCE": {"register": "securityregister", "work": r"master"},
    "AU_SECURITY_OPERATIVE_LICENCE": {"register": "securityregister", "work": r"^(?!.*\bmaster\b)", "person": True},
    "AU_HIGH_RISK_WORK_LICENCE": {"register": "hrwregister", "person": True},
}


def nsw_ready() -> bool:
    return bool(settings.nsw_api_key.strip() and settings.nsw_api_secret.strip())


def abn_ready() -> bool:
    return bool(settings.abn_lookup_guid.strip())


def _code(value: Any) -> str:
    return str(value or "").strip().upper()


def nsw_applies(code: Any, country: Any, state: Any) -> bool:
    return (nsw_ready() and normalize_country(country) == "AU" and state_code(state, "AU") == "NSW"
            and _code(code) in NSW_TYPES)


def abn_applies(code: Any, country: Any) -> bool:
    return abn_ready() and normalize_country(country) == "AU" and _code(code) == ABN_TYPE


def reads_itself(code: Any, country: Any, state: Any) -> bool:
    """True where the platform looks this certificate up itself, so the row offers Check now."""
    return qbcc_applies(code, country, state) or nsw_applies(code, country, state) or abn_applies(code, country)


def _answer(outcome: str, message: str, evidence: dict[str, Any]) -> dict[str, Any]:
    return {"outcome": outcome, "evidence": {
        **{k: v for k, v in evidence.items() if v not in (None, "", [])}, "message": message}}


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT_S, headers={"User-Agent": _UA})


class _Refused(Exception):
    """The service refused the key, or the account is not subscribed to this register."""


# ── New South Wales ───────────────────────────────────────────────────────────

_NSW_LEAD = re.compile(r"^(?:NSW|LICEN[CS]E|LIC|NUMBER|NO)(?![A-Z])[\s.:#\-]*")
_NSW_SHAPE = re.compile(r"^[A-Z]{0,4}\d{3,10}[A-Z]{0,2}$")


def nsw_number(value: Any) -> str | None:
    """"Lic No. 123456C" -> "123456C"; None for anything that is not one, our own references
    (AU_..._LICENCE-SY-45) among them."""
    n = str(value or "").strip().upper()
    while (short := _NSW_LEAD.sub("", n, count=1)) != n:
        n = short
    n = re.sub(r"\s+", "", n)
    return n if _NSW_SHAPE.match(n) else None


#: One token serves every register for about 12 hours. Kept in memory only, never logged.
_token: dict[str, Any] = {"for": None, "value": None, "until": 0.0}
_token_lock = asyncio.Lock()


async def _nsw_token(http: httpx.AsyncClient, *, fresh: bool = False) -> str:
    key, secret = settings.nsw_api_key.strip(), settings.nsw_api_secret.strip()
    async with _token_lock:
        if not fresh and _token["value"] and _token["for"] == (key, secret) and time.monotonic() < _token["until"]:
            return _token["value"]
        basic = base64.b64encode(f"{key}:{secret}".encode()).decode()
        resp = await http.get(f"{NSW_HOST}/oauth/client_credential/accesstoken",
                              params={"grant_type": "client_credentials"},
                              headers={"Authorization": f"Basic {basic}"})
        if resp.status_code in (400, 401, 403):
            raise _Refused
        resp.raise_for_status()
        body = resp.json()
        value = str(body.get("access_token") or "")
        if not value:
            raise ValueError("no token in the answer")
        try:
            lasts = int(body.get("expires_in") or 0)
        except (TypeError, ValueError):
            lasts = 0
        _token.update({"for": (key, secret), "value": value, "until": time.monotonic() + max(0, lasts - 300)})
        return value


async def _nsw_rows(http: httpx.AsyncClient, register: str, number: str) -> tuple[list[dict[str, Any]], str]:
    async def ask(token: str) -> httpx.Response:
        return await http.get(f"{NSW_HOST}/{register}/v1/verify", params={"licenceNumber": number},
                              headers={"Authorization": f"Bearer {token}", "apikey": settings.nsw_api_key.strip()})
    token = await _nsw_token(http)
    resp = await ask(token)
    if resp.status_code == 401:      # the token ran out early
        token = await _nsw_token(http, fresh=True)
        resp = await ask(token)
    if resp.status_code in (401, 403):
        raise _Refused
    if resp.status_code == 404:
        return [], token
    resp.raise_for_status()
    body = resp.json()
    if not isinstance(body, list):
        raise ValueError("not a list of licences")
    # The service matches on part of a number too; only this very licence is ours to report.
    return [r for r in body if isinstance(r, dict)
            and re.sub(r"\s+", "", str(r.get("licenceNumber") or "")).upper() == number], token


async def _nsw_holder_abn(http: httpx.AsyncClient, register: str, licence_id: Any, token: str) -> str:
    """The holder's ABN, or ACN, from the licence's own record; "" when it cannot be read."""
    try:
        resp = await http.get(f"{NSW_HOST}/{register}/v1/details", params={"licenceid": str(licence_id)},
                              headers={"Authorization": f"Bearer {token}", "apikey": settings.nsw_api_key.strip()})
        resp.raise_for_status()
        held = (resp.json() or {}).get("licenceDetail") or {}
        return _digits(held.get("licenceeABN")) or _digits(held.get("licenceeACN"))
    except Exception as exc:  # noqa: BLE001 — without it the names are compared, by a person
        log.warning("nsw_licence.holder_unreadable", error=type(exc).__name__)
        return ""


def _iso(value: Any) -> str | None:
    """2027-06-30 from either way the services write a day; None when it is neither."""
    s = str(value or "").strip()
    for shape, size in (("%Y-%m-%d", 10), ("%d/%m/%Y", 10)):
        try:
            return datetime.strptime(s[:size], shape).date().isoformat()
        except ValueError:
            continue
    return None


def _today() -> date:
    return (datetime.now(timezone.utc) + timedelta(hours=10)).date()


def _nsw_state(row: dict[str, Any]) -> str:
    said = str(row.get("status") or "").strip().lower()
    if "suspend" in said:
        return "suspended"
    if "cancel" in said or "revoke" in said:
        return "cancelled"
    ends = _iso(row.get("expiryDate"))
    if said not in ("current", "active") or (ends and ends < _today().isoformat()):
        return "not_active"
    return "current"


async def check_nsw(*, code: Any, number: Any, name: str | None, abn: str | None = None,
                    client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """outcome: confirmed | name_differs | no_name | other_licence | suspended | cancelled |
    not_active | not_found | bad_number | unavailable | refused."""
    kind, num = NSW_TYPES[_code(code)], nsw_number(number)
    evidence: dict[str, Any] = {"source_name": NSW_SOURCE, "licence_number": num,
                                "source_url": (link_for(_code(code), "AU", "NSW") or {}).get("url")}
    if not num:
        return _answer("bad_number", "The number on this certificate is not a NSW licence number", evidence)
    http = client or _client()
    try:
        rows, token = await _nsw_rows(http, kind["register"], num)
        if not rows:
            return _answer("not_found", f"Licence {num} is not on the NSW register. Check the number", evidence)
        # The same number can have more than one row; the one in force speaks for it.
        row = next((r for r in rows if _nsw_state(r) == "current"), rows[0])
        state, holder = _nsw_state(row), str(row.get("licensee") or row.get("licenceName") or "").strip()
        ends = _iso(row.get("expiryDate"))
        what = " ".join(str(row.get(k) or "") for k in ("licenceType", "categories", "classes")).strip()
        evidence.update({"register_name": holder, "register_status": str(row.get("status") or "").strip(),
                         "expires": ends, "licence_type": str(row.get("licenceType") or "").strip(),
                         "licence_classes": str(row.get("classes") or row.get("categories") or "").strip()[:300]})
        held = f"Licence {num} is held by {holder or 'a holder the register does not name'}"
        if state in ("suspended", "cancelled"):
            return _answer(state, f"{held}. The NSW register shows it as {evidence['register_status'].lower()}", evidence)
        if state == "not_active":
            said = (f"it ended on {_day(ends)}" if ends and ends < _today().isoformat()
                    else f"the register shows it as {evidence['register_status'].lower() or 'not current'}")
            return _answer("not_active", f"{held}, but {said}", evidence)
        if kind.get("work") and what and not re.search(kind["work"], what, re.I):
            return _answer("other_licence", f"{held}, but it is for something else: {what[:120]}", evidence)
        until = f" until {_day(ends)}" if ends else ""
        good = f"Licence {num} is current{until} and held by {holder}"
        if kind.get("person"):
            return _answer("no_name", f"{good}. Compare this name with the worker on the certificate", evidence)
        theirs = [holder, str(row.get("licenceName") or ""),
                  *re.split(r"[;|\n]", str(row.get("businessNames") or ""))]
        if _name_key(name) and _name_key(name) in [_name_key(t) for t in theirs if _name_key(t)]:
            return _answer("confirmed", good, evidence)
        if abn and row.get("licenceID"):
            found = await _nsw_holder_abn(http, kind["register"], row["licenceID"], token)
            if found and found in (abn, abn[2:]):
                return _answer("confirmed", f"{good}, with the same ABN", evidence)
        if not _name_key(name):
            return _answer("no_name", f"{good}. This certificate names no firm to compare", evidence)
        return _answer("name_differs", f"{held}, not {name}", {**evidence, "our_name": name})
    except _Refused:
        log.warning("nsw_licence.key_refused", register=kind["register"])
        return _answer("refused", "The NSW service refused our key for this register. "
                                  "Check that the account is subscribed to it", evidence)
    except Exception as exc:  # noqa: BLE001 — a register that is down is "not checked", never a finding
        log.warning("nsw_licence.unavailable", register=kind["register"], error=type(exc).__name__)
        return _answer("unavailable", "The NSW register did not answer. Try again later", evidence)
    finally:
        if client is None:
            await http.aclose()


# ── ABN Lookup ────────────────────────────────────────────────────────────────

async def check_abn(*, number: Any, name: str | None,
                    client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """outcome: confirmed | name_differs | no_name | not_active | not_found | bad_number |
    unavailable | refused."""
    abn = clean_abn(number)
    evidence: dict[str, Any] = {"source_name": ABN_SOURCE, "abn": abn, "source_url": abn_url(abn)}
    if not abn:
        return _answer("bad_number", "The number on this certificate is not a valid ABN", evidence)
    http = client or _client()
    try:
        resp = await http.get(ABN_API, params={"abn": abn, "callback": "callback",
                                               "guid": settings.abn_lookup_guid.strip()})
        resp.raise_for_status()
        m = re.search(r"\{.*\}", resp.text, re.S)      # callback({...})
        body = json.loads(m.group(0)) if m else None
        if not isinstance(body, dict):
            raise ValueError("not an answer")
    except Exception as exc:  # noqa: BLE001 — the error can carry the address, and the address the key
        log.warning("abn_lookup.unavailable", error=type(exc).__name__)
        return _answer("unavailable", "ABN Lookup did not answer. Try again later", evidence)
    finally:
        if client is None:
            await http.aclose()

    said = str(body.get("Message") or "").strip()
    if "guid" in said.lower():
        log.warning("abn_lookup.key_refused")
        return _answer("refused", "ABN Lookup refused our access code", evidence)
    if _digits(body.get("Abn")) != abn:
        # An answer with no reason given is not a finding about the business.
        if said and re.search(r"no record|not (?:a )?valid|not found", said, re.I):
            return _answer("not_found", "This ABN is not on the Australian Business Register", evidence)
        return _answer("unavailable", "ABN Lookup's answer could not be read", evidence)
    holder = str(body.get("EntityName") or "").strip()
    trading = [str(b) for b in body.get("BusinessName") or [] if b] if isinstance(body.get("BusinessName"), list) else []
    status, since = str(body.get("AbnStatus") or "").strip(), _iso(body.get("AbnStatusEffectiveFrom"))
    evidence.update({"register_name": holder, "register_status": status, "business_names": trading[:10],
                     "gst_from": _iso(body.get("Gst")), "entity_type": str(body.get("EntityTypeName") or "")})
    if status.lower() != "active":
        return _answer("not_active", f"This ABN belongs to {holder} and is {status.lower() or 'not active'}"
                       + (f" since {_day(since)}" if since else ""), evidence)
    gst = "registered for GST" if evidence["gst_from"] else "not registered for GST"
    good = f"{holder} is active on ABN Lookup and {gst}"
    if not _name_key(name):
        return _answer("no_name", f"{good}. There is no name here to compare", evidence)
    if _name_key(name) in [_name_key(t) for t in (holder, *trading)]:
        return _answer("confirmed", good, evidence)
    return _answer("name_differs", f"This ABN belongs to {holder}, not {name}", {**evidence, "our_name": name})
