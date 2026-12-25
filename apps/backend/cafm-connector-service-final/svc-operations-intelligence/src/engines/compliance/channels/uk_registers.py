"""UK official registers that answer by number, for a vendor or a building (25 Dec 2026).

    companies_house   vendor     the company exists and is active          free key needed
    waste_carrier     vendor     registered to carry waste (England)       no key
    nhs_ods           building   the NHS organisation or site is active    no key
    food_hygiene      building   the food business and its rating          no key

Each check answers {status, message, evidence} and never raises. A register that is down, or a
key that is missing or refused, is its own status: neither says anything about the firm.

A vendor is "confirmed" when the register's name is the vendor's own. A building has no name to
compare (Tesco at PE13 3QR may or may not be in it), so its record is only "listed", with the
name and postcode for a person to compare.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Any

import httpx

from ....config import settings
from ....core.logging import get_logger
from .au_registers import _name_key

log = get_logger(__name__)

TIMEOUT_S = 15.0
_UA = "Mozilla/5.0 (compatible; reader)"

#: kind: what it is saved against. hint: what the number looks like, for the screen.
REGISTERS: dict[str, dict[str, str]] = {
    "companies_house": {
        "kind": "vendor", "label": "Company number", "source": "Companies House",
        "hint": "8 characters, such as 00445790",
        "page": "https://find-and-update.company-information.service.gov.uk/company/{n}"},
    "waste_carrier": {
        "kind": "vendor", "label": "Waste carrier number", "source": "Environment Agency",
        "hint": "Starts with CBDU or CBDL",
        "page": "https://environment.data.gov.uk/public-register/waste-carriers-brokers/registration/{n}"},
    "nhs_ods": {
        "kind": "building", "label": "NHS code", "source": "NHS organisation codes",
        "hint": "Letters and digits, such as RJ1",
        "page": "https://www.odsdatasearchandexport.nhs.uk/"},
    "food_hygiene": {
        "kind": "building", "label": "Food hygiene ID", "source": "Food Standards Agency",
        "hint": "Digits only, from the rating page",
        "page": "https://ratings.food.gov.uk/business/{n}"},
}

_SHAPE = {
    "companies_house": re.compile(r"^(?:\d{8}|[A-Z]{2}\d{6}|R\d{7})$"),
    "waste_carrier": re.compile(r"^CBD[UL]\d{1,7}$"),
    "nhs_ods": re.compile(r"^[A-Z0-9]{3,10}$"),
    "food_hygiene": re.compile(r"^[1-9]\d{0,8}$"),
}


def clean_number(register: str, value: Any) -> str | None:
    """The number as the register writes it, or None when it cannot be one. Everything that
    reaches an address below has been through here, so nothing else can be put into one."""
    n = re.sub(r"[\s.\-/]", "", str(value or "")).upper()
    if register == "companies_house" and n.isdigit():
        n = n.zfill(8)
    shape = _SHAPE.get(register)
    return n if shape and shape.match(n) else None


def page_url(register: str, number: str) -> str:
    page = REGISTERS[register]["page"]
    return page.format(n=number)


def _day(value: Any) -> str:
    try:
        return f"{date.fromisoformat(str(value)[:10]):%d %b %Y}".lstrip("0")
    except ValueError:
        return str(value or "")


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _out(status: str, message: str, **evidence: Any) -> dict[str, Any]:
    return {"status": status, "message": message,
            "evidence": {k: v for k, v in evidence.items() if v not in (None, "")}}


def _held(ours: str | None, theirs: str, good: str, **evidence: Any) -> dict[str, Any]:
    """Confirmed when the register's name is our vendor's name, word for word."""
    if theirs and ours and _name_key(ours) != _name_key(theirs):
        return _out("name_differs", f"This number belongs to {theirs}, not {ours}", name=theirs, **evidence)
    return _out("confirmed", good, name=theirs, **evidence)


def _companies_house(n: str, body: dict[str, Any], ours: str | None) -> dict[str, Any]:
    name, state = str(body.get("company_name") or ""), str(body.get("company_status") or "").lower()
    if state not in ("active", "open"):
        return _out("not_active", f"{name} is {state.replace('-', ' ') or 'not active'} at Companies House",
                    name=name, register_status=state)
    return _held(ours, name, f"{name} is active at Companies House", register_status=state)


def _waste_carrier(n: str, body: dict[str, Any], ours: str | None) -> dict[str, Any]:
    items = body.get("items") or []
    item = items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else {}
    if not str(item.get("@id") or "").upper().endswith("/" + n):
        return _out("unavailable", "The Environment Agency's answer could not be read")
    holder = item.get("holder") if isinstance(item.get("holder"), dict) else {}
    site = holder.get("hasSite") if isinstance(holder.get("hasSite"), dict) else {}
    address = site.get("siteAddress") if isinstance(site.get("siteAddress"), dict) else {}
    name = str(holder.get("name") or address.get("organization_name") or "").strip()
    ends = str(item.get("expiryDate") or "")[:10]
    if ends and ends < _today().isoformat():
        return _out("not_active", f"{name or 'This registration'} was registered until {_day(ends)}",
                    name=name, expires=ends)
    until = f" until {_day(ends)}" if ends else ""
    return _held(ours, name, f"{name or 'This number'} is registered to carry waste{until}", expires=ends)


def _nhs_ods(n: str, body: dict[str, Any], ours: str | None) -> dict[str, Any]:
    org = body.get("Organisation") if isinstance(body.get("Organisation"), dict) else {}
    name, state = str(org.get("Name") or ""), str(org.get("Status") or "")
    where = ((org.get("GeoLoc") or {}).get("Location") or {}).get("PostCode") or ""
    if not name:
        return _out("unavailable", "The NHS answer could not be read")
    if state.lower() != "active":
        return _out("not_active", f"{name} is {state.lower() or 'not active'} in the NHS list", name=name, postcode=where)
    return _out("listed", f"{name}{', ' + where if where else ''} is active in the NHS list", name=name, postcode=where)


def _food_hygiene(n: str, body: dict[str, Any], ours: str | None) -> dict[str, Any]:
    if str(body.get("FHRSID") or "") != n:
        return _out("unavailable", "The food rating answer could not be read")
    name, rating = str(body.get("BusinessName") or ""), str(body.get("RatingValue") or "")
    where = str(body.get("PostCode") or "")
    seen = {"name": name, "postcode": where, "rating": rating, "rated_on": str(body.get("RatingDate") or "")[:10]}
    who = f"{name}{', ' + where if where else ''}"
    if rating.isdigit():
        said = f"{who} is rated {rating} out of 5, inspected {_day(seen['rated_on'])}"
        return _out("low_rating" if int(rating) <= 2 else "listed", said, **seen)
    return _out("listed", f"{who} is on the food register: {re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', rating).lower()}", **seen)


_READ = {
    "companies_house": ("https://api.company-information.service.gov.uk/company/{n}", _companies_house),
    "waste_carrier": ("https://environment.data.gov.uk/public-register/waste-carriers-brokers/registration/{n}.json", _waste_carrier),
    "nhs_ods": ("https://directory.spineservices.nhs.uk/ORD/2-0-0/organisations/{n}", _nhs_ods),
    "food_hygiene": ("https://api.ratings.food.gov.uk/Establishments/{n}", _food_hygiene),
}


async def check(register: str, number: str, *, name: str | None = None,
                client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """What the register says about this number today. `name` is our vendor's, to compare."""
    n = clean_number(register, number)
    source = REGISTERS[register]["source"]
    if not n:
        return _out("not_found", f"That is not a {source} number")
    auth = None
    if register == "companies_house":
        key = (settings.companies_house_api_key or "").strip()
        if not key:
            return _out("needs_key", "Hoistra is waiting for its Companies House key")
        auth = (key, "")
    address, read = _READ[register]
    own = client is None
    http = client or httpx.AsyncClient(timeout=TIMEOUT_S, headers={"User-Agent": _UA})
    try:
        resp = await http.get(address.format(n=n), headers={"Accept": "application/json", "x-api-version": "2"},
                              **({"auth": auth} if auth else {}))
        if resp.status_code == 404:
            return _out("not_found", f"{source} has no record of {n}")
        if resp.status_code in (401, 403) and auth:
            return _out("needs_key", f"{source} refused Hoistra's key")
        resp.raise_for_status()
        return read(n, resp.json(), name)
    except Exception as exc:  # noqa: BLE001 — a register that is down is "not checked", never a finding
        log.warning("uk_registers.unavailable", register=register, error=str(exc)[:200])
        return _out("unavailable", f"{source} did not answer. Try again later")
    finally:
        if own:
            await http.aclose()
