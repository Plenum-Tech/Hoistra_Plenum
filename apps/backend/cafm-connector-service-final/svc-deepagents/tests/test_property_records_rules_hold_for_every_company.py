"""The property-records rules read for every company, on every day (11 Dec 2026, before the push).

The first version was written against the four sample buildings loaded on 10 Dec 2026 into Plenum
Technologies: "today" was 9 Dec 2026, and a question naming no building was answered for B-751..B-754
only. Pushed like that, another company's "how many leases expire in 2027?" would have been filtered to
Maple Residential - a building it cannot see - and a building uploaded later would have been left out.
Hussain chose "all buildings": the building the question names, else every building of the asker's
company that holds the register, one line each. "Today" is the real date.

The skills every company's agents read name no building of one company and no fixed date.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parents[1] / "skills"
READ_BY_EVERY_COMPANY = [
    SKILLS / "udr" / "property-records.md",
    SKILLS / "udr" / "SKILL.md",
    SKILLS / "compliance" / "SKILL.md",
    SKILLS / "energy-intelligence" / "SKILL.md",
    SKILLS / "wo-engine" / "SKILL.md",
]
ONE_COMPANYS_BUILDINGS = re.compile(
    r"B-75[1-4]|Maple Residential|Cedar Office|Harbou?r Hospital|Willow Affordable|Bayou Crest", re.I)
A_FIXED_TODAY = re.compile(r"\b9 Dec(?:ember)? 2026\b|DATE '2026-12-0[19]'|2026-12-09")


@pytest.mark.parametrize("path", READ_BY_EVERY_COMPANY, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_no_skill_names_one_companys_sample_buildings(path):
    text = path.read_text(encoding="utf-8")
    assert not ONE_COMPANYS_BUILDINGS.findall(text), path


@pytest.mark.parametrize("path", READ_BY_EVERY_COMPANY, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_no_skill_fixes_today(path):
    assert not A_FIXED_TODAY.findall(path.read_text(encoding="utf-8")), path


def test_a_question_naming_no_building_is_answered_for_every_building_that_holds_the_register():
    text = " ".join((SKILLS / "udr" / "property-records.md").read_text(encoding="utf-8").split())
    assert "every building of the company that holds the register" in text
    assert "Never filter on a building the question did not name" in text


def test_today_is_the_real_date():
    text = (SKILLS / "udr" / "property-records.md").read_text(encoding="utf-8")
    assert "CURRENT_DATE" in text
    assert "the date at the top of your task" in text


def test_every_recipe_groups_by_building_rather_than_filtering_on_one():
    text = (SKILLS / "udr" / "property-records.md").read_text(encoding="utf-8")
    recipes = re.findall(r"```sql\n(.*?)```", text, re.S)
    assert recipes
    for sql in recipes:
        assert "b.building_code" in sql, sql
        assert not re.search(r"building_code\s*=\s*'B-", sql), sql
