"""Australia is a market a building can be created in, priced in its own dollars.

The certificate pack arrived first; the building form still refused the country, so no
Australian building could exist for those certificates to belong to.
"""
from __future__ import annotations

from src.engines.auth import country_scope
from src.engines.energy import anomalies, benchmarks, buildings, detectors, market_profiles
from src.engines.energy.building_create import COUNTRY_CODES, PACK_STANDARD_FOR, validate_payload


def _body(**over):
    body = {
        "site_name": "Banksia Quay Tower", "country_code": "AU", "state": "New South Wales",
        "use_type": "Mixed", "use_mix": [{"use": "residential", "pct": 40}, {"use": "office", "pct": 35},
                                         {"use": "retail", "pct": 25}],
        "floors": 15, "gfa_sqm": 24850, "metering_granularity": "sub-metered", "source": "hoistra-ui",
    }
    body.update(over)
    return body


def test_the_form_takes_australia():
    clean, errors = validate_payload(_body())
    assert errors == {}
    assert (clean["country_code"], clean["region"]) == ("AU", "New South Wales")
    assert "AU" in COUNTRY_CODES


def test_a_country_outside_the_list_is_still_refused_by_name():
    _, errors = validate_payload(_body(country_code="NZ"))
    assert errors["country_code"] == "Required. One of AE, AU, SG, UK, US."


def test_an_australian_building_reads_against_comparable_buildings():
    """No NABERS reference table here yet, so it is scored the way a UAE building is."""
    assert PACK_STANDARD_FOR["AU"] == "Rolling portfolio benchmark"
    assert buildings.BENCHMARK_PACKS["AU"]["numeric_source"] == "portfolio_rolling"
    assert benchmarks._rule_for("AU") == "portfolio_rolling"


def test_its_money_is_australian_dollars():
    assert detectors.currency_for("AU") == "AUD" and detectors.currency_for("au") == "AUD"
    assert market_profiles.per_kwh(0.262, "AUD") == "A$0.26/kWh"
    assert anomalies.severity_for(1200, "AUD") == "high" and anomalies.severity_for(600, "AUD") == "medium"


def test_the_scope_bar_reads_the_three_letter_code():
    assert country_scope._FOLD["AUS"] == "AU"
