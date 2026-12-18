"""The scope bar's country and the selected building (14 Dec 2026) narrow what the caller's
READS cover. What they may file against stays their allocation: a view filter must not stop an
administrator ingesting a document for a building outside the country on screen."""
from uuid import UUID

from src.services import principal as P

A, B, C = (UUID(int=n) for n in (1, 2, 3))
ME = {"id": str(UUID(int=99)), "email": "a@example.com", "organization_id": str(UUID(int=7)), "role": "admin"}


def test_no_scope_leaves_the_principal_as_it_was():
    p = P._from_me({"user": {**ME, "building_ids": None, "scope_building_ids": None}})
    assert p.building_ids is None and p.read_scoped is False and p.allocation is None
    q = P._from_me({"user": {**ME, "building_ids": [str(A)]}})
    assert q.building_ids == (A,) and q.allocation == (A,)


def test_an_administrators_reads_are_held_to_the_scope_and_filing_is_not():
    p = P._from_me({"user": {**ME, "building_ids": None, "scope_building_ids": [str(B), str(C)]}})
    assert p.building_ids == (B, C)
    assert p.read_scoped is True and p.allocation is None
    assert p.allows_building(A), "an administrator may still file against any building"


def test_a_scope_never_widens_an_allocation():
    p = P._from_me({"user": {**ME, "role": "user", "building_ids": [str(A), str(B)],
                             "scope_building_ids": [str(B), str(C)]}})
    assert p.building_ids == (B,)
    assert p.allocation == (A, B)
    assert p.allows_building(A) and not p.allows_building(C)


def test_a_country_they_hold_nothing_in_is_nothing_not_everything():
    p = P._from_me({"user": {**ME, "building_ids": None, "scope_building_ids": []}})
    assert p.building_ids == ()
    P.caller_principal.set(p)
    try:
        assert P.building_clause("building_id") == (" AND FALSE", {})
    finally:
        P.caller_principal.set(None)


def test_only_a_country_code_is_forwarded():
    assert P.scope_country("us") == "US"
    assert P.scope_country("United States") is None
    assert P.scope_country(None) is None
