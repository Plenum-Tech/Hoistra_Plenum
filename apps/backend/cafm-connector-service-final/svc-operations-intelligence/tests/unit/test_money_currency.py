"""Money is stated in the currency it is held in, and a budget is read from the budget ledger.

23 Dec 2026: an Australian company's dollars were printed with a pound sign, its loaded budgets were
on no card, and its hospitals were benchmarked against its offices.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from src.engines import money, value_ledger, value_lines, value_savings
from src.engines.energy import benchmarks as BM
from src.engines.energy.detectors import CURRENCY_BY_COUNTRY
from src.engines.value_ledger import shape_value_summary
from src.shared import page_filter

NOW = datetime(2026, 12, 23, tzinfo=timezone.utc)


def row(head, budget, actual, currency="AUD", buildings=("b1",)):
    return {"head": head, "currency": currency, "budget": budget, "actual": actual,
            "buildings": list(buildings), "first_month": date(2026, 4, 1), "last_month": date(2026, 11, 1)}


def shape(raw, currency="AUD"):
    return shape_value_summary(raw, year=2026, now=NOW, restricted=False, currency=currency)


def heads(out):
    return {h["key"]: h for h in out["pnl"]["heads"]}


def test_buildings_in_one_country_give_its_currency_and_a_mix_gives_pounds():
    assert money.currency_of_countries(["AU", "AU", None]) == "AUD"
    assert money.currency_of_countries(["UK", "GB"]) == "GBP"
    assert money.currency_of_countries(["AU", "UK"]) == "GBP"
    assert money.currency_of_countries([]) == "GBP"
    assert money.currency_of_countries(["FR"]) == "GBP"


def test_the_rates_are_the_ones_the_page_uses():
    root = next((p for p in Path(__file__).resolve().parents if (p / "apps" / "frontend").is_dir()), None)
    if root is None:
        pytest.skip("the frontend is not beside this service")
    src = (root / "apps/frontend/src/logic/constants.js").read_text(encoding="utf-8")
    line = next(x for x in src.splitlines() if x.startswith("const FX = "))
    page = {c: (s, float(r)) for c, s, r in re.findall(r'(\w{3}): \{ s: "([^"]+)", r: ([\d.]+) \}', line)}
    assert page == {c: (money.SYMBOLS[c], r) for c, r in money.PER_POUND.items()}
    assert set(CURRENCY_BY_COUNTRY.values()) <= set(money.PER_POUND)


def test_budget_and_actual_both_come_from_the_ledger():
    out = shape({"budget": [row("maintenance", 1000, 1100), row("energy", 500, 700, buildings=("b1", "b2"))],
                 "pnl_maintenance": {"actual": 90, "lines": 3}, "pnl_energy": {"actual": 80, "meters": 1},
                 "pnl_unplanned": {"actual": 40, "lines": 2, "type_column": "wo_type"}})
    h = heads(out)
    assert out["currency"] == "AUD" and out["pnl"]["budget_connected"] is True
    assert (h["maintenance"]["budget"], h["maintenance"]["actual"]) == (1000, 1100)
    assert (h["energy"]["budget"], h["energy"]["actual"]) == (500, 700)
    assert "2 buildings, Apr to Nov 2026" in h["energy"]["basis"]
    assert (h["unplanned"]["budget"], h["unplanned"]["actual"]) == (None, 40), "no account: the store's actual stays"
    assert out["pnl"]["saved"] == -300


def test_reactive_repairs_are_part_of_maintenance_and_saved_once():
    out = shape({"budget": [row("maintenance", 1000, 900), row("unplanned", 200, 150)]})
    h = heads(out)
    assert (h["maintenance"]["budget"], h["unplanned"]["budget"]) == (1200, 200)
    assert out["pnl"]["saved"] == 150


def test_two_currencies_are_converted_never_added_together():
    out = shape({"budget": [row("energy", 198.32, 198.32), row("energy", 129.57, 0, "USD"), row("energy", 5, 5, "JPY")]}, "GBP")
    h = heads(out)["energy"]
    assert (h["budget"], h["actual"]) == (200.0, 100.0)
    assert "JPY" in out["pnl"]["note"]


def test_an_unreadable_ledger_claims_no_budget():
    out = shape({"budget": {"error": "relation does not exist"}})
    assert out["pnl"]["budget_connected"] is False and out["pnl"]["saved"] is None


def test_a_caller_held_to_one_page_is_told_only_its_saving():
    out = shape({"budget": [row("maintenance", 1000, 900), row("energy", 500, 700)]})
    assert page_filter.value_summary(out, ("energy",))["pnl"]["saved"] == -200
    assert page_filter.value_summary(out, ("vendors",))["pnl"]["saved"] is None


def test_a_note_on_the_figures_carries_the_same_currency():
    w = value_savings.warnings({"currency": "AUD", "ledger": {"modules": [{"module": "Energy", "detected": 1000.0, "saved": 0}]}})
    assert "A$1,000" in w[0] and "£" not in w[0]


def test_uses_are_matched_as_one_word_for_the_benchmark():
    assert BM.use_key("Hospital") == BM.use_key("hospital")
    assert BM.use_key("Office") == BM.use_key("Commercial office")
    assert BM.use_key("Hospital") != BM.use_key("Office")
    assert BM.use_key(None) is None


async def test_a_hospital_is_benchmarked_on_hospitals_only(monkeypatch):
    euis = {"h1": 354.0, "h2": 364.0, "h3": 372.0, "o1": 172.0, "o2": 167.0, "o3": 180.0}
    ids = {k: f"00000000-0000-0000-0000-00000000000{n}" for n, k in enumerate(euis, 1)}

    async def facts(*a, **k):
        return [{"building_id": ids[b], "name": b, "cc": "AU", "use": "Hospital" if b[0] == "h" else "office",
                 "gfa_m2": 1000.0, "gfa_source": "x", "recorded_eui": e, "recorded_benchmark": None, "meters_active": 1}
                for b, e in euis.items()]

    async def nothing(*a, **k):
        return None

    async def empty(*a, **k):
        return {}
    monkeypatch.setattr(BM, "_facts", facts)
    monkeypatch.setattr(BM.us_ratings, "consumption_for_building", nothing)
    monkeypatch.setattr(BM, "_epc_buildings", empty)
    monkeypatch.setattr(BM, "_chiller_buildings", empty)
    monkeypatch.setattr(BM, "contracted_tariffs", empty)
    out = await BM.validate(None, building_ids=[], persist=False)
    got = {b["name"]: b["benchmark_kwh_per_m2"] for b in out["buildings"]}
    assert got["h1"] == 368.0 and got["o1"] == 173.5


# 24 Dec 2026: with every country in view, dollars and pounds were added up as if both were pounds.
MIXED = [("uk1", "UK"), ("us1", "US"), ("au1", "au"), ("x1", None)]


def test_a_mixed_scope_is_in_pounds_and_knows_which_buildings_are_not():
    held = money.held_money(MIXED)
    assert held.currency == "GBP"
    assert held.foreign == {"us1": "USD", "au1": "AUD"}, "a building with no country is not converted"
    rates = dict(zip(held.params["fx_b"], held.params["fx_r"]))
    assert rates["us1"] == pytest.approx(1 / 1.2957) and rates["au1"] == pytest.approx(1 / 1.9832)
    assert held.codes() == ["AUD", "USD"]


def test_a_scope_in_one_currency_converts_nothing_of_its_own():
    held = money.held_money([("a", "AU"), ("b", "AU")])
    assert (held.currency, held.rate_sql("x.building_id"), held.params) == ("AUD", "1", {})
    us = money.held_money(MIXED, ["us1"])
    assert us.currency == "USD" and us.codes(["us1"]) == []
    assert us.foreign["uk1"] == "GBP", "a shared vendor's line in a UK building is still not dollars"


def test_a_converted_line_says_what_its_record_holds():
    held = money.held_money(MIXED)
    out = value_lines.shape_lines({
        "energy": [{"id": "1", "what": "x", "amount": 100.0, "held": 129.57, "building_id": "us1", "status": "open"},
                   {"id": "2", "what": "x", "amount": 50.0, "held": 50.0, "building_id": "uk1", "status": "open"}],
        "invoice": [{"id": "3", "amount": 10.0, "held": 19.83, "building_id": "au1", "vendor_id": "v", "mth": "2026-03-01"}],
    }, held)
    basis = {x["id"]: x["basis"] for x in out["lines"]}
    assert basis["EN-1"].endswith("converted from $129.57")
    assert basis["INV-3"].endswith("converted from A$19.83")
    assert "converted" not in basis["EN-2"]


class _Session:
    """Answers the building read and records every statement with what it was given."""

    def __init__(self, countries):
        self.countries, self.seen = countries, []

    def begin_nested(self):
        class N:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False
        return N()

    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        self.seen.append((sql, params or {}))
        rows = [{"bid": b, "cc": c} for b, c in self.countries] if " AS bid, max(COALESCE" in sql else []

        class R:
            def mappings(self):
                return self

            def scalars(self):
                return self

            def all(self):
                return rows

            def first(self):
                return None
        return R()


#: Every column that holds an amount, as the reads spell it inside a sum, a maximum or a figure.
_AMOUNT = re.compile(r"(?:sum|max)\((?:l\.|e\.|c\.)?(?:financial_gbp|delta_gbp|total_delta|line_total|replace_cost_gbp)\)")


@pytest.mark.parametrize("read", [
    lambda s: value_ledger.read_value_summary(s, organization_id=None),
    lambda s: value_lines.read_value_lines(s, organization_id=None),
    lambda s: value_savings.read_savings(s, organization_id=None),
])
async def test_every_priced_read_converts_before_it_adds(read):
    s = _Session(MIXED)
    out = await read(s)
    assert out["currency"] == "GBP" and out["converted_from"] == ["AUD", "USD"]
    priced = [(q, p) for q, p in s.seen if re.search(
        r"financial_gbp|delta_gbp|total_delta|line_total|replace_cost_gbp|amount_gbp|tariff_gbp|actual_cost", q)
        and "information_schema" not in q]
    assert priced
    for q, p in priced:
        assert "unnest(CAST(:fx_b AS text[])" in q, q[:200]
        assert p["fx_b"] == ["au1", "us1"], q[:200]
        # The one bare maximum left is over a column the read has already converted.
        bare = [m for m in _AMOUNT.findall(q) if not ("financial_gbp * fx AS financial_gbp" in q and m == "max(financial_gbp)")]
        assert not bare, (bare, q[:200])


async def test_a_company_in_one_country_is_read_exactly_as_it_is_recorded():
    s = _Session([("a", "AU"), ("b", "AU")])
    out = await value_ledger.read_value_summary(s, organization_id=None)
    assert out["currency"] == "AUD" and out["converted_from"] == []
    assert not any("unnest" in q or "fx_b" in p for q, p in s.seen)
