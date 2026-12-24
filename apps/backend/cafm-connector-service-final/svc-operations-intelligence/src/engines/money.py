"""The currency a scope's money is held in, and the fixed rates between currencies.

A building's money (its tariff, its invoices, its budget) is stored in the currency of the country
it stands in, in columns whose names say ``gbp``. A scope whose buildings share one currency is
stated in that currency; one that spans several is stated in pounds, and every amount held in
another currency is converted before it is added up, compared or ranked (``Held``).

The rates are the page's own (apps/frontend/src/logic/constants.js ``FX``), units per pound: the
European Central Bank's reference rates of 11 Dec 2026, the dirham at its dollar peg. Change both
together; tests/unit/test_money_currency.py fails when they differ.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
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


@dataclass(frozen=True)
class Held:
    """The currency a scope is stated in, and the buildings whose money is held in another one.

    ``rate_sql`` is the factor a query multiplies a row's amount by. With no such building it is
    the constant 1, so a company in one country reads exactly what its records say.
    """

    currency: str = DEFAULT_CURRENCY
    foreign: Mapping[str, str] = field(default_factory=dict)

    def rate_sql(self, building: str) -> str:
        """``building`` is an SQL expression this code wrote, never a caller's text. A row in no
        building says nothing about its currency and is taken as the scope's own."""
        if not self.foreign:
            return "1"
        return ("COALESCE((SELECT f.rate FROM unnest(CAST(:fx_b AS text[]), CAST(:fx_r AS float8[]))"
                f" AS f(bid, rate) WHERE f.bid = CAST({building} AS text)), 1)")

    @property
    def params(self) -> dict[str, Any]:
        if not self.foreign:
            return {}
        return {"fx_b": list(self.foreign),
                "fx_r": [PER_POUND[self.currency] / PER_POUND[c] for c in self.foreign.values()]}

    def codes(self, in_scope: Iterable[Any] | None = None) -> list[str]:
        ids = None if in_scope is None else {str(b) for b in in_scope}
        return sorted({c for b, c in self.foreign.items() if ids is None or b in ids})

    def was(self, building: Any, amount: Any) -> str:
        """How a converted line says what the record itself holds; nothing for one not converted."""
        code = self.foreign.get(str(building or ""))
        return f" · converted from {symbol(code)}{float(amount):,.2f}" if code and amount is not None else ""


def held_money(rows: Iterable[tuple[Any, Any]], in_scope: Iterable[Any] | None = None) -> Held:
    """From (building id, country) pairs. The currency is that of the buildings in scope; the
    others are still held, because a vendor's line can sit in a building outside the bar."""
    pairs = [(str(b), str(c or "").strip().upper()) for b, c in rows]
    ids = None if in_scope is None else {str(b) for b in in_scope}
    currency = currency_of_countries(c for b, c in pairs if ids is None or b in ids)
    codes = {b: CURRENCY_BY_COUNTRY.get(c, DEFAULT_CURRENCY) for b, c in pairs if c}
    return Held(currency, {b: code for b, code in sorted(codes.items()) if code != currency})
