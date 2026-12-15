"""Named property-records reports: one API per section of the property-records skill (14 Dec 2026).

The orchestrator's records agent answered the owner's property questions by writing the SQL of a
recipe itself (svc-deepagents/skills/udr/property-records.md) and sending it to
``POST /api/tables/query/select``. The 85 recipes were written out, run through that route and
checked; they are kept here by name (property_reports.json), so a caller asks for
``GET /api/property-records/<section>?report=<name>`` and gets the rows that query returns -
with no SQL travelling from a model.

A report runs through ``DatabaseService.execute_select``: the same read-only transaction and the
same company-scoped views as a caller-supplied SELECT, so the rows are the same rows.

A question that names no building is answered for every building of the company that holds the
register (the skill's rule), which is how each query is written. Naming one narrows it:

  join   the buildings join is narrowed to that building, so its sums, ranks and limits are its own
  rows   the report compares a building with the others (a regional median): it runs whole and the
         building's lines are taken from the result
  none   the result has no line per building; the building is not applied and the answer says so
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_CATALOGUE = Path(__file__).with_name("property_reports.json")

#: Every query reads the company's buildings under this alias.
_BUILDINGS = "plenum_cafm.buildings b"
#: The same, narrowed to the one building the caller named - by its code or by its name. The
#: value is a bind parameter; nothing the caller sends becomes SQL.
_ONE_BUILDING = ("(SELECT * FROM plenum_cafm.buildings WHERE upper(building_code) = upper(:building) "
                 "OR lower(name) = lower(:building)) b")
FILTERS = ("join", "rows", "none")
NOT_PER_BUILDING = "This report is one figure across the company's buildings; it is not narrowed to a building."


class UnknownReport(LookupError):
    """The section has no report of that name."""


@dataclass(frozen=True)
class Report:
    id: str
    name: str
    question: str
    part: str
    building_filter: str
    answer_must_say: str
    sql: str

    def statement(self, building: str | None) -> tuple[str, dict[str, Any]]:
        """The SQL to run and its bind parameters, for every building or for the one named."""
        if building and self.building_filter == "join":
            return self.sql.replace(_BUILDINGS, _ONE_BUILDING), {"building": building}
        return self.sql, {}

    def describe(self) -> dict[str, Any]:
        return {"id": self.id, "report": self.name, "question": self.question, "part": self.part,
                "takes_a_building": self.building_filter != "none"}


@dataclass(frozen=True)
class Section:
    slug: str
    title: str
    tool: str
    api: str
    reports: dict[str, Report]

    def describe(self) -> dict[str, Any]:
        return {"section": self.slug, "title": self.title, "tool": self.tool, "api": self.api,
                "reports": [r.describe() for r in self.reports.values()]}


def _load() -> dict[str, Section]:
    sections: dict[str, Section] = {}
    for raw in json.loads(_CATALOGUE.read_text(encoding="utf-8")):
        reports = {r["name"]: Report(**r) for r in raw["reports"]}
        if len(reports) != len(raw["reports"]):
            raise ValueError(f"property_reports.json: {raw['section']} names a report twice")
        sections[raw["section"]] = Section(slug=raw["section"], title=raw["title"], tool=raw["tool"],
                                           api=raw["api"], reports=reports)
    return sections


SECTIONS: dict[str, Section] = _load()


def _same_building(row: dict[str, Any], building: str) -> bool:
    wanted = building.strip().lower()
    return wanted in {str(row.get("building_code") or "").lower(), str(row.get("building") or "").lower()}


async def run(svc: Any, section: Section, report_name: str, building: str | None = None) -> dict[str, Any]:
    """One named report, for the caller ``svc`` is bound to."""
    report = section.reports.get(report_name)
    if report is None:
        raise UnknownReport(report_name)
    building = (building or "").strip() or None
    sql, params = report.statement(building)
    rows = await svc.execute_select(sql, params)
    note = None
    if building and report.building_filter == "rows":
        rows = [r for r in rows if _same_building(r, building)]
    elif building and report.building_filter == "none":
        note = NOT_PER_BUILDING
    return {"section": section.slug, "tool": section.tool, "report": report.name, "id": report.id,
            "question": report.question, "part": report.part, "building": building,
            "answer_must_say": report.answer_must_say, "note": note, "rows": rows, "count": len(rows)}
