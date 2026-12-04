"""Date helpers. Every date in this connector is Asia/Kolkata (IST)."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, time

from .config import IST

MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class InputError(ValueError):
    """A plain-English problem with what the user asked for."""


def parse_month(value: str) -> date:
    value = (value or "").strip()
    if not MONTH_RE.match(value):
        raise InputError(f"Month '{value}' should look like YYYY-MM, for example 2026-11.")
    year, month = value.split("-")
    return date(int(year), int(month), 1)


def parse_date(value: str) -> date:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError as exc:
        raise InputError(f"Date '{value}' should look like YYYY-MM-DD, for example 2026-11-30.") from exc


def next_month(d: date) -> date:
    return date(d.year + 1, 1, 1) if d.month == 12 else date(d.year, d.month + 1, 1)


def month_end(d: date) -> date:
    return next_month(d) - timedelta(days=1)


def month_label(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def months_between(start_month: str, end_month: str, max_months: int = 24) -> list[date]:
    start, end = parse_month(start_month), parse_month(end_month)
    if end < start:
        raise InputError("end_month is before start_month.")
    months: list[date] = []
    cur = start
    while cur <= end:
        months.append(cur)
        cur = next_month(cur)
    if len(months) > max_months:
        raise InputError(f"Please ask for at most {max_months} months at a time.")
    return months


def today_ist() -> date:
    return datetime.now(IST).date()


def now_ist() -> datetime:
    return datetime.now(IST)


def ist_midnight(d: date) -> datetime:
    return datetime.combine(d, time(0, 0), tzinfo=IST)


def to_unix(dt: datetime) -> int:
    return int(dt.timestamp())


def parse_ig_timestamp(value: str) -> datetime:
    """Instagram returns e.g. 2026-11-03T10:15:00+0000. Convert to IST."""
    value = value.replace("Z", "+0000")
    if re.search(r"[+-]\d{4}$", value):
        value = value[:-2] + ":" + value[-2:]
    return datetime.fromisoformat(value).astimezone(IST)


def parse_ist_datetime(value: str) -> datetime:
    """Parse a user-supplied publish time. Naive values are treated as IST."""
    raw = (value or "").strip().replace(" ", "T", 1)
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise InputError(
            f"Time '{value}' should look like 2026-12-10 18:30 (IST)."
        ) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def windows(start: datetime, end: datetime, max_days: int = 30) -> list[tuple[datetime, datetime]]:
    """Split [start, end) into chunks Meta accepts (max 30 days per call)."""
    out = []
    cur = start
    while cur < end:
        nxt = min(cur + timedelta(days=max_days), end)
        out.append((cur, nxt))
        cur = nxt
    return out
