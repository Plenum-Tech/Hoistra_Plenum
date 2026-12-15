"""The scope bar's Period (14 Dec 2026): a window on a record's own date, ending tomorrow."""
from datetime import datetime, timezone

from src.services import period as P

NOW = datetime(2026, 12, 14, 9, 30, tzinfo=timezone.utc)
END = datetime(2026, 12, 15, tzinfo=timezone.utc)


def test_each_period_is_a_window_that_holds_today():
    assert P.window("today", NOW) == (datetime(2026, 12, 14, tzinfo=timezone.utc), END)
    assert P.window("7d", NOW) == (datetime(2026, 12, 8, tzinfo=timezone.utc), END)
    assert P.window("mtd", NOW)[0] == datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert P.window("qtd", NOW)[0] == datetime(2026, 10, 1, tzinfo=timezone.utc)
    assert P.window("ytd", NOW)[0] == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert P.window("12m", NOW)[0] == datetime(2025, 12, 15, tzinfo=timezone.utc)


def test_no_period_or_a_word_that_is_not_one_narrows_nothing():
    assert P.window(None, NOW) is None
    assert P.window("decade", NOW) is None
    assert P.clause("w.created_at", None) == ("", {})


def test_the_clause_binds_both_bounds_and_never_the_column():
    sql, params = P.clause("w.created_at", P.window("7d", NOW))
    assert sql == (" AND w.created_at >= CAST(:period_0 AS timestamptz)"
                   " AND w.created_at < CAST(:period_1 AS timestamptz)")
    assert params == {"period_0": datetime(2026, 12, 8, tzinfo=timezone.utc), "period_1": END}
