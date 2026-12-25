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
