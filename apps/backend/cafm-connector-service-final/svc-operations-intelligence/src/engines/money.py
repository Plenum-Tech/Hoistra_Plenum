"""The currency a scope's money is held in, and the fixed rates between currencies.

A building's money (its tariff, its invoices, its budget) is stored in the currency of the country
it stands in, in columns whose names say ``gbp``. A scope whose buildings share one currency is
stated in that currency; one that spans several is stated in pounds.

The rates are the page's own (apps/frontend/src/logic/constants.js ``FX``), units per pound: the
European Central Bank's reference rates of 11 Dec 2026, the dirham at its dollar peg. Change both
together; tests/unit/test_money_currency.py fails when they differ.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .energy.detectors import CURRENCY_BY_COUNTRY, DEFAULT_CURRENCY

PER_POUND: dict[str, float] = {"GBP": 1.0, "USD": 1.2957, "AED": 4.7585, "SGD": 1.6794, "AUD": 1.9832}
SYMBOLS: dict[str, str] = {"GBP": "£", "USD": "$", "AED": "AED ", "SGD": "S$", "AUD": "A$"}


def symbol(currency: str | None) -> str:
    code = str(currency or DEFAULT_CURRENCY).strip().upper()
    return SYMBOLS.get(code, code + " ")


def convert(amount: Any, source: str | None, target: str) -> float | None:
    """An amount in another currency at the fixed rates; None when either has no rate here."""
    if amount is None:
        return None
    src = str(source or target).strip().upper()
    if src == target:
        return float(amount)
    if src not in PER_POUND or target not in PER_POUND:
        return None
    return float(amount) / PER_POUND[src] * PER_POUND[target]


def currency_of_countries(countries: Iterable[Any]) -> str:
    """The one currency these countries share, else pounds. A building with no country recorded
    says nothing about the currency; a country the platform has no currency for is not guessed."""
    found = set()
    for c in countries:
        code = str(c or "").strip().upper()
        if code:
            found.add(CURRENCY_BY_COUNTRY.get(code))
    return found.pop() if len(found) == 1 and None not in found else DEFAULT_CURRENCY
