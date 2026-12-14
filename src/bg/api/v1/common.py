"""Shared pieces of the /v1 views: pagination envelope."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Depends, Query
from pydantic import BaseModel


class PageParams(BaseModel):
    limit: int
    offset: int


def page_params(
    limit: int = Query(50, ge=1, le=500, description="items per page"),
    offset: int = Query(0, ge=0, description="items to skip"),
) -> PageParams:
    return PageParams(limit=limit, offset=offset)


def page(items: list[Any], p: PageParams, total: int | None = None) -> dict[str, Any]:
    """Slice an in-memory list (or wrap an already-sliced one with its `total`)."""
    if total is None:
        total, items = len(items), items[p.offset : p.offset + p.limit]
    nxt = p.offset + p.limit if p.offset + p.limit < total else None
    return {
        "items": items,
        "total": total,
        "limit": p.limit,
        "offset": p.offset,
        "next_offset": nxt,
    }


Page = Annotated[PageParams, Depends(page_params)]
