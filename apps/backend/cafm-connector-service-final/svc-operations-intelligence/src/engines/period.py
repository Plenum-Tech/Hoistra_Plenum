"""The scope bar's Period, as a window on a record's own date (14 Dec 2026).

The client names a period (``today``, ``7d``, ``mtd``, ``qtd``, ``ytd``, ``12m``) on the reads
that list dated findings — energy anomalies by when they were detected. (The work-order
service keeps the same file for its own reads: services/period.py.) A read
given one keeps the records dated inside the window; a read given none (or a word that is not a
period) is not narrowed at all, which is what every caller before the scope bar gets.

The window is half-open and ends at tomorrow's midnight UTC, so today's records are inside it.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

PERIODS = ("today", "7d", "mtd", "qtd", "ytd", "12m")
PATTERN = "^(today|7d|mtd|qtd|ytd|12m)$"


def window(period: str | None, now: datetime | None = None) -> tuple[datetime, datetime] | None:
    key = str(period or "").strip().lower()
    if key not in PERIODS:
        return None
    at = now or datetime.now(timezone.utc)
    day = datetime(at.year, at.month, at.day, tzinfo=timezone.utc)
    end = day + timedelta(days=1)
    start = {
        "today": day,
        "7d": end - timedelta(days=7),
        "mtd": day.replace(day=1),
        "qtd": day.replace(month=3 * ((day.month - 1) // 3) + 1, day=1),
        "ytd": day.replace(month=1, day=1),
        "12m": end - timedelta(days=365),
    }[key]
    return start, end


def clause(column: str, win: tuple[datetime, datetime] | None, *, prefix: str = "period") -> tuple[str, dict]:
    """``" AND col >= :p0 AND col < :p1"`` and its parameters; ("", {}) for no window. The
    column is chosen by the caller, never by the request."""
    if win is None:
        return "", {}
    return (f" AND {column} >= CAST(:{prefix}_0 AS timestamptz) AND {column} < CAST(:{prefix}_1 AS timestamptz)",
            {f"{prefix}_0": win[0], f"{prefix}_1": win[1]})
