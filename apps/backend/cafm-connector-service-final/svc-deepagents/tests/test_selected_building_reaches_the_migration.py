"""The building selected for an upload reaches the migration, one file or several.

The chat starts every spreadsheet upload through start_migration_multi. With one file it hands
over to start_migration - and dropped building_id on the way, so the schema-mapper ran with
building_id=None and the writer had no selected building to file contracts and plans under.
27 Nov 2026: B-744 uploaded with Elliott Terrace Center selected (deepagents bound the upload to
91cc4a20-...), and the worker logged run_migration(building_id=None); 15 contracts and 44
maintenance plans were written with no building. B-741..B-743 the same.
"""
from __future__ import annotations

import pytest

BUILDING = "91cc4a20-e9c2-4682-833a-7005ea426e3d"


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    from src.agents import migration_agent
    from src.config import settings

    up = tmp_path / "uploads"
    up.mkdir()
    monkeypatch.setattr(settings, "deep_agents_upload_dir", str(up))
    return up, migration_agent


class _Recorder:
    def __init__(self):
        self.calls = []

    async def ainvoke(self, args):
        self.calls.append(dict(args))
        return {"migration_id": "m-1", "status": "running"}


async def test_one_file_keeps_the_selected_building(uploads, monkeypatch):
    up, ma = uploads
    f = up / "s_b744.xlsx"
    f.write_bytes(b"PK")
    rec = _Recorder()
    monkeypatch.setattr(ma, "start_migration", rec)
    out = await ma.start_migration_multi.ainvoke(
        {"file_paths": [str(f)], "cmms_name": "Custom", "organization_id": "o", "building_id": BUILDING})
    assert out["migration_id"] == "m-1"
    assert rec.calls and rec.calls[0].get("building_id") == BUILDING


async def test_one_file_with_no_selection_sends_none(uploads, monkeypatch):
    up, ma = uploads
    f = up / "s_any.xlsx"
    f.write_bytes(b"PK")
    rec = _Recorder()
    monkeypatch.setattr(ma, "start_migration", rec)
    await ma.start_migration_multi.ainvoke({"file_paths": [str(f)], "cmms_name": "Custom"})
    assert rec.calls[0].get("building_id") is None
