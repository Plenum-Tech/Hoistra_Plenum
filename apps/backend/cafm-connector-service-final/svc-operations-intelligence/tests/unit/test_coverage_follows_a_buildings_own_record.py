"""A building is measured against the certificate types that apply to it.

Until 22 Dec 2026 coverage counted every Building type in a country's pack as required of
every building there, because nothing recorded otherwise. The first Australian portfolio came
with its own screening of 82 kinds of evidence across 8 buildings, 188 of them marked not
applicable ("no clinical services", "QLD regime does not apply in NSW"), and 43 kinds the pack
did not hold at all: medical gas, radiation, plant registrations.

Adding those 43 to a pack that is required whole would have taken an office tower with every
certificate it needs from 35 of 35 to 35 of 78. So a pack type now says whether it is
expected of every building, and a building has its own record of what applies.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from src.engines.compliance import coverage as coverage_svc
from src.engines.compliance.coverage import required_of

HOSPITAL = "11111111-1111-1111-1111-111111111111"
OFFICE = "22222222-2222-2222-2222-222222222222"
TOWER = "33333333-3333-3333-3333-333333333333"

DEFAULT = {"FIRE_STATEMENT", "LIFT_INSPECTION", "COOLING_TOWER_AUDIT", "NABERS"}
CONDITIONAL = {"MEDICAL_GAS_TEST", "RADIATION_LICENCE"}


class _NoDbSession:
    def begin_nested(self):
        class _Ctx:
            async def __aenter__(self):
                return None

            async def __aexit__(self, *exc):
                return False

        return _Ctx()

    async def execute(self, *args, **kwargs):
        raise RuntimeError("no database in unit tests")


def _cert(building_id: str, name: str, code: str) -> dict:
    return {"building_id": building_id, "building_name": name, "certificate_type_code": code,
            "status": "Current", "country_code": "AU"}


def _run(monkeypatch, certs: list[dict], recorded: dict[str, dict[str, bool]]) -> dict:
    pack = [SimpleNamespace(certificate_type_code=c, applies_by_default=True) for c in sorted(DEFAULT)]
    pack += [SimpleNamespace(certificate_type_code=c, applies_by_default=False) for c in sorted(CONDITIONAL)]
    asked: dict = {}

    async def _pack_types(session, **kwargs):
        return pack

    async def _list(session, **kwargs):
        return certs

    async def _none(session, keys):
        return {}

    async def _applicability(session, *, building_ids, country, organization_id):
        asked.update(building_ids=sorted(set(building_ids)), country=country)
        return recorded

    monkeypatch.setattr(coverage_svc, "list_pack_types", _pack_types)
    monkeypatch.setattr(coverage_svc.cert_svc, "list_certificates", _list)
    monkeypatch.setattr(coverage_svc, "_site_labels", _none)
    monkeypatch.setattr(coverage_svc, "_site_regions", _none)
    monkeypatch.setattr(coverage_svc, "_applicability", _applicability)
    out = asyncio.run(coverage_svc.building_coverage(_NoDbSession(), country_code="AU"))
    out["_asked"] = asked
    return out


def test_a_building_with_no_record_is_measured_as_before_and_never_against_a_conditional_type(monkeypatch):
    certs = [_cert(TOWER, "Banksia Quay Tower", c) for c in sorted(DEFAULT)]
    out = _run(monkeypatch, certs, recorded={})
    row = out["buildings"][0]
    assert (row["required"], row["on_record"], row["coverage_pct"]) == (4, 4, 100.0)
    assert row["gaps"] == [] and row["not_applicable"] == []
    assert row["required_basis"] == "country_pack"
    # The pack-wide figure is what is expected of every building; the conditional types are
    # counted apart, so nobody reads "6 required" off a pack that requires 4 of this tower.
    assert (out["required_types"], out["conditional_types"]) == (4, 2)
    assert out["buildings_with_own_record"] == 0


def test_not_applicable_is_neither_required_nor_a_gap(monkeypatch):
    # An office with no cooling tower holds three of the four default types. Measured against
    # the pack alone that is a gap; its own record says there is no tower to audit.
    certs = [_cert(OFFICE, "Paperbark Chambers", c) for c in ("FIRE_STATEMENT", "LIFT_INSPECTION", "NABERS")]
    alone = _run(monkeypatch, certs, recorded={})["buildings"][0]
    assert alone["gaps"] == ["COOLING_TOWER_AUDIT"] and alone["coverage_pct"] == 75.0

    record = {OFFICE: {"COOLING_TOWER_AUDIT": False, "MEDICAL_GAS_TEST": False, "RADIATION_LICENCE": False}}
    out = _run(monkeypatch, certs, recorded=record)
    row = out["buildings"][0]
    assert (row["required"], row["on_record"], row["coverage_pct"]) == (3, 3, 100.0)
    assert row["gaps"] == []
    assert row["not_applicable"] == ["COOLING_TOWER_AUDIT", "MEDICAL_GAS_TEST", "RADIATION_LICENCE"]
    assert row["required_basis"] == "country_pack_and_building_record"
    assert out["buildings_with_own_record"] == 1
    assert out["_asked"] == {"building_ids": [OFFICE], "country": "AU"}


def test_a_conditional_type_recorded_as_applying_is_required_and_its_absence_is_a_gap(monkeypatch):
    # The hospital's record says medical gas applies and no evidence was found: that is the
    # real gap. Radiation applies too and the licence is on file.
    certs = [_cert(HOSPITAL, "Coral Ridge Medical Centre", c)
             for c in (*sorted(DEFAULT), "RADIATION_LICENCE")]
    record = {HOSPITAL: {"MEDICAL_GAS_TEST": True, "RADIATION_LICENCE": True}}
    row = _run(monkeypatch, certs, recorded=record)["buildings"][0]
    assert (row["required"], row["on_record"]) == (6, 5)
    assert row["gaps"] == ["MEDICAL_GAS_TEST"]
    assert row["coverage_pct"] == 83.3


def test_one_buildings_record_does_not_change_another(monkeypatch):
    certs = ([_cert(OFFICE, "Paperbark Chambers", c) for c in ("FIRE_STATEMENT", "LIFT_INSPECTION", "NABERS")]
             + [_cert(TOWER, "Banksia Quay Tower", c) for c in ("FIRE_STATEMENT", "LIFT_INSPECTION", "NABERS")])
    out = _run(monkeypatch, certs, recorded={OFFICE: {"COOLING_TOWER_AUDIT": False}})
    rows = {b["site_name"]: b for b in out["buildings"]}
    assert rows["Paperbark Chambers"]["gaps"] == []
    assert rows["Banksia Quay Tower"]["gaps"] == ["COOLING_TOWER_AUDIT"]
    assert rows["Banksia Quay Tower"]["required_basis"] == "country_pack"


def test_a_building_known_only_by_a_site_reference_is_called_what_its_certificates_call_it(monkeypatch):
    # The reference matches no row in the sites table, so there is no label to read. The row
    # was titled "H-V" while the screen, which joins on the name, listed the certificates under
    # "Southern Cross Health Campus": one building shown twice.
    certs = [dict(_cert(HOSPITAL, "Southern Cross Health Campus", c), site_ref="H-V") for c in sorted(DEFAULT)]
    row = _run(monkeypatch, certs, recorded={})["buildings"][0]
    assert row["site_name"] == "Southern Cross Health Campus"
    assert (row["site_ref"], row["linked"]) == ("H-V", True)

    # Two names under one reference: neither is taken, the reference stands.
    certs[0]["building_name"] = "Southern Cross Annexe"
    assert _run(monkeypatch, certs, recorded={})["buildings"][0]["site_name"] == "H-V"


def test_a_conditional_certificate_on_file_counts_where_nothing_is_recorded():
    # A building that holds a radiation licence has, by holding it, said the type applies.
    required, na = required_of(default_types=DEFAULT, conditional_types=CONDITIONAL,
                               held={"RADIATION_LICENCE"}, records=[])
    assert required == DEFAULT | {"RADIATION_LICENCE"} and na == set()


def test_a_recorded_does_not_apply_wins_over_a_certificate_on_file():
    required, na = required_of(default_types=DEFAULT, conditional_types=CONDITIONAL,
                               held={"RADIATION_LICENCE"}, records=[{"RADIATION_LICENCE": False}])
    assert "RADIATION_LICENCE" not in required and na == {"RADIATION_LICENCE"}


def test_on_a_shared_site_an_exemption_needs_every_building_to_say_so():
    # Two buildings on one site: the tower has a cooling tower, the annexe does not. The site
    # still owes the audit.
    required, na = required_of(
        default_types=DEFAULT, conditional_types=CONDITIONAL, held=set(),
        records=[{"COOLING_TOWER_AUDIT": False}, {"COOLING_TOWER_AUDIT": True, "MEDICAL_GAS_TEST": True}],
    )
    assert "COOLING_TOWER_AUDIT" in required and "MEDICAL_GAS_TEST" in required and na == set()


def test_the_record_is_read_by_building_and_by_company():
    """The read itself: bounded to the buildings asked for and to the asking company."""
    seen: dict = {}

    class _Session(_NoDbSession):
        async def execute(self, statement, params=None):
            seen["sql"], seen["params"] = str(statement), params
            rows = [{"building_id": OFFICE, "certificate_type_code": "COOLING_TOWER_AUDIT", "applies": False}]
            return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: rows))

    org = "44444444-4444-4444-4444-444444444444"
    got = asyncio.run(coverage_svc._applicability(
        _Session(), building_ids=[OFFICE, "", "not-a-uuid", OFFICE], country="au", organization_id=org))
    assert got == {OFFICE: {"COOLING_TOWER_AUDIT": False}}
    assert "building_certificate_applicability" in seen["sql"]
    assert "organization_id = :oid" in seen["sql"] and "building_id = ANY" in seen["sql"]
    assert seen["params"] == {"ids": [OFFICE], "country": "AU", "oid": org}


def test_a_database_without_the_table_leaves_coverage_as_the_pack_alone():
    assert asyncio.run(coverage_svc._applicability(
        _NoDbSession(), building_ids=[OFFICE], country="AU", organization_id=None)) == {}
    # And with no building to ask about, nothing is asked.
    assert asyncio.run(coverage_svc._applicability(
        _NoDbSession(), building_ids=["", "x"], country="AU", organization_id=None)) == {}


# ── a type added to a pack file reaches a pack that is already loaded ─────────────

class _Result:
    def __init__(self, one=None, rows=()):
        self._one, self._rows = one, list(rows)

    def scalar_one_or_none(self):
        return self._one

    def scalars(self):
        return SimpleNamespace(all=lambda: list(self._rows))


class _PackSession:
    """Answers the seeder's two reads (is this pack here; its rows) and records what it adds."""

    def __init__(self, rows):
        self.rows, self.added, self.commits, self._n = rows, [], 0, 0

    async def execute(self, *_a, **_k):
        self._n += 1
        return _Result(one="present") if self._n == 1 else _Result(rows=self.rows)

    def add(self, row):
        self.added.append(row)

    async def commit(self):
        self.commits += 1


@pytest.mark.asyncio
async def test_a_type_added_to_the_file_is_added_to_a_pack_already_loaded(monkeypatch):
    from src.engines.compliance import country_pack
    from src.engines.compliance import verification_sources as vs

    async def _no_sources(session):
        return {"ok": True, "count": 0}

    monkeypatch.setattr(vs, "seed_verification_sources", _no_sources)
    pack = country_pack.load_pack_json(country_pack.PACK_PATHS["AU"])
    loaded = [
        SimpleNamespace(certificate_type_code=t["certificate_type_code"], certificate_scope=t["certificate_scope"],
                        alert_thresholds={"x": 1}, verification_url=t.get("verification_url"),
                        issuing_body=t.get("issuing_body"), applies_by_default=True)
        for t in pack["certificate_types"] if t.get("applies_by_default", True)
    ]
    assert len(loaded) == 63
    session = _PackSession(loaded)
    out = await country_pack.seed_pack_from_path(session, country_pack.PACK_PATHS["AU"])

    assert out["seeded"] is False and out["types_added"] == 43 and out["types"] == 106
    assert session.commits == 1
    added = {r.certificate_type_code: r for r in session.added}
    assert len(added) == 43 and "AU_MEDICAL_GAS_COMMISSIONING" in added
    assert all(r.applies_by_default is False and r.certificate_scope == "Building" for r in added.values())
    assert added["AU_COOLING_TOWER_SAMPLING"].frequency_months == 1
    # The 63 that were there are not touched, and stay expected of every building.
    assert all(r.applies_by_default is True for r in loaded[:63])

    # A second start adds nothing.
    again = _PackSession(loaded[:63] + session.added)
    out = await country_pack.seed_pack_from_path(again, country_pack.PACK_PATHS["AU"])
    assert out["types_added"] == 0 and again.added == [] and again.commits == 0
