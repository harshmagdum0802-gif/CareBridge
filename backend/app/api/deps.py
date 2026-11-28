"""FastAPI dependencies: database connection, acting user, pagination."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Any, Iterator

from fastapi import Depends, Header, Query

from app.db import database
from app.services import users, util

MAX_PAGE_SIZE = 200


def get_conn() -> Iterator[database.Connection]:
    """One connection per request. Commits when the endpoint returns, rolls back on any error."""
    conn = database.connect()
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


# scope="function": the commit happens BEFORE the response is sent, so a client that refetches
# immediately after a write always sees it.
Conn = Annotated[database.Connection, Depends(get_conn, scope="function")]


def current_user(conn: Conn, x_user_id: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    """Identity from the X-User-Id header. Missing or unknown = user 1 (a clinician)."""
    user_id: int | None = None
    if x_user_id is not None:
        try:
            user_id = int(x_user_id)
        except ValueError:
            user_id = None
    return users.resolve(conn, user_id)


User = Annotated[dict[str, Any], Depends(current_user)]


@dataclass(frozen=True)
class Page:
    page: int
    page_size: int


def page_params(
    page: Annotated[int, Query()] = 1,
    page_size: Annotated[int, Query()] = 25,
) -> Page:
    return Page(page=max(1, page), page_size=max(1, min(MAX_PAGE_SIZE, page_size)))


Paging = Annotated[Page, Depends(page_params)]


def multi(value: str | None) -> list[str]:
    """Comma-separated multi-value query parameter."""
    return util.split_csv(value)
