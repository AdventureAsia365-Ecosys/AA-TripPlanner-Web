"""AA-812 — public catalog reads for the home, tour pages (PDP) and destination pages.

Every query here reads ONLY the CIS catalog read model (schema `catalog`, CIS migration 225,
contract AA-Ecosys/docs/contracts/catalog.tour.v1.json; ecosystem ADR 0001 decision 1). Never
gold_aa_internal / silver_aa_internal / acp_* — those are CIS internals.

Stateless and cacheable (same CDN TTL as the other browse reads): no per-visitor state, no model
call. Filtering that the views cannot express in SQL cheaply (travel month from the free-text
`best_time_to_go`) runs in Python over the country/duration-filtered rows; the catalog is a few
hundred tours, so this stays small.

Photos: catalog paths are relative to the CIS public API base ({base}{path}?size=large|small,
CIS migration 200). The responses carry absolute URLs so the frontend never needs the base.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any, Iterable, Optional

from backend import config

# Tours whose source is being retired stay reachable by URL (old links keep working) but are not
# listed, featured or put in the sitemap.
HIDDEN_LIFECYCLE = "retired"

SORTS = ("featured", "duration_asc", "duration_desc", "recent", "title")
DEFAULT_LIMIT = 24
MAX_LIMIT = 60
TOP_TOURS_PER_COUNTRY = 12
TOP_PLACES_PER_COUNTRY = 24
GALLERY_PHOTOS_PER_COUNTRY = 12

MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def slugify(text: Optional[str]) -> str:
    """Lowercase, non [a-z0-9] runs -> '-', trimmed. The same rule as catalog.v_tour.slug."""
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def source_id_suffix(slug: str) -> str:
    """The slug's source-id suffix: the part after the last '-' when it is 8 lowercase hex chars, else "".
    Split first, then match a fixed-length pattern: no backtracking regex over the request path
    (CodeQL py/polynomial-redos; same approach as tour_gone)."""
    _, sep, tail = slug.rpartition("-")
    return tail if sep and re.fullmatch(r"[0-9a-f]{8}", tail) else ""


# SQL twin of slugify() for the country column, so `sri-lanka` and `Sri Lanka` both match.
_COUNTRY_SLUG_SQL = "trim(BOTH '-' FROM regexp_replace(lower(t.country), '[^a-z0-9]+', '-', 'g'))"

CARD_COLUMNS = """
    t.source_id, t.tour_id::text AS tour_id, t.slug, t.title, t.subtitle, t.summary, t.country,
    t.duration_days, t.duration_raw, t.best_time_to_go, t.highlights, t.cover_photo_path,
    t.photo_count, t.lifecycle_stage, t.published_at, t.updated_at, t.text_updated_at
"""

TOUR_CARDS_SQL = f"""
    SELECT {CARD_COLUMNS}
    FROM catalog.v_tour t
    WHERE ($1::text IS NULL OR {_COUNTRY_SLUG_SQL} = $1::text)
      AND ($2::int IS NULL OR t.duration_days >= $2::int)
      AND ($3::int IS NULL OR t.duration_days <= $3::int)
      AND t.lifecycle_stage IS DISTINCT FROM '{HIDDEN_LIFECYCLE}'
"""

# S299 (C4.3 W49): key first (narrow InitPlan), then the row by tour_id; docs/implementation-notes/S299-browse-perf.md
TOUR_BY_SLUG_SQL = """
    SELECT t.source_system, t.source_id, t.tour_id::text AS tour_id, t.source_version, t.sku, t.slug,
           t.title, t.subtitle, t.summary, t.description, t.highlights, t.country, t.duration_raw,
           t.duration_days, t.activities, t.inclusions, t.exclusions, t.best_time_to_go, t.group_size,
           t.lifecycle_stage, t.itinerary_text, t.cover_photo_path, t.photo_count, t.published_at,
           t.updated_at, t.content_hash, t.text_updated_at
    FROM catalog.v_tour t
    WHERE t.tour_id = (SELECT k.tour_id FROM catalog.v_tour k WHERE k.slug = $1
                       OR left(replace(k.source_id, '-', ''), 8) = $2 ORDER BY (k.slug = $1) DESC LIMIT 1)
"""

# AA-1040: catalog.v_tour.text_updated_at (CIS 359) is when the served Master text last changed (the Master row's
# updated_at); v_tour.updated_at also moves with a photo change. The AI mark's generated_at reads the former. Until
# CIS 359 is applied the column is absent: the *_PRE_359 reads select NULL in its place and the mark falls back to
# updated_at (an upper bound). TEXT_UPDATED_AT_SQL is asked until it answers true, then never again in this process.
_TEXT_TS = "t.text_updated_at"
_TEXT_TS_PRE_359 = "NULL::timestamptz AS text_updated_at"
TOUR_CARDS_SQL_PRE_359 = TOUR_CARDS_SQL.replace(_TEXT_TS, _TEXT_TS_PRE_359)
TOUR_BY_SLUG_SQL_PRE_359 = TOUR_BY_SLUG_SQL.replace(_TEXT_TS, _TEXT_TS_PRE_359)
TEXT_UPDATED_AT_SQL = """
    SELECT EXISTS (SELECT 1 FROM pg_attribute
                    WHERE attrelid = to_regclass('catalog.v_tour') AND attname = 'text_updated_at'
                      AND attnum > 0 AND NOT attisdropped) AS ok
"""
_has_text_updated_at = False


async def has_text_updated_at(pool: Any) -> bool:
    """Whether catalog.v_tour has text_updated_at (CIS 359); a true answer is kept for the Lambda's lifetime."""
    global _has_text_updated_at
    if not _has_text_updated_at:
        _has_text_updated_at = bool(await pool.fetchval(TEXT_UPDATED_AT_SQL))
    return _has_text_updated_at


def reset_text_updated_at_probe() -> None:
    """Forget the probe answer (tests)."""
    global _has_text_updated_at
    _has_text_updated_at = False

TOUR_DAYS_SQL = """
    SELECT day_number, title, body, places
    FROM catalog.v_tour_day WHERE tour_id = $1::uuid ORDER BY day_number
"""

TOUR_PLACES_SQL = """
    SELECT day_number, position, place_name, place_card_id::text AS place_card_id, place_display_name,
           locality, region, country, destination_id::text AS destination_id, destination_name, lat, lng,
           activity_types, atom_count, located_by, precision,
           segment, segment_basis, segment_from_destination_id::text AS segment_from_destination_id,
           segment_to_destination_id::text AS segment_to_destination_id, segment_km
    FROM catalog.v_tour_place WHERE tour_id = $1::uuid
    ORDER BY day_number NULLS LAST, position
"""
# AA-847 slice 6d (CIS 256, catalog.tour v1.2): the stretch of a LINE place its day follows is on v_tour_place
# (segment …); the line's own geometry for static maps (≤ 60 vertices) is v_destination.shape_lo, read by id.
SEGMENT_KEYS = ("segment_basis", "segment_from_destination_id", "segment_to_destination_id")
LINE_SHAPES_LO_SQL = """
    SELECT destination_id::text AS destination_id, shape_lo
    FROM catalog.v_destination
    WHERE destination_id = ANY($1::uuid[]) AND precision = 'line' AND shape_lo IS NOT NULL
"""

TOUR_PHOTOS_SQL = """
    SELECT photo_id::text AS photo_id, path, place_label, destination_id::text AS destination_id,
           width, height, position
    FROM catalog.v_tour_photo WHERE tour_id = $1::uuid ORDER BY position
"""

COUNTRIES_SQL = f"""
    SELECT t.country, count(*) AS tour_count, min(t.duration_days) AS min_days,
           max(t.duration_days) AS max_days,
           (array_agg(t.cover_photo_path ORDER BY t.photo_count DESC, t.published_at DESC)
                FILTER (WHERE t.cover_photo_path IS NOT NULL))[1] AS cover_photo_path,
           max(t.updated_at) AS updated_at
    FROM catalog.v_tour t
    WHERE t.country IS NOT NULL AND t.country <> ''
      AND t.lifecycle_stage IS DISTINCT FROM '{HIDDEN_LIFECYCLE}'
    GROUP BY t.country
    ORDER BY count(*) DESC, t.country
"""

# Places of the country's listed tours, by tour id (the ids come from TOUR_CARDS_SQL). A plain
# uuid = ANY(...) can be pushed into the security_barrier view; filtering v_tour_place through a
# join on the computed country slug would make it build every tour's places first (AA-812 review).
# S257 (AA-995 follow-up, C4.3 W44): the page's ONLY v_tour_place read. It also carries day_number and the places
# without coordinates, so the same rows rank the top tours' main destinations for their fallback covers
# (fill_fallback_covers place_rows=) instead of a second read (TOUR_DESTINATIONS_SQL) of the same view. The map and
# the counts keep only the geocoded rows (destination_page filters them, as the SQL did before).
COUNTRY_PLACES_SQL = """
    SELECT p.destination_id::text AS destination_id, p.destination_name, p.lat, p.lng,
           p.tour_id::text AS tour_id, p.activity_types, p.located_by, p.precision, p.day_number
    FROM catalog.v_tour_place p
    WHERE p.tour_id = ANY($1::uuid[]) AND p.destination_id IS NOT NULL
"""

DESTINATION_COVERS_SQL = """
    SELECT destination_id::text AS destination_id, cover_photo_path, photo_count, precision, shape_lo
    FROM catalog.v_destination WHERE destination_id = ANY($1::uuid[])
"""

DESTINATION_PHOTOS_SQL = """
    SELECT destination_id::text AS destination_id, photo_id::text AS photo_id, path, place_label,
           width, height, position
    FROM catalog.v_destination_photo
    WHERE destination_id = ANY($1::uuid[]) AND position <= 2
    ORDER BY position, destination_id
"""

# Cover fallback (AA-812 D4/D5): many tours have no matched AA photo yet (cover_photo_path NULL,
# CIS photo matching AA-708). Their card / hero then shows a photo of the tour's main destination,
# else of a destination in the tour's country. The tour read filters by uuid = ANY (pushed into the
# security_barrier view). The country read matches lower(country) like CIS does when it joins
# shared.destinations to a tour's country (migration 225, v_tour_place); v_destination is small.
TOUR_DESTINATIONS_SQL = """
    SELECT p.tour_id::text AS tour_id, p.destination_id::text AS destination_id, p.destination_name,
           p.day_number
    FROM catalog.v_tour_place p
    WHERE p.tour_id = ANY($1::uuid[]) AND p.destination_id IS NOT NULL
"""

# S257 (AA-995 follow-up; data standards C4.3 W44: TOUR_DESTINATIONS_SQL mean 335 ms, p95 ~2.5 s, max 7.75 s over 4,141
# calls, every block a buffer hit, plus temp spill): the two `tour_id = ANY($1)` reads of catalog.v_tour_place run with
# two transaction-local settings.
#  - plan_cache_mode = force_custom_plan: planned for THESE ids every time. The browse Lambda keeps one pooled
#    connection for its whole life and asyncpg caches the prepared statement, so after five runs Postgres may switch
#    to a generic plan whose row estimates suit no real id list; over this view (four LATERAL lookups per place) that
#    is the AA-847 trap (routes.proposals: EXPLAIN 11.7 ms against 841 ms timed).
#  - jit = off: the view's plan costs far above jit_above_cost, so Postgres JIT-compiles ~125 expressions on every
#    call (a local stand-in of the view: ~55 of ~78 ms per call was JIT; the RDS number is in the root audit of S257).
#    A lookup that returns a few hundred rows never wins that back.
# SET LOCAL ends with the transaction: every other read keeps the server defaults. One asyncpg exception: the first
# read on a fresh connection introspects the uuid[] parameter type, and asyncpg turns jit off for that with a
# session-level set_config that it restores only to a value other than 'off', so the browse connection keeps jit off
# afterwards (tests/test_catalog_reads_pg.py documents it). Fine for this Lambda: it only runs short reads.
FORCE_CUSTOM_PLAN_SQL = "SET LOCAL plan_cache_mode = force_custom_plan"
NO_JIT_SQL = "SET LOCAL jit = off"


async def fetch_place_read(pool: Any, sql: str, *args: Any) -> list:
    """pool.fetch(sql, *args) with a custom plan and no JIT, both scoped to its own transaction."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(FORCE_CUSTOM_PLAN_SQL)
            await conn.execute(NO_JIT_SQL)
            return await conn.fetch(sql, *args)


# AA-997 (S260, decided): this read keeps hidden (geo_status 'suspect') and merged destinations on purpose. It serves
# only a photo path and the place name as the photo's caption, never a point: a suspect row's photos are the place's
# own (matched by name / tour, not by coordinates), and a merged row names the same place as its keeper. Dropping them
# would only remove country covers. It must never select lat / lng (tests/test_places_source.py guards it).
COUNTRY_COVERS_SQL = """
    SELECT lower(d.country) AS country_key, d.name, d.cover_photo_path
    FROM catalog.v_destination d
    WHERE lower(d.country) = ANY($1::text[]) AND d.cover_photo_path IS NOT NULL
    ORDER BY lower(d.country), d.photo_count DESC, d.name
"""

SITEMAP_SQL = f"""
    SELECT t.slug, t.country, t.updated_at
    FROM catalog.v_tour t
    WHERE t.lifecycle_stage IS DISTINCT FROM '{HIDDEN_LIFECYCLE}'
    ORDER BY t.slug
"""


# AA-986 L6 (root ADR 0015 decision 5, Q5): the CIS tombstone (catalog.v_tour_retired, CIS 274, contract
# catalog.tour.v1.3), one row per catalog key whose state is retired, paused or restored (CIS 274). A tour
# page whose source-id suffix names a `retired` key answers 410; a paused one stays 404 (temporary, ADR 0015 decision
# 5 table). A superseded version needs nothing here: its slug suffix is the stable source_id, so TOUR_BY_SLUG_SQL
# already finds the current version and the page moves to its slug (permanent redirect).
TOMBSTONE_BY_SUFFIX_SQL = """
    SELECT r.source_id, r.state, r.reason
    FROM catalog.v_tour_retired r
    WHERE r.source_system = 'cis' AND left(replace(r.source_id, '-', ''), 8) = $1
"""
RETIRED_KEYS_SQL = """
    SELECT r.source_id FROM catalog.v_tour_retired r
    WHERE r.source_system = 'cis' AND r.state = 'retired'
"""
SERVED_SLUGS_SQL = """
    SELECT t.slug FROM catalog.v_tour t
"""

# --- small value helpers ----------------------------------------------------------------------

def photo_url(path: Optional[str], size: str = "large") -> Optional[str]:
    if not path:
        return None
    base = (config.CIS_PUBLIC_API_BASE or "").rstrip("/")
    sep = "&" if "?" in path else "?"
    return f"{base}{path}{sep}size={size}"


def _iso(v: Any) -> Any:
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return v


def _num(v: Any) -> Optional[float]:
    return None if v is None else float(v)


def _json(v: Any) -> Any:
    """jsonb arrives as str from asyncpg without a codec; decode it, keep anything else."""
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def _str_list(v: Any) -> list[str]:
    """Highlights / activities as a list of non-empty strings, whatever JSON shape CIS stored."""
    v = _json(v)
    if v is None:
        return []
    if isinstance(v, str):
        parts = re.split(r"\n+|;\s*|•", v)
        return [p.strip(" -*\t") for p in parts if p.strip(" -*\t")]
    if isinstance(v, dict):
        v = list(v.values())
    if isinstance(v, (list, tuple)):
        out = []
        for item in v:
            if isinstance(item, dict):
                item = item.get("text") or item.get("title") or item.get("name")
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
        return out
    return []


_MONTH_RE = (r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
             r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?")
_TOKEN_RE = re.compile(rf"\b({_MONTH_RE})\b|(\bto\b|\btill\b|\buntil\b|\bthrough\b|[-–—])", re.I)
_ALL_YEAR_RE = re.compile(r"all[\s-]*year|year[\s-]*round|any\s*time|all\s+seasons", re.I)
# Clause breaks; a negating word also starts a new clause ("October to April but avoid Tet").
_CLAUSE_RE = re.compile(r"[.;,()\n]+|\s+(?=(?:but|except|excluding|avoid|avoiding|not)\b)", re.I)
_NEGATED_RE = re.compile(r"^\s*(?:but\s+)?(?:avoid|avoiding|not|except|excluding)\b", re.I)


def _clause_months(clause: str) -> set[int]:
    """Months a clause names: single months and ranges (a range wraps the year end)."""
    seq: list[Any] = []
    for m in _TOKEN_RE.finditer(clause):
        name, sep = m.group(1), m.group(2)
        if name:
            # "may" is a month only when written "May" (not the verb: "rain may fall").
            if name.lower() == "may" and not name[0].isupper():
                continue
            seq.append(MONTHS.index(name[:3].lower()) + 1)
        elif sep and seq and isinstance(seq[-1], int):
            seq.append("-")
    months: set[int] = set()
    i = 0
    while i < len(seq):
        m = seq[i]
        if isinstance(m, int) and i + 2 < len(seq) and seq[i + 1] == "-" and isinstance(seq[i + 2], int):
            k, b = m, seq[i + 2]
            while True:
                months.add(k)
                if k == b:
                    break
                k = k % 12 + 1
            i += 3
        else:
            if isinstance(m, int):
                months.add(m)
            i += 1
    return months


def months_from_text(text: Optional[str]) -> Optional[set[int]]:
    """Months (1-12) a free-text `best_time_to_go` covers, or None when it names no month.

    Handles "October to April", "Oct - Mar", "Nov–Feb and Jul–Aug", "March, April and May",
    "all year" / "year-round". A range wraps the year end (Nov to Feb = 11, 12, 1, 2). Clauses
    that start with "avoid" / "not" / "except" / "excluding" remove their months instead
    ("All year except July", "October to April, avoid June to August").
    """
    if not text:
        return None
    good: set[int] = set()
    bad: set[int] = set()
    all_year = False
    for clause in _CLAUSE_RE.split(text):
        if not clause or not clause.strip():
            continue
        if _NEGATED_RE.match(clause):
            bad |= _clause_months(clause)
        else:
            all_year = all_year or bool(_ALL_YEAR_RE.search(clause))
            good |= _clause_months(clause)
    if all_year or (bad and not good):
        good = set(range(1, 13))
    months = good - bad
    return months or None


# AA-1040 (EU AI Act Art. 50(2), root ADR 0019 d19): the machine-readable mark of the AI-written catalog text. Every
# catalog.v_tour title, subtitle, summary, description, highlight and day body is the CIS Master text, written by the
# CIS catalog writer model and reviewed by AA staff before it is served. Same object, same generator name as the CIS
# tour reads (tenant pool and catalog.http.v1 1.3 `Tour.ai`, CIS services/acp_content_writing/ai_marking.tour_mark):
# `generated_at` = the last Master publish of the text (`text_updated_at`, CIS 359; `updated_at` before 359), else the
# first (`published_at`); `model` and `human_edited` are not known from the catalog views (both recorded admin-side in
# CIS), so null.
CATALOG_AI_GENERATOR = "Adventure Asia catalog writer"


def catalog_ai_mark(updated_at: Any, published_at: Any = None) -> dict:
    return {
        "ai_generated": True,
        "generator": CATALOG_AI_GENERATOR,
        "model": None,
        "generated_at": _iso(updated_at) or _iso(published_at),
        "human_edited": None,
    }


def _card(r: Any) -> dict:
    return {
        "source_id": r["source_id"],
        "tour_id": r["tour_id"],
        "slug": r["slug"],
        "title": r["title"],
        "subtitle": r["subtitle"],
        "summary": r["summary"],
        "country": r["country"],
        "country_slug": slugify(r["country"]),
        "duration_days": r["duration_days"],
        "duration_raw": r["duration_raw"],
        "best_time_to_go": r["best_time_to_go"],
        "highlights": _str_list(r["highlights"])[:3],
        "cover_url": photo_url(r["cover_photo_path"], "large"),
        "cover_url_small": photo_url(r["cover_photo_path"], "small"),
        # "tour" = the tour's own cover; "destination" / "country" = a fallback place photo
        # (fill_fallback_covers), named by cover_place. None = no photo at all.
        "cover_source": "tour" if r["cover_photo_path"] else None,
        "cover_place": None,
        "photo_count": r["photo_count"] or 0,
        "lifecycle_stage": r["lifecycle_stage"],
        "published_at": _iso(r["published_at"]),
        "updated_at": _iso(r["updated_at"]),
        "ai": catalog_ai_mark(r["text_updated_at"] or r["updated_at"], r["published_at"]),
    }


def _sort_key(sort: str):
    big = 10_000
    if sort == "duration_asc":
        return lambda c: (c["duration_days"] if c["duration_days"] is not None else big, c["title"] or "")
    if sort == "duration_desc":
        return lambda c: (-(c["duration_days"] or -1), c["title"] or "")
    if sort == "title":
        return lambda c: (c["title"] or "").lower()
    if sort == "recent":
        return lambda c: c["published_at"] or ""
    # featured: tours with photos first (they make the page), then the most recent. Not a
    # popularity claim — there is no sales/traffic signal in the catalog yet.
    return lambda c: (c["photo_count"] > 0, c["published_at"] or "")


def sort_cards(cards: list[dict], sort: str) -> list[dict]:
    reverse = sort in ("recent", "featured")
    return sorted(cards, key=_sort_key(sort), reverse=reverse)


# --- query parsing ----------------------------------------------------------------------------

class QueryError(ValueError):
    pass


def _one(query: dict, key: str) -> Optional[str]:
    v = query.get(key)
    if isinstance(v, list):
        v = v[0] if v else None
    if v is None:
        return None
    v = str(v).strip()
    return v or None


def _int(query: dict, key: str, lo: int, hi: int) -> Optional[int]:
    v = _one(query, key)
    if v is None:
        return None
    if not v.isdigit() or not lo <= int(v) <= hi:
        raise QueryError(f"{key} must be an integer {lo}-{hi}")
    return int(v)


def parse_list_query(query: dict) -> dict:
    sort = _one(query, "sort") or "featured"
    if sort not in SORTS:
        raise QueryError(f"sort must be one of {', '.join(SORTS)}")
    min_days = _int(query, "min_days", 1, 60)
    max_days = _int(query, "max_days", 1, 60)
    if min_days and max_days and min_days > max_days:
        raise QueryError("min_days must be <= max_days")
    country = _one(query, "country")
    return {
        "country": slugify(country) if country else None,
        "min_days": min_days,
        "max_days": max_days,
        "month": _int(query, "month", 1, 12),
        "sort": sort,
        "limit": _int(query, "limit", 1, MAX_LIMIT) or DEFAULT_LIMIT,
        "offset": _int(query, "offset", 0, 100_000) or 0,
    }


# --- cover fallback ---------------------------------------------------------------------------

def main_destinations(rows: Iterable[Any]) -> dict[str, list[tuple[str, Optional[str]]]]:
    """Per tour, its destinations ranked as the "main" one first: most itinerary days there, then
    the earliest day (a place with no day number last), then the name. -> {tour_id: [(id, name)]}"""
    by: dict[str, dict[str, dict]] = {}
    for r in rows:
        d = by.setdefault(r["tour_id"], {}).setdefault(
            r["destination_id"], {"name": r["destination_name"], "days": set(), "first": None})
        n = r["day_number"]
        if n is not None:
            d["days"].add(n)
            d["first"] = n if d["first"] is None else min(d["first"], n)
    out: dict[str, list[tuple[str, Optional[str]]]] = {}
    for tid, dests in by.items():
        ranked = sorted(dests.items(), key=lambda kv: (
            -len(kv[1]["days"]), kv[1]["first"] if kv[1]["first"] is not None else 10_000,
            kv[1]["name"] or ""))
        out[tid] = [(did, d["name"]) for did, d in ranked]
    return out


async def fill_fallback_covers(items: list[dict], *, pool: Any,
                               place_rows: Optional[Iterable[Any]] = None) -> None:
    """Give tours without their own cover a destination photo, in place (AA-812 D4/D5).

    Order: the cover of the tour's main destination (catalog.v_tour_place -> v_destination), else
    the best-covered destination of the tour's country (v_destination.country, case-insensitive). Sets
    cover_url (+ cover_url_small when the item has it), cover_source ("destination" | "country")
    and cover_place (the destination's name), so the page labels it a destination photo and never
    presents it as a photo of the tour. Items that already have a cover are not touched; when no
    place photo exists the item keeps cover_url None (the placeholder).

    `place_rows`: v_tour_place rows the caller already read for these tours (tour_id, destination_id,
    destination_name, day_number; destination_id never NULL, as TOUR_DESTINATIONS_SQL returns them). Given,
    the places are not read again (S257: the destination page reads v_tour_place once)."""
    missing = [it for it in items if not it.get("cover_url")]
    if not missing:
        return

    def put(it: dict, path: str, source: str, place: Optional[str]) -> None:
        it["cover_url"] = photo_url(path, "large")
        if "cover_url_small" in it:
            it["cover_url_small"] = photo_url(path, "small")
        it["cover_source"] = source
        it["cover_place"] = place

    ids_missing = [it["tour_id"] for it in missing]
    if place_rows is None:
        rows: Iterable[Any] = await fetch_place_read(pool, TOUR_DESTINATIONS_SQL, ids_missing)
    else:
        wanted = set(ids_missing)
        rows = [r for r in place_rows if r["tour_id"] in wanted and r["destination_id"]]
    ranked = main_destinations(rows)
    ids = sorted({did for dests in ranked.values() for did, _ in dests})
    covers = ({r["destination_id"]: r["cover_photo_path"]
               for r in await pool.fetch(DESTINATION_COVERS_SQL, ids) if r["cover_photo_path"]}
              if ids else {})
    for it in missing:
        hit = next(((did, name) for did, name in ranked.get(it["tour_id"], []) if did in covers), None)
        if hit:
            put(it, covers[hit[0]], "destination", hit[1])

    countries = sorted({it["country"].lower() for it in missing if not it.get("cover_url") and it.get("country")})
    if not countries:
        return
    best: dict[str, Any] = {}
    for r in await pool.fetch(COUNTRY_COVERS_SQL, countries):
        best.setdefault(r["country_key"], r)  # rows come best first per country
    for it in missing:
        r = None if it.get("cover_url") else best.get((it.get("country") or "").lower())
        if r:
            put(it, r["cover_photo_path"], "country", r["name"])


# --- resources --------------------------------------------------------------------------------

async def list_tours(q: dict, *, pool: Any) -> dict:
    """Tour cards, filtered (country, duration range, travel month) and sorted, one page."""
    cards_sql = TOUR_CARDS_SQL if await has_text_updated_at(pool) else TOUR_CARDS_SQL_PRE_359
    rows = await pool.fetch(cards_sql, q["country"], q["min_days"], q["max_days"])
    cards = [_card(r) for r in rows]
    if q["month"]:
        # A tour whose best time names no month is not excluded: unknown is not "wrong season".
        cards = [c for c in cards
                 if (m := months_from_text(c["best_time_to_go"])) is None or q["month"] in m]
    cards = sort_cards(cards, q["sort"])
    page = cards[q["offset"]: q["offset"] + q["limit"]]
    await fill_fallback_covers(page, pool=pool)
    return {
        "filters": {k: q[k] for k in ("country", "min_days", "max_days", "month", "sort")},
        "total": len(cards),
        "limit": q["limit"],
        "offset": q["offset"],
        "tours": page,
    }


# AA-1029 (root ADR 0005 Consequences, ADR 0019 b15): the public "from" price of a tour comes only from AA-Booking's
# contract view booking.v_from_prices (price.from.v1, Booking bk-039, SELECT to role tripplanner): the suggested retail
# price per person for 2 travellers. TripPlanner never computes a price. ADR 0019 d10 moves tour reads to the per-tenant
# catalog.v_tenant_tour_v1; until that view exists this is the AA catalogue path. Unreadable (bk-039 not applied, no
# grant) or no row: no price is shown.
FROM_PRICE_SQL = """
    SELECT amount::text AS amount, currency, basis, pax, season, valid_to
    FROM booking.v_from_prices
    WHERE source_system = $1 AND source_id = $2
"""


async def from_price(pool: Any, source_system: str, source_id: str) -> Optional[dict]:
    """The tour's public from price ({amount, currency, basis, pax, season, valid_to}) or None; never raises."""
    try:
        row = await pool.fetchrow(FROM_PRICE_SQL, source_system, source_id)
    except Exception as exc:  # noqa: BLE001 — degrade to "no price shown"
        print(json.dumps({"evt": "from_price_unreadable", "error": type(exc).__name__}))
        return None
    if not row or row["amount"] is None:
        return None
    return {"amount": str(row["amount"]), "currency": str(row["currency"]).strip(), "basis": row["basis"],
            "pax": row["pax"], "season": row["season"], "valid_to": _iso(row["valid_to"])}


async def tour_detail(slug: str, *, pool: Any) -> Optional[dict]:
    """One tour as catalog.tour v1 (+ photo URLs). Matches the slug, else the slug's source-id
    suffix (a title change moves the slug; `slug` in the answer is the current one, so the page
    can redirect). None when the tour is not in the catalog."""
    slug = (slug or "").strip().lower()
    by_slug_sql = TOUR_BY_SLUG_SQL if await has_text_updated_at(pool) else TOUR_BY_SLUG_SQL_PRE_359
    t = await pool.fetchrow(by_slug_sql, slug, source_id_suffix(slug))
    if t is None:
        return None
    tour_id = t["tour_id"]
    days = await pool.fetch(TOUR_DAYS_SQL, tour_id)
    places = await pool.fetch(TOUR_PLACES_SQL, tour_id)
    photos = await pool.fetch(TOUR_PHOTOS_SQL, tour_id)
    line_ids = sorted({p["destination_id"] for p in places if _geo(p)["precision"] == "line" and p["destination_id"]})
    shapes = {r["destination_id"]: _json(r["shape_lo"])
              for r in await pool.fetch(LINE_SHAPES_LO_SQL, line_ids)} if line_ids else {}
    out = {
        "contract": "catalog.tour",
        "version": 1.2,
        "source_system": t["source_system"],
        "source_id": t["source_id"],
        "tour_id": tour_id,
        "source_version": t["source_version"],
        "sku": t["sku"],
        "slug": t["slug"],
        "title": t["title"],
        "subtitle": t["subtitle"],
        "summary": t["summary"],
        "description": t["description"],
        "highlights": _str_list(t["highlights"]),
        "country": t["country"],
        "country_slug": slugify(t["country"]),
        "duration_raw": t["duration_raw"],
        "duration_days": t["duration_days"],
        "activities": _str_list(t["activities"]),
        "inclusions": t["inclusions"],
        "exclusions": t["exclusions"],
        "best_time_to_go": t["best_time_to_go"],
        "group_size": t["group_size"],
        "lifecycle_stage": t["lifecycle_stage"],
        # Shown by the page when `days` is empty (a legacy, non-canonical itinerary text).
        "itinerary_text": t["itinerary_text"],
        "cover_url": photo_url(t["cover_photo_path"], "large"),
        "cover_source": "tour" if t["cover_photo_path"] else None,
        "cover_place": None,
        "photo_count": t["photo_count"] or 0,
        "published_at": _iso(t["published_at"]),
        "updated_at": _iso(t["updated_at"]),
        "content_hash": t["content_hash"],
        "ai": catalog_ai_mark(t["text_updated_at"] or t["updated_at"], t["published_at"]),
        "from_price": await from_price(pool, t["source_system"], t["source_id"]),
        "days": [
            {"day_number": d["day_number"], "title": d["title"], "body": d["body"],
             "places": list(d["places"] or [])}
            for d in days
        ],
        "places": [
            {k: p[k] for k in ("day_number", "position", "place_name", "place_card_id",
                               "place_display_name", "locality", "region", "country",
                               "destination_id", "destination_name", "atom_count")}
            | {"lat": _num(p["lat"]), "lng": _num(p["lng"]),
               "activity_types": list(p["activity_types"] or []),
               # AA-847 (ADR 0007): 'area' is drawn as an area; 'geoapify' needs the attribution
               **_geo(p),
               # AA-847 slice 6d (catalog.tour v1.2): a 'line' place is drawn as a line, never a pin
               **_segment(p, shapes)}
            for p in places
        ],
        "photos": [
            {"photo_id": p["photo_id"], "path": p["path"], "place_label": p["place_label"],
             "destination_id": p["destination_id"], "width": p["width"], "height": p["height"],
             "position": p["position"], "url": photo_url(p["path"], "large"),
             "url_small": photo_url(p["path"], "small")}
            for p in _unique_paths(photos)
        ],
    }
    # The hero falls back to a destination photo only when the tour has no photo at all.
    if not out["photos"]:
        await fill_fallback_covers([out], pool=pool)
    return out



def _unique_paths(rows: Any) -> list:
    """Rows in order, each photo ``path`` once (first occurrence wins). AA-995: copies of the same file keep their
    own photo_id but share the canonical path (CIS migration 290), so a path seen before is the same picture."""
    seen: set[str] = set()
    out = []
    for r in rows:
        if r["path"] in seen:
            continue
        seen.add(r["path"])
        out.append(r)
    return out


def _suffix(source_id: str) -> str:
    """The slug's source-id suffix of a catalog key (same rule as catalog.v_tour.slug, CIS 253)."""
    return (source_id or "").replace("-", "")[:8].lower()


async def _tombstone(pool: Any, sql: str, *args: Any) -> Optional[list]:
    """Rows of a tombstone read, or None when it cannot be read (CIS 274 not applied yet, grant missing): the
    caller then answers as before L6 (404), never 500."""
    try:
        return list(await pool.fetch(sql, *args))
    except Exception as exc:  # noqa: BLE001 — degrade to the pre-L6 answer
        print(json.dumps({"evt": "tour_tombstone_unreadable", "error": type(exc).__name__}))
        return None


async def tour_gone(slug: str, *, pool: Any) -> Optional[dict]:
    """For a slug the catalog does not serve: {"state": "retired" | "paused", "reason"} when its source-id suffix
    names a key in the tombstone (retired wins when two keys share the suffix), else None (never served, unknown, or
    the tombstone cannot be read)."""
    slug = (slug or "").strip().lower()
    # Linear check of the "-<8 hex>" suffix (no backtracking regex over user input; CodeQL py/polynomial-redos).
    suffix = slug[-8:]
    if len(slug) < 10 or slug[-9] != "-" or not re.fullmatch(r"[0-9a-f]{8}", suffix):
        return None
    rows = await _tombstone(pool, TOMBSTONE_BY_SUFFIX_SQL, suffix)
    if not rows:
        return None
    best = next((r for r in rows if r["state"] == "retired"), rows[0])
    return {"state": "retired" if best["state"] == "retired" else "paused", "reason": best["reason"]}


async def retired_suffixes(*, pool: Any) -> dict:
    """Slug suffixes of the retired tours, for the frontend proxy's 410 (frontend/lib/goneTours.ts). A suffix that
    a served tour also has is left out, so a live page is never answered 410."""
    rows = await _tombstone(pool, RETIRED_KEYS_SQL)
    if rows is None:
        return {"suffixes": [], "tombstone": "unavailable"}
    served = {(r["slug"] or "")[-8:] for r in await pool.fetch(SERVED_SLUGS_SQL)}
    return {"suffixes": sorted({_suffix(r["source_id"]) for r in rows} - served), "tombstone": "ok"}

async def list_countries(*, pool: Any) -> dict:
    rows = await pool.fetch(COUNTRIES_SQL)
    # A country none of whose tours has a photo shows its best-covered destination instead.
    bare = sorted({r["country"].lower() for r in rows if not r["cover_photo_path"]})
    fallback: dict[str, str] = {}
    if bare:
        for r in await pool.fetch(COUNTRY_COVERS_SQL, bare):
            fallback.setdefault(r["country_key"], r["cover_photo_path"])
    out = []
    for r in rows:
        path = r["cover_photo_path"] or fallback.get(r["country"].lower())
        out.append({"country": r["country"], "slug": slugify(r["country"]), "tour_count": r["tour_count"],
                    "min_days": r["min_days"], "max_days": r["max_days"],
                    "cover_url": photo_url(path, "large"), "cover_url_small": photo_url(path, "small"),
                    "updated_at": _iso(r["updated_at"])})
    return {"countries": out}


def _geo(r: Any) -> dict:
    """``located_by`` / ``precision`` of a v_tour_place row (None when the row has no such column)."""
    keys = r.keys() if hasattr(r, "keys") else ()
    return {k: (r[k] if k in keys else None) for k in ("located_by", "precision")}


def _segment(r: Any, shapes: dict) -> dict:
    """catalog.tour v1.2 segment fields of a v_tour_place row (+ the line's shape_lo); {} on a row without them."""
    keys = r.keys() if hasattr(r, "keys") else ()
    if "segment" not in keys:
        return {}
    out = {"segment": _json(r["segment"]), "segment_km": _num(r["segment_km"])}
    out.update({k: r[k] for k in SEGMENT_KEYS})
    if r["precision"] == "line":
        out["shape_lo"] = shapes.get(r["destination_id"])
    return out


def aggregate_places(rows: Iterable[Any], limit: int = TOP_PLACES_PER_COUNTRY) -> list[dict]:
    """Group place rows of a country's tours by destination: how many tours pass, top activities."""
    by: dict[str, dict] = {}
    for r in rows:
        d = by.setdefault(r["destination_id"], {
            "destination_id": r["destination_id"], "name": r["destination_name"],
            "lat": _num(r["lat"]), "lng": _num(r["lng"]), "_tours": set(), "_acts": {}, **_geo(r),
        })
        d["_tours"].add(r["tour_id"])
        for a in r["activity_types"] or []:
            d["_acts"][a] = d["_acts"].get(a, 0) + 1
    out = []
    for d in by.values():
        acts = sorted(d.pop("_acts").items(), key=lambda kv: (-kv[1], kv[0]))
        d["tour_count"] = len(d.pop("_tours"))
        d["activity_types"] = [a for a, _ in acts[:4]]
        out.append(d)
    out.sort(key=lambda d: (-d["tour_count"], d["name"] or ""))
    return out[:limit]


def tour_facets(card: dict, place_rows: Iterable[Any]) -> dict:
    """AA-1342: the filter facts of one tour of a country page's full list (no extra read).

    `activity_types`: the place activity types of its days (catalog.v_tour_place rows the page already read), most
    frequent first then by name; `months`: the travel months its best_time_to_go names (months_from_text), sorted, or
    None when it names no month (the list then keeps the tour under every month: unknown is not "wrong season")."""
    acts: dict[str, int] = {}
    for r in place_rows:
        if r["tour_id"] != card["tour_id"]:
            continue
        for a in r["activity_types"] or []:
            acts[a] = acts.get(a, 0) + 1
    months = months_from_text(card.get("best_time_to_go"))
    return {
        "activity_types": [a for a, _ in sorted(acts.items(), key=lambda kv: (-kv[1], kv[0]))],
        "months": sorted(months) if months else None,
    }


async def destination_page(country: str, *, pool: Any) -> Optional[dict]:
    """Country page data: stats, top tours, place highlights with lat/lng, photos.

    No editorial intro exists in the catalog yet (CIS has no country content in contract v1), so
    the answer carries facts only (counts, day range, top activities); the page writes its intro
    from those. None when the country has no listed tour."""
    cslug = slugify(country)
    if not cslug:
        return None
    rows = await pool.fetch(TOUR_CARDS_SQL, cslug, None, None)
    if not rows:
        return None
    cards = sort_cards([_card(r) for r in rows], "featured")
    days = [c["duration_days"] for c in cards if c["duration_days"]]
    place_rows = await fetch_place_read(pool, COUNTRY_PLACES_SQL, [c["tour_id"] for c in cards])
    geo_rows = [r for r in place_rows if r["lat"] is not None and r["lng"] is not None]
    places = aggregate_places(geo_rows)
    ids = [p["destination_id"] for p in places]
    covers = {r["destination_id"]: r for r in await pool.fetch(DESTINATION_COVERS_SQL, ids)} if ids else {}
    for p in places:
        c = covers.get(p["destination_id"])
        p["cover_url"] = photo_url(c["cover_photo_path"], "small") if c else None
        # AA-847 slice 6d: a line place (river, road, trail) is drawn from its shape, never a pin
        if c is not None and "shape_lo" in c.keys() and p.get("precision") == "line":
            p["shape_lo"] = _json(c["shape_lo"])
    photos = []
    if ids:
        rank = {d: i for i, d in enumerate(ids)}  # gallery follows the place ranking
        prow = sorted(await pool.fetch(DESTINATION_PHOTOS_SQL, ids),
                      key=lambda r: (r["position"], rank.get(r["destination_id"], 1_000)))
        for r in _unique_paths(prow):  # AA-995: one picture once, even when several places share it
            photos.append({"photo_id": r["photo_id"], "destination_id": r["destination_id"],
                           "place_label": r["place_label"], "width": r["width"], "height": r["height"],
                           "url": photo_url(r["path"], "large"), "url_small": photo_url(r["path"], "small")})
            if len(photos) == GALLERY_PHOTOS_PER_COUNTRY:
                break
    acts: dict[str, int] = {}
    for r in geo_rows:
        for a in r["activity_types"] or []:
            acts[a] = acts.get(a, 0) + 1
    name = cards[0]["country"]
    # Hero: a tour's own cover, else the first place photo of the gallery (taken before the
    # listed tours get their destination fallbacks, so a tour photo always wins).
    hero = next((c["cover_url"] for c in cards if c["cover_url"]), None) or (photos[0]["url"] if photos else None)
    # AA-1342: every tour of the country (the page lists, filters and pages them all; the S300 audit found 12 of 81
    # shown), each with its filter facts. Same reads as before: the cover fallback now runs over the whole list with
    # the place rows already read (one destination-cover read for more ids), and `tours` stays the featured first page.
    by_tour: dict[str, list] = {}
    for r in place_rows:
        by_tour.setdefault(r["tour_id"], []).append(r)
    await fill_fallback_covers(cards, pool=pool, place_rows=place_rows)
    for c in cards:
        c.update(tour_facets(c, by_tour.get(c["tour_id"], [])))
    top = cards[:TOP_TOURS_PER_COUNTRY]
    return {
        "country": name,
        "slug": cslug,
        "tour_count": len(cards),
        "min_days": min(days) if days else None,
        "max_days": max(days) if days else None,
        "top_activities": [a for a, _ in sorted(acts.items(), key=lambda kv: (-kv[1], kv[0]))[:6]],
        "cover_url": hero,
        "tours": top,
        "tour_list": cards,
        "places": places,
        "photos": photos,
    }


async def sitemap(*, pool: Any) -> dict:
    rows = await pool.fetch(SITEMAP_SQL)
    countries: dict[str, dict] = {}
    for r in rows:
        if r["country"]:
            s = slugify(r["country"])
            c = countries.setdefault(s, {"slug": s, "country": r["country"], "updated_at": None})
            u = _iso(r["updated_at"])
            if u and (c["updated_at"] is None or u > c["updated_at"]):
                c["updated_at"] = u
    return {
        "tours": [{"slug": r["slug"], "updated_at": _iso(r["updated_at"])} for r in rows],
        "countries": sorted(countries.values(), key=lambda c: c["slug"]),
    }
