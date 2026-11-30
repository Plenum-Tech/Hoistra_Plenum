"""A building hoisted before its workbook is uploaded is given the site its Buildings row names.

Hoisting creates the building with no site - the site is in the workbook - and the writer then
skips the Buildings row as already present, so the building never learned its site and read as
GBP with no country (27 Nov 2026, B-741..B-743). The engine links it (engine/internal/write/
run.go, held by its Postgres tests); these hold the Python writer to the same rule.
"""
from __future__ import annotations

import asyncio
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

from src.graph.nodes import write_node as wn  # noqa: E402

WN_SRC = open(wn.__file__, encoding="utf-8").read()
ORG = "11111111-1111-4111-8111-111111111111"


class _Nested:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Result:
    def __init__(self, n):
        self.rowcount = n


class _Session:
    def __init__(self, rowcounts, fail_on=None):
        self.calls, self._n, self._fail = [], list(rowcounts), fail_on

    def begin_nested(self):
        return _Nested()

    async def execute(self, stmt, params):
        self.calls.append((str(stmt), dict(params)))
        if self._fail and params["code"] == self._fail:
            raise RuntimeError("column site_id is of type uuid")
        return _Result(self._n.pop(0) if self._n else 0)


def _run(session, pairs):
    return asyncio.run(wn._link_buildings_to_sites(session, "plenum_cafm", ORG, pairs))


def test_each_named_site_is_linked_once_and_counted():
    s = _Session([1, 1])
    n = _run(s, [("B-741", "S-741"), ("B-741", "S-741"), ("B-742", "S-742")])
    assert n == 2
    assert [c[1]["code"] for c in s.calls] == ["B-741", "B-742"]
    assert all(c[1]["org"] == ORG for c in s.calls)


def test_the_update_only_fills_a_missing_site_and_only_with_a_site_on_record():
    s = _Session([0])
    assert _run(s, [("B-741", "S-741")]) == 0
    sql = s.calls[0][0]
    assert "coalesce(site_id::text, '') = ''" in sql
    assert "EXISTS (SELECT 1 FROM plenum_cafm.sites s" in sql
    assert "organization_id::text = :org" in sql


def test_a_failed_link_is_reported_and_the_next_still_runs():
    s = _Session([1], fail_on="B-741")
    assert _run(s, [("B-741", "S-741"), ("B-742", "S-742")]) == 1


def test_the_writer_collects_every_buildings_row_and_links_before_it_reports():
    assert 'if safe_table == "buildings":' in WN_SRC
    i = WN_SRC.index("await _link_buildings_to_sites(")
    j = WN_SRC.index('f"[Node 9] Schema-aligned write done — "')
    assert i < j


# -- with no building selected, the one building the file names ------------------------------------

def test_one_building_in_the_file_is_the_selection_nobody_made():
    t = {"Buildings": [{"building_code": "b-744", "name": "Elliott Terrace Center"}], "Assets": [{"asset_code": "x"}]}
    assert wn.building_code_from_file(t, {"Buildings": "buildings"}) == "B-744"


def test_two_buildings_in_the_file_are_not_guessed_between():
    t = {"Buildings": [{"building_code": "B-101"}, {"building_code": "B-102"}]}
    assert wn.building_code_from_file(t, {"Buildings": "buildings"}) is None


def test_no_buildings_sheet_means_no_guess():
    assert wn.building_code_from_file({"Assets": [{"asset_code": "x"}]}, {}) is None


def test_the_inferred_building_sends_every_table_through_the_linking_path():
    i = WN_SRC.index('if state.get("building_id") or building_code_from_file(')
    assert "_needs = set(_routed)" in WN_SRC[i:i + 600]
