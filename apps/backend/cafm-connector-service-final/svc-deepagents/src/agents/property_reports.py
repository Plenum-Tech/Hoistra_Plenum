"""The property records by name: one tool per section of skills/udr/property-records.md (14 Dec 2026).

The records agent answered these questions by writing a recipe's SQL itself and sending it through
`udr_execute_select`. Each recipe is now a report svc-udr keeps by name
(svc-udr/src/services/property_reports.py), behind `GET /api/property-records/<section>`; a tool here
has the section's name, takes the report's name, and returns the rows that query returns.

property_reports.json beside this file holds the names and the question each report answers - no
SQL. tests/test_property_report_tools.py holds it to svc-udr's catalogue, name for name.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import structlog
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from ..config import settings
from ..http_client import request as _request
from .evidence import http_failure

log = structlog.get_logger(__name__)

_SERVICE = "udr"
_TIMEOUT = 60.0
SECTIONS: list[dict[str, Any]] = json.loads(Path(__file__).with_name("property_reports.json").read_text("utf-8"))


class _Args(BaseModel):
    report: str = Field("", description="The report's name, exactly as listed in this tool's description. "
                                        "Empty returns the list of reports.")
    building: str | None = Field(None, description="The building's code or name, only when the question names "
                                                   "one. Leave out to answer for every building.")


def _describe(section: dict[str, Any]) -> str:
    lines = [f"PROPERTY RECORDS - {section['title']}: run one of this section's reports by name. Each is the checked "
             "query for that question, already limited to the asker's company.",
             "",
             "`report` is one of:"]
    for r in section["reports"]:
        part = f" ({r['part']})" if r["part"] else ""
        whole = "" if r["building_filter"] != "none" else " [one figure across the company; takes no building]"
        lines.append(f"- {r['name']}: {r['question']}{part}{whole}")
    lines += ["",
              "`building`: the code or name of the building the question names. When the question names none, leave "
              "it out: the report answers for every building of the company that holds the register, one line per "
              "building. Never ask which building.",
              "",
              "Returns `rows`, `count`, the `question`, and `answer_must_say` - follow it. A question with several "
              "parts takes one call per part. No rows means nothing is on record for that; say so."]
    return "\n".join(lines)


def _make(section: dict[str, Any]) -> StructuredTool:
    path, name = section["api"], section["tool"]

    async def run(report: str = "", building: str | None = None) -> dict:
        params = {k: v for k, v in (("report", (report or "").strip()), ("building", (building or "").strip())) if v}
        try:
            resp = await _request("GET", settings.udr_base_url.rstrip("/"), path, service=_SERVICE,
                                  timeout=_TIMEOUT, params=params)
            return resp.json()
        except Exception as exc:  # noqa: BLE001 - a tool answers, it does not raise into the agent loop
            return http_failure(exc, service=_SERVICE, op=name)

    run.__name__ = name
    return StructuredTool.from_function(coroutine=run, name=name, description=_describe(section), args_schema=_Args)


PROPERTY_REPORT_TOOLS: list[StructuredTool] = [_make(s) for s in SECTIONS]
PROPERTY_REPORT_TOOL_NAMES: frozenset[str] = frozenset(t.name for t in PROPERTY_REPORT_TOOLS)
