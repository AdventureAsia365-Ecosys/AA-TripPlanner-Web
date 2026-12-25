"""S299 (C4.3 W49 finding 2) — the tour page read (TOUR_BY_SLUG_SQL) resolves the tour key first, on a real Postgres.

Runs only with ``pytest --pg-dsn postgresql://postgres@127.0.0.1:<port>/postgres`` against a throwaway LOCAL Postgres
(non-local hosts are refused). The test creates and drops its own ``tp_s299_*`` database and two ``tp_s299_*`` roles.

catalog.v_tour is rebuilt here from CIS's own view bodies (catalog._live_tour of CIS 273, shared.v_tour_photos of CIS
290, catalog.v_tour of CIS 359, copied verbatim) over stand-in base tables with the indexes, FORCE RLS and policies
the shared RDS has (root docs/architecture/db-schema-reference.md). The view is owned by a catalog_owner stand-in and
read by a tripplanner stand-in, so the security_barrier pushdown rules are the real ones.

What is checked:
  * parity: the S298 statement and the S299 statement return the same row (every column, same values) for every live
    tour's slug, an old slug that only shares the source-id suffix, two keys sharing a suffix, a non-live tour, a slug
    without a suffix and an unknown slug; also the *_PRE_359 twins;
  * plan: the S299 statement reads the whole tour row (content_hash, duration_days, photos) for ONE tour only: the
    outer v_tour read is keyed by the resolved tour_id (an index condition on published_tours / raw_tours), while the
    S298 statement builds every column for every live tour.
"""
from __future__ import annotations

import json
import uuid
from urllib.parse import urlparse, urlunparse

import pytest

asyncpg = pytest.importorskip("asyncpg")

from backend.browse import catalog as cat  # noqa: E402
from backend.browse import tenant_tours  # noqa: E402

# The S298 statement (before S299), the parity reference (AA-1480 put the cover URLs in the place of the
# cover path, in both).
TOUR_BY_SLUG_SQL_S298 = """
    SELECT t.source_system, t.source_id, t.tour_id::text AS tour_id, t.source_version, t.sku, t.slug,
           t.title, t.subtitle, t.summary, t.description, t.highlights, t.country, t.duration_raw,
           t.duration_days, t.activities, t.inclusions, t.exclusions, t.best_time_to_go, t.group_size,
           t.lifecycle_stage, t.itinerary_text, t.cover_url_large, t.cover_url_medium,
           t.cover_url_small, t.photo_count, t.published_at, t.updated_at, t.content_hash, t.text_updated_at
    FROM catalog.v_tour t
    WHERE t.slug = $1 OR left(replace(t.source_id, '-', ''), 8) = $2
    ORDER BY (t.slug = $1) DESC
    LIMIT 1
"""
TOUR_BY_SLUG_SQL_S298_PRE_359 = TOUR_BY_SLUG_SQL_S298.replace(cat._TEXT_TS, cat._TEXT_TS_PRE_359)

AA_MASTER = "00000000-0000-0000-0000-000000000001"


def schema_sql(owner: str, reader: str) -> str:
    """Stand-in base tables + CIS's view bodies (273 / 290 / 359), owned by ``owner``, readable by ``reader``."""
    return f"""
CREATE SCHEMA gold_aa_internal; CREATE SCHEMA silver_aa_internal; CREATE SCHEMA shared; CREATE SCHEMA catalog;
GRANT USAGE ON SCHEMA gold_aa_internal, silver_aa_internal, shared TO {owner};
GRANT USAGE, CREATE ON SCHEMA catalog, shared TO {owner};
GRANT USAGE ON SCHEMA catalog TO {reader};
CREATE TABLE gold_aa_internal.published_tours (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tour_id uuid UNIQUE NOT NULL, tenant_id uuid NOT NULL,
    master_status text NOT NULL, deleted_at timestamptz, aa_name varchar(500), aa_subtitle varchar(500),
    aa_summary text, aa_description text, aa_highlights jsonb, aa_itineraries text, published_at timestamptz,
    updated_at timestamptz NOT NULL);
CREATE INDEX idx_aa_internal_published_at ON gold_aa_internal.published_tours (published_at DESC);
CREATE TABLE silver_aa_internal.raw_tours (
    tour_id uuid PRIMARY KEY, tenant_id uuid NOT NULL, source_key text, source_version smallint, sku text,
    country text, duration text, inclusions text, exclusions text, activities jsonb,
    best_time_to_go varchar(500), group_size text, lifecycle_stage text, source_status text NOT NULL,
    deleted_at timestamptz);
CREATE INDEX raw_tours_source_key_idx ON silver_aa_internal.raw_tours (source_key);
CREATE INDEX idx_aa_internal_raw_tours_country ON silver_aa_internal.raw_tours (country);
CREATE TABLE shared.place_photo (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tour_id uuid, destination_id uuid, place_label text,
    width int, height int, match_source text, updated_at timestamptz, file_name text, sha256 text, status text,
    s3_key_large text, s3_key_medium text, s3_key_small text, created_at timestamptz);
-- CIS 566 reads the setting cis.photos.public_host here
CREATE TABLE shared.v_photo_public_host (public_host text NOT NULL);
INSERT INTO shared.v_photo_public_host VALUES ('cis_api');
CREATE INDEX place_photo_tour_idx ON shared.place_photo (tour_id) WHERE tour_id IS NOT NULL;
CREATE INDEX place_photo_sha256_matched_idx ON shared.place_photo (sha256, created_at, id)
    WHERE status = 'matched' AND s3_key_large IS NOT NULL AND sha256 IS NOT NULL;
GRANT SELECT ON gold_aa_internal.published_tours, silver_aa_internal.raw_tours, shared.place_photo,
    shared.v_photo_public_host TO {owner};
ALTER TABLE gold_aa_internal.published_tours ENABLE ROW LEVEL SECURITY;
ALTER TABLE gold_aa_internal.published_tours FORCE ROW LEVEL SECURITY;
ALTER TABLE silver_aa_internal.raw_tours ENABLE ROW LEVEL SECURITY;
ALTER TABLE silver_aa_internal.raw_tours FORCE ROW LEVEL SECURITY;
CREATE POLICY catalog_owner_aa_master_read ON gold_aa_internal.published_tours FOR SELECT TO {owner}
    USING (tenant_id = '{AA_MASTER}'::uuid);
CREATE POLICY catalog_owner_aa_master_read ON silver_aa_internal.raw_tours FOR SELECT TO {owner}
    USING (tenant_id = '{AA_MASTER}'::uuid);
CREATE POLICY tenant_isolation ON gold_aa_internal.published_tours
    USING (tenant_id = (NULLIF(current_setting('app.tenant_id', true), ''))::uuid);
CREATE POLICY tenant_isolation ON silver_aa_internal.raw_tours
    USING (tenant_id = (NULLIF(current_setting('app.tenant_id', true), ''))::uuid);

SET ROLE {owner};
-- CIS 566: shared.photo_public_url (verbatim body)
CREATE FUNCTION shared.photo_public_url(photo_id uuid, size text, s3_key_large text, s3_key_medium text,
                                        s3_key_small text, sha256 text, public_host text)
    RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path = pg_catalog
AS $fn$
    SELECT CASE
             WHEN size IS NULL OR size NOT IN ('large', 'medium', 'small') THEN NULL
             WHEN public_host = 'cdn' AND k.s3_key ~ '^photos/[A-Za-z0-9_.~/-]+$'
             THEN 'https://img.lumiguides.it.com/' || substr(k.s3_key, 8)
                  || CASE WHEN sha256 <> '' THEN '?v=' || left(sha256, 12) ELSE '' END
             ELSE 'https://api-cis.lumiguides.it.com/content/photos/' || photo_id::text || '?size=' || size
           END
      FROM (SELECT CASE size WHEN 'large' THEN s3_key_large
                             WHEN 'medium' THEN COALESCE(s3_key_medium, s3_key_large)
                             WHEN 'small' THEN s3_key_small END AS s3_key) k
$fn$;
-- CIS 290: shared.v_tour_photos, the URL columns of CIS 566 appended
CREATE VIEW shared.v_tour_photos AS
SELECT p.tour_id, p.id AS photo_id, '/content/photos/' || COALESCE(c.id, p.id)::text AS path, p.place_label,
       p.destination_id, p.width, p.height, p.match_source, p.updated_at,
       row_number() OVER (PARTITION BY p.tour_id
                          ORDER BY (p.match_source = 'manual') DESC, p.file_name) AS position,
       shared.photo_public_url(f.id, 'large', f.s3_key_large, f.s3_key_medium, f.s3_key_small, f.sha256,
                               h.public_host) AS url_large,
       shared.photo_public_url(f.id, 'medium', f.s3_key_large, f.s3_key_medium, f.s3_key_small, f.sha256,
                               h.public_host) AS url_medium,
       shared.photo_public_url(f.id, 'small', f.s3_key_large, f.s3_key_medium, f.s3_key_small, f.sha256,
                               h.public_host) AS url_small
  FROM shared.place_photo p
  LEFT JOIN LATERAL (
        SELECT q.id FROM shared.place_photo q
         WHERE q.sha256 = p.sha256 AND q.status = 'matched' AND q.s3_key_large IS NOT NULL
         ORDER BY q.created_at, q.id LIMIT 1) c ON p.sha256 IS NOT NULL
  LEFT JOIN shared.place_photo f ON f.id = COALESCE(c.id, p.id)
 CROSS JOIN shared.v_photo_public_host h
 WHERE p.status = 'matched' AND p.tour_id IS NOT NULL AND p.s3_key_large IS NOT NULL;

-- CIS 273: catalog._live_tour (verbatim body)
CREATE VIEW catalog._live_tour AS
SELECT rt.tour_id,
       rt.source_key AS source_id,
       rt.source_version, rt.sku, rt.country, rt.duration, rt.inclusions, rt.exclusions,
       rt.activities, rt.best_time_to_go, rt.group_size, rt.lifecycle_stage,
       pt.aa_name, pt.aa_subtitle, pt.aa_summary, pt.aa_description, pt.aa_highlights,
       pt.aa_itineraries, pt.published_at,
       pt.updated_at AS master_updated_at
  FROM gold_aa_internal.published_tours pt
  JOIN silver_aa_internal.raw_tours rt ON rt.tour_id = pt.tour_id
 WHERE pt.tenant_id = '{AA_MASTER}'::uuid
   AND pt.master_status = 'active'
   AND pt.deleted_at IS NULL
   AND rt.source_status = 'active'
   AND rt.deleted_at IS NULL;

-- CIS 359: catalog.v_tour, the cover URLs of CIS 566 appended
CREATE VIEW catalog.v_tour WITH (security_barrier = true) AS
WITH enriched AS (
    SELECT l.*,
           cover.path AS cover_photo_path, cover.url_large AS cover_url_large,
           cover.url_medium AS cover_url_medium, cover.url_small AS cover_url_small,
           COALESCE(photos.n, 0) AS photo_count,
           photos.last_update AS photos_updated_at,
           COALESCE(
               substring(lower(l.duration) FROM '(\\d+)\\s*-?\\s*days?')::int,
               (SELECT max(CASE WHEN m[2] IS NOT NULL AND (m[2])::int > (m[1])::int
                                     AND (m[2])::int <= (m[1])::int + 14
                                THEN (m[2])::int ELSE (m[1])::int END)
                  FROM regexp_matches(l.aa_itineraries,
                                      '(?:^|\\n)Days?\\s+(\\d+)(?:[ \\t]*(?:[-–]|to)[ \\t]*(\\d{{1,3}}))?\\s+—', 'g') AS m)
           ) AS duration_days
      FROM catalog._live_tour l
      LEFT JOIN shared.v_tour_photos cover ON cover.tour_id = l.tour_id AND cover.position = 1
      LEFT JOIN LATERAL (
          SELECT count(*) AS n, max(p.updated_at) AS last_update
            FROM shared.v_tour_photos p
           WHERE p.tour_id = l.tour_id
      ) photos ON true
)
SELECT 'cis'::text                AS source_system,
       e.source_id,
       e.tour_id,
       e.source_version,
       e.sku,
       trim(BOTH '-' FROM left(regexp_replace(lower(e.aa_name || ' ' || COALESCE(e.country, '')),
                                              '[^a-z0-9]+', '-', 'g'), 80))
           || '-' || left(replace(e.source_id, '-', ''), 8) AS slug,
       e.aa_name                  AS title,
       e.aa_subtitle              AS subtitle,
       e.aa_summary               AS summary,
       e.aa_description           AS description,
       e.aa_highlights            AS highlights,
       e.country,
       e.duration                 AS duration_raw,
       e.duration_days,
       e.activities,
       e.inclusions,
       e.exclusions,
       e.best_time_to_go,
       e.group_size,
       e.lifecycle_stage::text    AS lifecycle_stage,
       e.aa_itineraries           AS itinerary_text,
       e.cover_photo_path,
       e.photo_count,
       e.published_at,
       GREATEST(e.published_at, e.master_updated_at, e.photos_updated_at) AS updated_at,
       md5(jsonb_build_array(
           e.aa_name, e.aa_subtitle, e.aa_summary, e.aa_description, e.aa_highlights, e.aa_itineraries,
           e.country, e.duration, e.activities, e.inclusions, e.exclusions, e.best_time_to_go,
           e.group_size, e.lifecycle_stage::text, e.sku, e.cover_photo_path
       )::text)                   AS content_hash,
       COALESCE(e.master_updated_at, e.published_at) AS text_updated_at,
       e.cover_url_large, e.cover_url_medium, e.cover_url_small
  FROM enriched e;
CREATE VIEW catalog.v_tour_photo WITH (security_barrier = true) AS
SELECT 'cis'::text AS source_system, t.source_id, p.tour_id, p.photo_id, p.path, p.place_label, p.destination_id,
       p.width, p.height, p.position, p.updated_at, p.url_large, p.url_medium, p.url_small
  FROM catalog._live_tour t
  JOIN shared.v_tour_photos p ON p.tour_id = t.tour_id;
RESET ROLE;
GRANT SELECT ON catalog.v_tour, catalog.v_tour_photo TO {reader};
"""


def seed_sql(n_tours: int, n_photo_tours: int, photos_per_tour: int) -> str:
    """Synthetic catalogue: ``n_tours`` raw tours (1 in 20 inactive source, 1 in 25 inactive Master, 1 in 40 retired),
    Master text of realistic size (multi-day itinerary with canonical day headings, some ranged), photos on the first
    ``n_photo_tours`` tours (shared files via sha256). Deterministic apart from the generated uuids."""
    return f"""
INSERT INTO silver_aa_internal.raw_tours
SELECT tid, '{AA_MASTER}', gen_random_uuid()::text, 1, CASE WHEN i % 4 = 0 THEN NULL ELSE 'SKU-' || i END,
       (ARRAY['Vietnam','Thailand','Cambodia','Laos','Sri Lanka','Myanmar','Indonesia','Japan'])[1 + i % 8],
       CASE WHEN i % 3 = 0 THEN (2 + i % 12) || ' days' ELSE 'Multi-day' END,
       repeat('Private guide and transfers. ', 20), repeat('International flights. ', 10),
       '["walking", "boat trip", "cycling"]'::jsonb, CASE WHEN i % 5 = 0 THEN NULL ELSE 'October to April' END,
       '2-12', CASE WHEN i % 40 = 0 THEN 'retired' ELSE 'active' END,
       CASE WHEN i % 20 = 0 THEN 'inactive' ELSE 'active' END, NULL
  FROM (SELECT i, gen_random_uuid() AS tid FROM generate_series(1, {n_tours}) i) s;
INSERT INTO gold_aa_internal.published_tours (tour_id, tenant_id, master_status, aa_name, aa_subtitle, aa_summary,
       aa_description, aa_highlights, aa_itineraries, published_at, updated_at)
SELECT r.tour_id, '{AA_MASTER}',
       CASE WHEN abs(hashtext(r.tour_id::text)) % 25 = 0 THEN 'inactive' ELSE 'active' END,
       'Tour ' || left(md5(r.tour_id::text), 10) || ' of ' || r.country, 'A subtitle',
       repeat('Summary text. ', 30), repeat('A long description of the tour with many words in it. ', 80),
       '["Private guide", "Hand-picked stays", "Local food"]'::jsonb,
       (SELECT string_agg(CASE WHEN d = 3 THEN 'Days 3-4' ELSE 'Day ' || d END || ' — Title of day ' || d
                          || E'\\n' || repeat('Body text of the day. ', 40), E'\\n')
          FROM generate_series(1, 2 + (abs(hashtext(r.tour_id::text)) % 12)) d WHERE d <> 4),
       now() - interval '30 days', now() - interval '3 days'
  FROM silver_aa_internal.raw_tours r;
INSERT INTO shared.place_photo (tour_id, place_label, width, height, match_source, updated_at, file_name, sha256,
       status, s3_key_large, s3_key_medium, s3_key_small, created_at)
SELECT t.tour_id, 'Label', 1600, 1067, CASE WHEN k = 1 THEN 'manual' ELSE 'auto' END,
       now() - (k || ' days')::interval, 'f' || k || '.jpg', md5((k % 7)::text || t.tour_id::text), 'matched',
       'photos/arcadia/f' || k || '-1600.webp', CASE WHEN k <> 1 THEN 'photos/arcadia/f' || k || '-960.webp' END,
       'photos/arcadia/f' || k || '-600.webp', now() - (k || ' hours')::interval
  FROM (SELECT tour_id FROM silver_aa_internal.raw_tours ORDER BY tour_id LIMIT {n_photo_tours}) t,
       generate_series(1, {photos_per_tour}) k;
ANALYZE;
"""


@pytest.fixture(scope="module")
def pg_dsn(request):
    dsn = request.config.getoption("--pg-dsn")
    if not dsn:
        pytest.skip("integration: pass --pg-dsn for a throwaway local Postgres")
    host = urlparse(dsn).hostname or "localhost"
    if host not in ("localhost", "127.0.0.1", "::1"):
        pytest.skip(f"integration tests only run against a local Postgres, not {host}")
    return dsn


@pytest.fixture
async def db(pg_dsn):
    """A seeded throwaway database; yields (connection as the reader role, superuser connection)."""
    tag = uuid.uuid4().hex[:8]
    name, owner, reader = f"tp_s299_{tag}", f"tp_s299_owner_{tag}", f"tp_s299_reader_{tag}"
    admin = await asyncpg.connect(pg_dsn)
    await admin.execute(f'CREATE ROLE "{owner}"')
    await admin.execute(f'CREATE ROLE "{reader}"')
    await admin.execute(f'CREATE DATABASE "{name}"')
    su = await asyncpg.connect(urlunparse(urlparse(pg_dsn)._replace(path=f"/{name}")))
    try:
        await su.execute(schema_sql(owner, reader))
        await su.execute(seed_sql(n_tours=120, n_photo_tours=40, photos_per_tour=4))
        rd = await asyncpg.connect(urlunparse(urlparse(pg_dsn)._replace(path=f"/{name}")))
        await rd.execute(f'SET ROLE "{reader}"')
        try:
            yield rd, su
        finally:
            await rd.close()
    finally:
        await su.close()
        await admin.execute(f'DROP DATABASE "{name}"')
        await admin.execute(f'DROP ROLE "{owner}"')
        await admin.execute(f'DROP ROLE "{reader}"')
        await admin.close()


def _cases(live: list, collision_slug: str, dead_slugs: list) -> list[tuple[str, str]]:
    out = []
    for r in live:
        out.append((r["slug"], cat.source_id_suffix(r["slug"])))                 # current slug
        old = "an-old-title-" + r["slug"][-8:]                                     # title changed: suffix only
        out.append((old, cat.source_id_suffix(old)))
    out.append((collision_slug, cat.source_id_suffix(collision_slug)))
    for s in dead_slugs:                                                           # not live: no row either way
        out.append((s, cat.source_id_suffix(s)))
    out += [("no-suffix-here", ""), ("unknown-tour-00000000", "00000000"), ("", "")]
    return out


async def test_tour_by_slug_matches_the_s298_statement_row_for_row(db):
    rd, su = db
    # Two live keys sharing the 8-char suffix: the slug match must win, an old slug picks one of them.
    a, b = await su.fetch("SELECT r.tour_id, r.source_key FROM silver_aa_internal.raw_tours r "
                          "JOIN gold_aa_internal.published_tours p USING (tour_id) "
                          "WHERE r.source_status = 'active' AND p.master_status = 'active' ORDER BY r.tour_id LIMIT 2")
    await su.execute("UPDATE silver_aa_internal.raw_tours SET source_key = left($1, 8) || substr(source_key, 9) "
                     "WHERE tour_id = $2", a["source_key"], b["tour_id"])
    live = await rd.fetch("SELECT slug, tour_id::text AS tour_id FROM catalog.v_tour ORDER BY slug")
    assert len(live) > 80
    b_slug = next(r["slug"] for r in live if r["tour_id"] == str(b["tour_id"]))
    dead = await su.fetch("SELECT r.source_key, p.aa_name, r.country FROM silver_aa_internal.raw_tours r "
                          "JOIN gold_aa_internal.published_tours p USING (tour_id) "
                          "WHERE r.source_status <> 'active' OR p.master_status <> 'active' LIMIT 5")
    dead_slugs = [cat.slugify(f"{d['aa_name']} {d['country']}")[:80].strip("-") + "-"
                  + d["source_key"].replace("-", "")[:8] for d in dead]
    assert dead_slugs
    checked = found = 0
    for old_sql, new_sql in ((TOUR_BY_SLUG_SQL_S298, cat.TOUR_BY_SLUG_SQL),
                             (TOUR_BY_SLUG_SQL_S298_PRE_359, cat.TOUR_BY_SLUG_SQL_PRE_359)):
        for slug, suffix in _cases(live, b_slug, dead_slugs):
            want = await rd.fetchrow(old_sql, slug, suffix)
            got = await rd.fetchrow(new_sql, slug, suffix)
            if want is not None and slug.startswith("an-old-title-") and want["slug"][-8:] == b_slug[-8:]:
                # Two keys share this suffix and neither slug matches: both statements pick "one of them" (the
                # order among equal sort keys is not defined), so only the suffix is the same.
                assert got is not None and got["slug"][-8:] == want["slug"][-8:]
            else:
                assert (dict(got) if got else None) == (dict(want) if want else None), slug
            checked += 1
            found += want is not None
    assert found > 160 and checked > found
    # The collision case: the exact slug wins in both statements.
    row = await rd.fetchrow(cat.TOUR_BY_SLUG_SQL, b_slug, b_slug[-8:])
    assert row["tour_id"] == str(b["tour_id"])


def _nodes(plan: dict):
    yield plan
    for p in plan.get("Plans", []):
        yield from _nodes(p)


async def test_tour_by_slug_reads_the_full_row_of_one_tour_only(db):
    rd, _ = db
    slug = await rd.fetchval("SELECT slug FROM catalog.v_tour ORDER BY slug OFFSET 7 LIMIT 1")
    args = (slug, cat.source_id_suffix(slug))

    async def plan(sql: str) -> dict:
        return json.loads(await rd.fetchval(f"EXPLAIN (ANALYZE, FORMAT JSON) {sql}", *args))[0]["Plan"]

    new, old = await plan(cat.TOUR_BY_SLUG_SQL), await plan(TOUR_BY_SLUG_SQL_S298)
    live = await rd.fetchval("SELECT count(*) FROM catalog.v_tour")
    # The tour key comes from an InitPlan; the outer read of published_tours uses it as an index condition and
    # returns one row, so content_hash / duration_days / the photo counts are built for that tour only.
    top = [p for p in new.get("Plans", []) if p.get("Parent Relationship") == "InitPlan"]
    assert len(top) == 1
    outer = [n for p in new["Plans"] if p.get("Parent Relationship") != "InitPlan" for n in _nodes(p)]
    keyed = [n for n in outer if n.get("Relation Name") == "published_tours"]
    assert keyed and all("Index" in n["Node Type"] and n["Actual Rows"] <= 1 for n in keyed), keyed
    # The S298 statement builds the row of every live tour before its filter (security_barrier: the slug test is
    # applied above the view).
    full = [n for n in _nodes(old) if n.get("Relation Name") == "published_tours"]
    assert full and max(n["Actual Rows"] * n.get("Actual Loops", 1) for n in full) >= live


# AA-1480: the SQL that read the cover's path before the finished URLs, for the parity check below.
COUNTRIES_PATH_SQL = """
    SELECT t.country, (array_agg(t.cover_photo_path ORDER BY t.photo_count DESC, t.published_at DESC, t.tour_id)
                       FILTER (WHERE t.cover_photo_path IS NOT NULL))[1] AS path
    FROM catalog.v_tour t WHERE t.lifecycle_stage IS DISTINCT FROM 'retired' GROUP BY t.country
"""


async def test_aa1480_the_published_urls_are_the_path_on_the_cis_host_then_the_cdn_file(db):
    rd, su = db
    # one tour with the most photos per country, so the country cover has no tie
    await su.execute("DELETE FROM shared.place_photo p USING silver_aa_internal.raw_tours r WHERE r.tour_id = p.tour_id "
                     "AND p.tour_id <> (SELECT min(q.tour_id::text)::uuid FROM shared.place_photo q "
                     "JOIN silver_aa_internal.raw_tours s ON s.tour_id = q.tour_id WHERE s.country = r.country)")
    paths = {r["tour_id"]: r["cover_photo_path"] for r in await rd.fetch(
        "SELECT tour_id::text AS tour_id, cover_photo_path FROM catalog.v_tour")}
    ids = list(paths)
    assert sum(p is not None for p in paths.values()) >= 4 and None in paths.values()
    for host in ("cis_api", "cdn"):
        await su.execute("UPDATE shared.v_photo_public_host SET public_host = $1", host)

        def check(url, path, size, host=host):
            if path is None:
                assert url is None
            elif host == "cis_api":
                assert url == f"https://api-cis.lumiguides.it.com{path}?size={size}"
            else:   # the cover (f1) has no medium file: the large one stands in (CIS 566)
                width = {"large": 1600, "medium": 1600, "small": 600}[size]
                assert url.startswith(f"https://img.lumiguides.it.com/arcadia/f1-{width}.webp?v=")

        cards = await rd.fetch(cat.TOUR_CARDS_SQL, None, None, None)
        assert cards
        for r in cards:
            for size in ("large", "medium", "small"):
                check(r[f"cover_url_{size}"], paths[r["tour_id"]], size)
        covers = {r["tour_id"]: r for r in await rd.fetch(tenant_tours.COVERS_SQL, ids)}
        assert set(covers) == {t for t, p in paths.items() if p}
        for t, r in covers.items():
            check(r["url_large"], paths[t], "large")
            check(r["url_small"], paths[t], "small")
        want = {r["country"]: r["path"] for r in await rd.fetch(COUNTRIES_PATH_SQL)}
        got = {r["country"]: json.loads(r["cover_urls"] or "{}") for r in await rd.fetch(cat.COUNTRIES_SQL)}
        assert set(got) == set(want) and any(want.values())
        for country, cover in got.items():
            check(cover.get("large"), want[country], "large")
            check(cover.get("small"), want[country], "small")
        for r in await rd.fetch(cat.TOUR_PHOTOS_SQL, next(t for t, p in paths.items() if p)):
            assert r["path"].startswith("/content/photos/") and r["url_large"] and r["url_medium"] and r["url_small"]
