"""Where a certificate can be checked online: the page for its type AND its state (25 Dec 2026).

The country pack holds one address per certificate type. Australian licensing is by state, so
that one address sent every Victoria and Queensland certificate to a New South Wales page, and
six addresses in the UK and Australian packs no longer opened at all.
``reference/register_links.json`` holds one row per place instead, with what a match on that
page proves — the certificate itself, or only the firm or insurer.

A type listed here is answered from here alone. When the page for its state is not known the
answer is "no page", with what to do instead: never another state's page.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from .verification_sources import normalize_country

LINKS_PATH = Path(__file__).resolve().parents[2] / "reference" / "register_links.json"

ABN_LOOKUP = "https://abr.business.gov.au/ABN/View?abn="

_AU_CODES = {
    "new south wales": "NSW", "victoria": "VIC", "queensland": "QLD",
    "western australia": "WA", "south australia": "SA", "tasmania": "TAS",
    "australian capital territory": "ACT", "northern territory": "NT",
}
_AU_SHORT = {v.lower(): v for v in _AU_CODES.values()}


@lru_cache(maxsize=1)
def _links() -> dict[str, Any]:
    return json.loads(LINKS_PATH.read_text(encoding="utf-8"))


def state_code(state: Any, country: str | None) -> str | None:
    """The state as the links file spells it: "Queensland" and "qld" are both QLD."""
    raw = re.sub(r"\s+", " ", str(state or "")).strip()
    if not raw:
        return None
    if normalize_country(country) == "AU":
        return _AU_CODES.get(raw.lower()) or _AU_SHORT.get(raw.lower()) or raw
    return raw.title()


def link_for(code: str | None, country: str | None, state: Any = None) -> dict[str, Any] | None:
    """{url, proves, enter, shows} for one certificate, or None for a type not listed here.

    ``url`` is None where no public page was found, or where the pages are per state and the
    certificate does not say which state it is for.
    """
    cc = normalize_country(country)
    rows = (_links().get(cc) or {}).get(str(code or "").strip().upper())
    if not rows:
        return None
    st = state_code(state, cc)
    picked = next((r for r in rows if r["states"] != "*" and st in r["states"]), None)
    if picked is None:
        picked = next((r for r in rows if r["states"] == "*"), None)
        # "Other states: nothing found" is an answer about a known state. With no state on the
        # certificate one of the state pages may well be the right one, so that is what is said.
        if st is None and any(r["url"] for r in rows) and not (picked and picked["url"]):
            picked = {"url": None, "proves": "none", "enter": None,
                      "shows": "The page depends on the state, and this certificate has no state saved"}
    if picked is None:
        picked = {"url": None, "proves": "none", "enter": None,
                  "shows": "No public page found for this state"}
    return {k: picked.get(k) for k in ("url", "proves", "enter", "shows")}


#: What to put on the clipboard for each thing a register asks a person to type (28 Dec 2026).
#: Only what the certificate row really holds, one kind each: a person's name, a birth date or
#: an address is not here, so those pages just open. A firm's name is preferred where a page
#: takes either, because the number on a certificate is often the paper's own, not the firm's.
COPY_KIND = {
    "Company name": "firm",
    "Organisation name": "firm",
    "Business name": "firm",
    "Business name or postcode": "firm",
    "Company name or postcode": "firm",
    "Company name or certificate number": "firm",
    "Certificate number or company name": "firm",
    "Membership number or business name": "firm",
    "NAPIT membership number or business name": "firm",
    "Survey firm's name": "firm",
    "Look for the inspection firm": "firm",
    "Find the firm in the spreadsheet": "firm",
    "Insurer's name": "insurer",
    "Look for the insurer's name in the list": "insurer",
    "Building name or address": "building",
    "Business registration number": "gas_safe",
    "Business registration number on the certificate": "gas_safe",
    "Licence number": "number",
    "Licence number or name": "number",
    "Licence number, name or ABN": "number",
    "Name or licence number": "number",
    "REC number or name": "number",
    "Registration number or name": "number",
    "Registration or serial number": "number",
    "Permission ID or name": "number",
}

#: Words that stand where a name should be. 116 of 135 UK insurance certificates say "insurer".
NO_NAME = {"insurer", "insurers", "issuer", "issuing register", "issuing body", "unknown", "none",
           "n/a", "na", "tbc", "not stated", "insurance company", "apra-authorised insurer"}

#: Licences a person holds. The vendor's name is not the holder's, so it is never offered.
PERSON_LICENCES = {"AU_HIGH_RISK_WORK_LICENCE", "AU_SECURITY_OPERATIVE_LICENCE"}

_MISSING = {
    "insurer": "The insurer's name is not saved on this certificate",
    "gas_safe": "The Gas Safe registration number is not saved on this certificate",
}


def _clean(value: Any) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return "" if text.lower() in NO_NAME or len(text) > 160 else text


def _insurer(value: Any, firm: Any) -> str:
    """The insurer's name, or "" for a stand-in ("Insurer - certificate of currency") and for
    the insured firm itself, which several certificates carry where the insurer should be."""
    name = _clean(value)
    if re.match(r"insurer\b", name, re.I) or name.lower() == _clean(firm).lower():
        return ""
    return name


def copy_for(enter: str | None, *, code: str | None = None, firm: Any = None, insurer: Any = None,
             building: Any = None, number: Any = None, accreditation: Any = None) -> dict[str, Any] | None:
    """What a person pastes into the register's search: ``{kind, text}``; ``text`` None with
    ``missing`` when the page needs something this certificate does not hold; None when there
    is nothing to copy for this page."""
    kind = COPY_KIND.get(enter or "")
    if kind is None:
        return None
    if kind == "insurer":
        text = _insurer(insurer, firm)
    elif kind == "gas_safe":
        # A firm's Gas Safe number is digits only; anything else there is another reference.
        # On the registration's own certificate it may be saved as the certificate number.
        own = number if str(code or "").upper() == "GAS_SAFE" else None
        found = (re.fullmatch(r"(?:gas\s*safe)?[\s:.#\-]*(?:no\.?|number)?[\s:.#\-]*(\d{3,7})",
                              _clean(v), re.I) for v in (accreditation, own))
        text = next((m.group(1) for m in found if m), "")
    elif kind == "number":
        # An underscore is our own reference (AU_..._LICENCE-SY-RDFE-45), which no register holds.
        text = _clean(number)
        if not text or "_" in text:
            # On a licence the licence number itself is often saved beside it.
            own = _clean(accreditation) if str(code or "").upper().endswith(("_LICENCE", "_COMPETENCY")) else ""
            text = own if re.search(r"\d{3}", own) and "_" not in own else ""
            if not text and "name" in (enter or "").lower() and str(code or "").upper() not in PERSON_LICENCES:
                kind, text = "firm", _clean(firm)
    else:
        text = _clean(firm if kind == "firm" else building)
    if text:
        return {"kind": "number" if kind == "gas_safe" else kind, "text": text}
    if kind in _MISSING:
        return {"kind": "number" if kind == "gas_safe" else kind, "text": None,
                "missing": _MISSING[kind]}
    return None


_ABN_WEIGHTS = (10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19)


def clean_abn(value: Any) -> str | None:
    """The 11 digits of a valid Australian Business Number, or None.

    The last two checks are the ABN's own: no leading zero, and its published check sum
    (subtract 1 from the first digit, weight, divide by 89), so a mistyped digit is refused.
    """
    s = str(value or "").strip()
    if not re.fullmatch(r"(?:ABN)?[\s:.\-]*[\d\s\-.]+", s, re.I):
        return None
    digits = re.sub(r"\D", "", s)
    if len(digits) != 11 or digits[0] == "0":
        return None
    nums = [int(d) for d in digits]
    nums[0] -= 1
    return digits if sum(w * n for w, n in zip(_ABN_WEIGHTS, nums)) % 89 == 0 else None


def abn_url(value: Any) -> str | None:
    """The business's own page on ABN Lookup, or None when the number is not a valid ABN."""
    abn = clean_abn(value)
    return ABN_LOOKUP + abn if abn else None


def is_test_record(meta: Any) -> bool:
    """A made-up record, marked as one. No official register can hold it, so it is never
    looked up there: "not found" would read as a finding about a real certificate."""
    if not isinstance(meta, dict):
        return False
    return any(str(meta.get(k)).strip().lower() == "true" for k in ("synthetic", "issuer_is_fictional"))
