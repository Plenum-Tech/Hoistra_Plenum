"""A query the database refuses comes back as a 400 that says why (11 Dec 2026).

The chat's records agent wrote a UNION with an ORDER BY Postgres does not accept. The route answered a
500 "unexpected error", the chat gave the model a generic failure, and the deficiency question was
answered "the service hit an error, ask again". A refused query is the caller's to fix: it now gets a
400 naming the database's reason, in a plain sentence with no SQL or trace, so it can correct and retry.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("DB_URL", "postgresql+asyncpg://u:p@localhost/d")

from sqlalchemy.exc import NotSupportedError, ProgrammingError  # noqa: E402

from src.api.routes.tables import _http_error  # noqa: E402


def test_a_refused_query_is_a_400_with_the_databases_reason():
    exc = NotSupportedError("WITH d AS (SELECT 1) SELECT * FROM d", {}, Exception(
        "<class 'asyncpg.exceptions.FeatureNotSupportedError'>: invalid UNION/INTERSECT/EXCEPT ORDER BY clause\nDETAIL: x"))
    err = _http_error(exc)
    assert err.status_code == 400
    assert err.detail == "The database could not run this query: invalid UNION/INTERSECT/EXCEPT ORDER BY clause."


def test_an_unknown_column_says_which():
    exc = ProgrammingError("SELECT x", {}, Exception('<class \'asyncpg.exceptions.UndefinedColumnError\'>: column "x" does not exist'))
    err = _http_error(exc)
    assert err.status_code == 400 and 'column "x" does not exist' in err.detail
    assert "SELECT" not in err.detail and "asyncpg" not in err.detail
