"""AA-1267 — the browse Lambda's warm-up statements, run once per container in the init phase on the pool's one
connection (backend/shared/db.py ``open_at_init``, called by backend/shared/prewarm.py).

A cold request used to open the connection and then pay for the first statements of a fresh Postgres backend: the
settings read every request starts with, the once-per-process ``text_updated_at`` probe of the catalog reads, and the
first parse of the catalog views (the backend loads their catalog entries on first use). Here, before any request:

1. ``settings.refresh`` (the snapshot is then fresh for its 25 s cache, the request skips the read when it comes soon);
2. ``catalog.has_text_updated_at`` (answered once, kept for the process);
3. ``prepare`` (parse + describe, no rows read, nothing executed) of the hot statements of the home page and the tour
   page (:func:`statements`), so the backend's catalog caches hold the views before the first request.

Nothing here reads a row of catalogue data or writes anything. A failure raises to the caller, which logs its class
and leaves the rest to the request path (the open connection is kept).
"""
from __future__ import annotations

from typing import Any

from backend.browse import catalog as catalog_mod
from backend.browse import countries as countries_mod
from backend.shared import settings


def statements(text_updated_at: bool) -> tuple[str, ...]:
    """The hot statements to prepare: the home page's tour list and country list, the tour page's tour row (the
    variant ``has_text_updated_at`` picks) and the planner's country list."""
    return (
        catalog_mod.TOUR_CARDS_SQL if text_updated_at else catalog_mod.TOUR_CARDS_SQL_PRE_359,
        catalog_mod.COUNTRIES_SQL,
        catalog_mod.TOUR_BY_SLUG_SQL if text_updated_at else catalog_mod.TOUR_BY_SLUG_SQL_PRE_359,
        countries_mod.COUNTRIES_SQL,
    )


async def warm(pool: Any) -> None:
    """Run the warm-up on ``pool`` (one connection, AA-824: everything here uses it one statement at a time)."""
    await settings.refresh(pool)
    text_updated_at = await catalog_mod.has_text_updated_at(pool)
    async with pool.acquire() as conn:
        for sql in statements(text_updated_at):
            await conn.prepare(sql)
