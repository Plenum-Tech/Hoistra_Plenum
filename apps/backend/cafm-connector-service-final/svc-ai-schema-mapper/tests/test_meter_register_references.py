"""Readings that name a meter by the register's own reference land on that meter.

A register names each meter by its own reference and carries the utility's supply number beside
it; the meter is written under the supply number. Readings naming the reference found nothing and
an undescribed twin meter was created at the database's default tariff (27 Nov 2026: two per
building workbook, gas priced at 0.28 instead of 0.0324). The engine's Postgres tests hold the
write (engine/internal/write/meter_alias_test.go); these hold the Python rule to the same answers.
"""
from __future__ import annotations

import logging
import sys
import types

if "cafm_shared" not in sys.modules:
    _shared = types.ModuleType("cafm_shared")
    _logging = types.ModuleType("cafm_shared.logging")
    _logging.get_logger = lambda name=None: logging.getLogger(name or "test")
    _shared.logging = _logging
    sys.modules["cafm_shared"] = _shared
    sys.modules["cafm_shared.logging"] = _logging

from src.graph.nodes import meter_link as ml  # noqa: E402
from src.graph.nodes import write_node as wn  # noqa: E402

REGISTER = [
    {"meter_ref": "PT-B-741-E0", "meter_type": "electricity", "mpan": "702415938", "mprn": None},
    {"meter_ref": "PT-B-741-G1", "meter_type": "gas", "mpan": None, "mprn": "40918273"},
    {"meter_ref": "PT-B-741-E-F02", "meter_type": "electricity", "mpan": "PT-B-741-E-F02"},
]


def test_a_reference_maps_to_the_supply_number_its_meter_is_written_under():
    a = ml.meter_aliases_from_run({"Energy_Meters": REGISTER}, {"Energy_Meters": "energy_meters"})
    assert a["pt-b-741-e0"] == "702415938"
    assert a["pt-b-741-g1"] == "40918273"


def test_a_meter_named_by_its_supply_number_needs_no_alias():
    a = ml.meter_aliases_from_run({"Energy_Meters": REGISTER}, {"Energy_Meters": "energy_meters"})
    assert "pt-b-741-e-f02" not in a


def test_a_reference_given_to_two_supplies_is_never_used():
    rows = REGISTER + [{"meter_ref": "PT-B-741-E0", "meter_type": "electricity", "mpan": "999000111"}]
    a = ml.meter_aliases_from_run({"Energy_Meters": rows}, {"Energy_Meters": "energy_meters"})
    assert a["pt-b-741-e0"] == ""


def test_only_tables_routed_to_energy_meters_are_read():
    a = ml.meter_aliases_from_run({"Assets": REGISTER}, {"Assets": "assets"})
    assert a == {}


def test_the_writer_translates_a_readings_reference_before_resolving_it():
    src = open(wn.__file__, encoding="utf-8").read()
    i = src.index("_alias = _meter_aliases.get(")
    j = src.index("_mid = await _meters.resolve(", i)
    assert i < j and "_meters.ambiguous.append" in src[i:j]
