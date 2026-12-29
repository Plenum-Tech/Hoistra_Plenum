"""Shared by every test in this folder."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _who_is_asking_is_put_back():
    """Who is signed in, for which company and with which pages, is the same after a test as before it.

    Fixtures sign a pretend user in by setting these context variables, and a plain (not async) one sets
    them for the rest of the run. Until 29 Dec 2026 two of them never put it back, so a later test that
    asks as nobody (a background job) was asked as that user: test_property_report_tools.py passed on its
    own and failed after them, refused as "not offered for this account".
    """
    from src.agents.page_access import active_pages
    from src.http_client import caller_organization_id
    from src.services.principal import caller_principal

    who = (caller_principal, caller_organization_id, active_pages)
    before = [var.get() for var in who]
    yield
    for var, value in zip(who, before):
        var.set(value)
