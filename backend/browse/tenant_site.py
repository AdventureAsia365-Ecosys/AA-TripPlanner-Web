"""AA-1038 R5 slice 2 (root ADR 0019 d10): which tenant a /{slug} path is, for the BFF.

GET /browse/tenant/{slug} reads the CIS contract view catalog.v_tenant_tripplanner_v1 (CIS 379, tenant.entitlements.v1
1.4, SELECT to role tripplanner): one row per tenant with a TripPlanner subscription. The BFF calls it server-side
(behind the edge key) before it signs a tenant assertion (backend/shared/tenant_assertion.py), and the /{slug} pages
call it to decide between the planner and a 404.

Only a SERVED tenant is answered (in service and tp.hosted live); an unknown slug, a tenant without the add-on, a
suspended tenant and a slug of the wrong shape are all the same 404, so the answer says nothing about which one it was.
The view does not exist or is not granted (42P01 / 42501: CIS 379 not applied yet): no tenant can be served, so every
slug is a 404 and one log line says why; the bare path keeps the default tenant, so nothing that works today depends
on this view. Any other read error (pool, connection, timeout) is TenantLookupUnavailable, which the route answers 503
no-store: a transient failure must never look like "no such tenant" (the BFF caches a 404 for 30 s, never a 503).

AA-1090 R8: GET /browse/tenant-host/{host} answers the same served tenant for an ACTIVE custom host of its site (an
agency's own domain, e.g. trip.<agency domain>): CIS 429 appends custom_domains (text[]) to the view, filled by the
CIS job that attached the host to the TripPlanner agency CloudFront distribution. The web proxy calls it for a request whose
Host is not one of our own hosts. Before CIS 429 the column is absent (42703): every host is a 404, as for the view.

AA-1486: the view appends the agency's intro text and logo (tenant.entitlements.v1 1.16). While those columns are
absent (42703) the read runs once more with the 1.15 columns and one log line says so: the site is served without them.

The answer carries what the planner needs to brand the site (name, theme, locale, the BO-8 badge flag) and the tenant
id the BFF signs. It holds no personal data. The theme is passed through filtered: only names and values of the shape
the CIS CHECK allows (a second check, so a bad row can never reach a CSS variable).
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from backend.shared.tenant_assertion import SLUG_RE

VIEW = "catalog.v_tenant_tripplanner_v1"
# Column names, never * (the CIS test test_aa1038_migration_379.py runs the statement without the brand columns as
# tripplanner).
_COLUMNS = "tenant_id, slug, name, kind, in_service, served, tp_launcher, tp_branding, theme, locale"
# AA-1486: appended by tenant.entitlements.v1 1.16; absent before that CIS migration (_fetch).
_BRAND_COLUMNS = "intro_text, logo_path, logo_width, logo_height"
_BY_SLUG = f"FROM {VIEW} WHERE slug = $1"
TENANT_SQL = f"SELECT {_COLUMNS}, {_BRAND_COLUMNS} {_BY_SLUG}"
TENANT_SQL_NO_BRAND = f"SELECT {_COLUMNS} {_BY_SLUG}"

# AA-1090: the same columns for a request Host (CIS 429 custom_domains; a host is unique across tenants in CIS).
_BY_HOST = f"FROM {VIEW} WHERE $1 = ANY (custom_domains)"
HOST_SQL = f"SELECT {_COLUMNS}, {_BRAND_COLUMNS} {_BY_HOST}"
HOST_SQL_NO_BRAND = f"SELECT {_COLUMNS} {_BY_HOST}"
# AA-1485: the name shape() answers, by tenant id (a planner request carries the id, not the name).
NAME_SQL = f"SELECT name FROM {VIEW} WHERE tenant_id = $1::uuid"  # noqa: S608 — a constant view name
# A lower-case host name (CIS 428 tenant_tripplanner_domain_domain_chk), at most 253 characters.
HOST_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])?$")

_TOKEN_RE = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
_COLOUR_RE = re.compile(r"^#[0-9a-f]{6}$")
# AA-1486: the only form of a logo path (the CIS contract); any other value is dropped, never put in a page.
_LOGO_PATH_RE = re.compile(r"agency-logos/[0-9a-f-]{36}-logo\.webp\?v=[0-9a-f]{12}")
LOCALES = ("en", "vi")
# The SQLSTATEs that mean "the view is not there for this role" (a deploy before CIS 379): a 404, not a 503.
VIEW_ABSENT_SQLSTATES = frozenset({"42P01", "42501"})
# AA-1090: and "the custom_domains column is not there yet" (a deploy before CIS 429).
COLUMN_ABSENT_SQLSTATE = "42703"
HOST_ABSENT_SQLSTATES = VIEW_ABSENT_SQLSTATES | {COLUMN_ABSENT_SQLSTATE}


class TenantLookupUnavailable(Exception):
    """The lookup could not run (database or pool error): the answer is unknown, not "no such tenant"."""


def _theme(raw: Any) -> dict[str, str]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items()
            if isinstance(k, str) and _TOKEN_RE.match(k) and isinstance(v, str) and _COLOUR_RE.match(v)}


def _logo(row: Any) -> Optional[dict]:
    """The agency's logo on the photo CDN, or None: no logo, a path of another form, or no usable size."""
    path, width, height = row.get("logo_path"), row.get("logo_width"), row.get("logo_height")
    if not isinstance(path, str) or not _LOGO_PATH_RE.fullmatch(path):
        return None
    if not all(type(side) is int and side > 0 for side in (width, height)):
        return None
    return {"path": path, "width": width, "height": height}


def _intro(row: Any) -> Optional[str]:
    """The agency's own introduction as plain text (the page renders it as text), or None."""
    text = row.get("intro_text")
    return text.strip() or None if isinstance(text, str) else None


def shape(row: Any) -> dict:
    """The JSON answer of a served tenant row."""
    locale = row["locale"] if row["locale"] in LOCALES else "en"
    return {
        "tenant_id": str(row["tenant_id"]),
        "slug": row["slug"],
        "name": row["name"],
        "kind": row["kind"],
        "launcher": bool(row["tp_launcher"]),
        "branding_badge": bool(row["tp_branding"]),
        "theme": _theme(row["theme"]),
        "locale": locale,
        "intro": _intro(row),
        "logo": _logo(row),
    }


async def _fetch(pool: Any, sql: str, sql_no_brand: str, value: str) -> Any:
    """The row of `sql`; read once more without the AA-1486 columns when the view does not have them yet."""
    try:
        return await pool.fetchrow(sql, value)
    except Exception as exc:  # noqa: BLE001 — every other error is the caller's
        if getattr(exc, "sqlstate", None) != COLUMN_ABSENT_SQLSTATE:
            raise
        print(json.dumps({"evt": "tenant_brand_columns_absent", "error": type(exc).__name__}))
    return await pool.fetchrow(sql_no_brand, value)


async def lookup(slug: str, *, pool: Any) -> Optional[dict]:
    """The served tenant of `slug`, or None (unknown, not served, wrong shape, or the view absent before CIS 379).
    Raises TenantLookupUnavailable on any other read error."""
    if not isinstance(slug, str) or not SLUG_RE.match(slug):
        return None
    try:
        row = await _fetch(pool, TENANT_SQL, TENANT_SQL_NO_BRAND, slug)
    except Exception as exc:  # noqa: BLE001 — only the type is logged, never str(exc) (asyncpg echoes values)
        if getattr(exc, "sqlstate", None) in VIEW_ABSENT_SQLSTATES:
            print(json.dumps({"evt": "tenant_view_unreadable", "error": type(exc).__name__}))
            return None
        print(json.dumps({"evt": "tenant_lookup_failed", "error": type(exc).__name__}))
        raise TenantLookupUnavailable(type(exc).__name__) from None
    if row is None or not row["served"] or not row["in_service"]:
        return None
    return shape(row)


async def display_name(tenant_id: str, *, pool: Any) -> Optional[str]:
    """The public name of a tenant's site, as its pages show it; None when there is no row or the read fails (the caller
    then uses neutral words). Never raises."""
    try:
        row = await pool.fetchrow(NAME_SQL, tenant_id)
    except Exception as exc:  # noqa: BLE001 — only the type is logged, never str(exc) (asyncpg echoes values)
        print(json.dumps({"evt": "tenant_name_unreadable", "error": type(exc).__name__}))
        return None
    return row["name"] if row is not None else None


def normalise_host(host: str) -> str:
    """The host as CIS stores it: lower-case, without a port or a trailing root dot."""
    host = host.strip().lower()
    if host.startswith("["):          # an IPv6 literal is never a tenant host
        return ""
    return host.split(":", 1)[0].rstrip(".")


async def lookup_host(host: str, *, pool: Any) -> Optional[dict]:
    """The served tenant whose site has ``host`` as an active custom domain, or None (unknown, not served, a bad
    shape, or CIS 379 / 428 not applied yet). Raises TenantLookupUnavailable on any other read error."""
    if not isinstance(host, str):
        return None
    host = normalise_host(host)
    if not HOST_RE.match(host):
        return None
    try:
        row = await _fetch(pool, HOST_SQL, HOST_SQL_NO_BRAND, host)
    except Exception as exc:  # noqa: BLE001 — only the type is logged, never str(exc) (asyncpg echoes values)
        if getattr(exc, "sqlstate", None) in HOST_ABSENT_SQLSTATES:
            print(json.dumps({"evt": "tenant_host_unreadable", "error": type(exc).__name__}))
            return None
        print(json.dumps({"evt": "tenant_host_lookup_failed", "error": type(exc).__name__}))
        raise TenantLookupUnavailable(type(exc).__name__) from None
    if row is None or not row["served"] or not row["in_service"]:
        return None
    return shape(row)
