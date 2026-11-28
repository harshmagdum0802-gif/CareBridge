"""Small shared helpers: clock, JSON, pagination, query building."""
from __future__ import annotations

import json
import math
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterator, Sequence

ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
#: Follow-up tasks are due at this UTC time of their due date (end of the working day).
TASK_DUE_TIME = "17:00:00"

_frozen_now: datetime | None = None


def now() -> datetime:
    """Current UTC time. Seeding freezes it to back-date simulated activity."""
    return _frozen_now or datetime.now(timezone.utc)


def now_iso() -> str:
    return now().strftime(ISO_FORMAT)


def today() -> date:
    """Server local date (the frozen date while seeding back-dated activity)."""
    return _frozen_now.date() if _frozen_now is not None else date.today()


def today_iso() -> str:
    return today().isoformat()


@contextmanager
def frozen_time(moment: datetime) -> Iterator[None]:
    """Seeding only: make now()/today() return `moment` inside the block."""
    global _frozen_now
    previous = _frozen_now
    _frozen_now = moment.astimezone(timezone.utc) if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    try:
        yield
    finally:
        _frozen_now = previous


def iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime(ISO_FORMAT)


def parse_iso(value: str) -> datetime:
    """Parse an ISO-8601 datetime (with Z, an offset, or naive = UTC) or a plain date."""
    text = value.strip()
    if len(text) == 10:
        return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def parse_date(value: str) -> date:
    return date.fromisoformat(value.strip()[:10])


def add_days(day: str | date, days: int) -> str:
    base = parse_date(day) if isinstance(day, str) else day
    return (base + timedelta(days=days)).isoformat()


def due_at_for(day: str | date) -> str:
    text = day if isinstance(day, str) else day.isoformat()
    return f"{text[:10]}T{TASK_DUE_TIME}Z"


def days_between(start: str | date, end: str | date) -> int:
    first = parse_date(start) if isinstance(start, str) else start
    second = parse_date(end) if isinstance(end, str) else end
    return (second - first).days


def hours_since(timestamp: str | None) -> float | None:
    if not timestamp:
        return None
    return round(max(0.0, (now() - parse_iso(timestamp)).total_seconds() / 3600.0), 1)


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def loads(text: str | None, default: Any = None) -> Any:
    if text is None or text == "":
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def split_csv(value: str | None) -> list[str]:
    """Multi-value query parameter: 'high,critical' -> ['high', 'critical']."""
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def paginate(items: Sequence[Any], page: int, page_size: int) -> dict[str, Any]:
    total = len(items)
    start = (page - 1) * page_size
    return page_envelope(list(items[start:start + page_size]), total, page, page_size)


def page_envelope(items: list[Any], total: int, page: int, page_size: int) -> dict[str, Any]:
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, math.ceil(total / page_size)) if page_size else 1,
    }


class Where:
    """Collects parameterised WHERE fragments. Fragments are code constants; values are bound."""

    def __init__(self) -> None:
        self.clauses: list[str] = []
        self.params: list[Any] = []

    def add(self, clause: str, *params: Any) -> "Where":
        self.clauses.append(clause)
        self.params.extend(params)
        return self

    def add_in(self, column: str, values: Sequence[Any]) -> "Where":
        if values:
            self.clauses.append(f"{column} IN ({','.join('?' for _ in values)})")
            self.params.extend(values)
        return self

    def add_like(self, columns: Sequence[str], text: str | None) -> "Where":
        if text and text.strip():
            pattern = "%" + text.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            self.clauses.append("(" + " OR ".join(f"{column} LIKE ? ESCAPE '\\'" for column in columns) + ")")
            self.params.extend([pattern] * len(columns))
        return self

    @property
    def sql(self) -> str:
        return (" WHERE " + " AND ".join(self.clauses)) if self.clauses else ""


def order_direction(order: str | None, default: str = "desc") -> str:
    value = (order or default).lower()
    return "ASC" if value == "asc" else "DESC"


def ratio(numerator: float, denominator: float, digits: int = 4) -> float:
    return round(numerator / denominator, digits) if denominator else 0.0


def ratio_or_none(numerator: float, denominator: float, digits: int = 4) -> float | None:
    return round(numerator / denominator, digits) if denominator else None
