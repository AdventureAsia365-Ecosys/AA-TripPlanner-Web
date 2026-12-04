// AA-987: a tour CIS retires, pauses or restores leaves (or comes back to) the public site within a minute, not
// after the 30-min catalog TTL.
//
// CIS sends one signed notice per tour lifecycle event (CIS job `tripplanner_purge`, an outbox row of
// gold_aa_internal.tour_lifecycle_event = catalog.v_tour_lifecycle_outbox) to POST /api/revalidate/catalog. This
// module is the whole decision of that route, pure so `npm test` runs it (the route passes the Next.js calls in):
//
//   1. verify the HMAC-SHA256 signature `X-AA-Signature: t=<unix s>,v1=<hex>` over `${t}.${raw body}` with
//      CATALOG_REVALIDATE_SECRET (constant-time compare; a timestamp more than SIGNATURE_TOLERANCE_S away is refused,
//      so a captured notice cannot be replayed later);
//   2. check the body (contract catalog.tour.lifecycle.v1: `events[]` with event_id, source_id, event);
//   3. purge: the Next data cache + ISR pages that read the catalog (`revalidateTag(CATALOG_CACHE_TAG, { expire: 0 })`
//      plus revalidatePath of the home, tour and destination routes, for a cached 404 that made no tagged fetch).
//      No CDN step: CloudFront in front of the ECS task caches no page and no /api/* answer (AA-CIS-Infra
//      tripplanner_web_edge.tf: CachingDisabled except the immutable chunks and the versioned photos). The Vercel
//      CDN tag purge left with the Vercel project (AA-1038).
//
// AA-1372 (contract minor 1.1): a notice may instead (or also) carry `tenant_text[]`, one entry per agency whose served
// tour text changed without a lifecycle event: the agency approved, rejected or edited a version in the Content studio,
// or an administrator changed `cis.content.t2_requires_agency_approval` for it (`tenant_id` null = the platform value,
// every agency). Each agency's tour reads carry the tag `tp-tenant:<tenant id>` (lib/catalog.ts getTenantTour), so the
// purge drops exactly that agency's cached tour text; a null tenant drops the whole catalog tag.
//
// Idempotent: every step drops a cache, so a replay or a CIS retry gives the same state; nothing is recorded here.
// A purge that fails answers 502 and CIS retries; if every retry fails, the time-based TTLs still bound the lag
// (30 min) as before AA-987. The tour page's 410 comes from proxy.ts (lib/goneTours.ts), whose per-instance list is
// at most GONE_MAX_STALE_MS old; this route cannot reach other instances' memory.
//
// No next/* import here.

import { createHmac, timingSafeEqual } from "node:crypto";

export const CATALOG_CACHE_TAG = "tp-catalog";
export const SIGNATURE_HEADER = "x-aa-signature";
export const SIGNATURE_TOLERANCE_S = 300;
export const MAX_BODY_BYTES = 64 * 1024;
export const MAX_EVENTS = 100;
export const CONTRACT = "catalog.tour.lifecycle.v1";
export const LIFECYCLE_EVENTS = new Set(["retired", "paused", "restored", "superseded"]);
// AA-1372: why an agency's served tour text changed (CIS tripplanner_purge_job TENANT_TEXT_REASONS).
export const TENANT_TEXT_REASONS = new Set(["version_approved", "version_rejected", "version_edited", "approval_setting"]);
const TENANT_ID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** AA-1372: the cache tag of one agency's tour text reads (lib/catalog.ts getTenantTour). */
export function tenantCacheTag(tenantId: string): string {
  return `tp-tenant:${tenantId}`;
}

// Route patterns (revalidatePath with type "page" revalidates every page of the dynamic route).
export const PURGE_PATHS: ReadonlyArray<readonly [string, "page" | "layout" | undefined]> = [
  ["/", undefined],
  ["/destinations", undefined], // AA-995: the destinations index (tour counts per country)
  ["/tours/[slug]", "page"],
  ["/destinations/[country]", "page"],
];
// AA-1372: the agency tour page, for a tenant_text notice (rendered per request today, so the tag does the work; the
// path drop also covers a page Next would ever keep).
export const TENANT_PURGE_PATHS: ReadonlyArray<readonly [string, "page" | "layout" | undefined]> = [
  ["/[tenant]/tours/[tour]", "page"],
];

export type SignatureCheck = { ok: true } | { ok: false; reason: "missing" | "malformed" | "stale" | "mismatch" };

/** Verifies `t=<unix seconds>,v1=<hex>` against `${t}.${body}` (the CIS side: tripplanner_purge_job.sign). */
export function verifySignature(
  secret: string,
  header: string | null | undefined,
  body: string,
  nowS: number,
  toleranceS: number = SIGNATURE_TOLERANCE_S,
): SignatureCheck {
  if (!header) return { ok: false, reason: "missing" };
  let t: string | null = null;
  let v1: string | null = null;
  for (const part of header.split(",")) {
    const i = part.indexOf("=");
    if (i <= 0) continue;
    const k = part.slice(0, i).trim();
    const v = part.slice(i + 1).trim();
    if (k === "t") t = v;
    else if (k === "v1") v1 = v;
  }
  if (!t || !/^\d{1,12}$/.test(t) || !v1 || !/^[0-9a-f]{64}$/.test(v1)) return { ok: false, reason: "malformed" };
  if (Math.abs(nowS - Number(t)) > toleranceS) return { ok: false, reason: "stale" };
  const expected = createHmac("sha256", secret).update(`${t}.`).update(body).digest();
  const given = Buffer.from(v1, "hex");
  if (given.length !== expected.length || !timingSafeEqual(given, expected)) return { ok: false, reason: "mismatch" };
  return { ok: true };
}

export interface LifecycleEvent {
  event_id: number;
  source_id: string;
  event: string;
}

export interface TenantTextChange {
  /** null = the platform value changed: every agency. */
  tenant_id: string | null;
  reason: string;
}

export type ParsedNotice =
  | { ok: true; events: LifecycleEvent[]; tenants: TenantTextChange[] }
  | { ok: false; error: string };

type Parsed<T> = { ok: true; value: T } | { ok: false; error: string };

/** A non-empty list of at most MAX_EVENTS items, each parsed by `item` (the first refusal wins). */
function parseList<T>(raw: unknown, listError: string, item: (x: Record<string, unknown>) => Parsed<T>): Parsed<T[]> {
  if (!Array.isArray(raw) || raw.length === 0 || raw.length > MAX_EVENTS) return { ok: false, error: listError };
  const out: T[] = [];
  for (const x of raw) {
    if (!x || typeof x !== "object") return { ok: false, error: listError };
    const one = item(x as Record<string, unknown>);
    if (!one.ok) return one;
    out.push(one.value);
  }
  return { ok: true, value: out };
}

function parseEvent({ event_id, source_id, event }: Record<string, unknown>): Parsed<LifecycleEvent> {
  if (!Number.isSafeInteger(event_id) || (event_id as number) <= 0) return { ok: false, error: "invalid_event_id" };
  if (typeof source_id !== "string" || source_id.length === 0 || source_id.length > 64) {
    return { ok: false, error: "invalid_source_id" };
  }
  if (typeof event !== "string" || !LIFECYCLE_EVENTS.has(event)) return { ok: false, error: "invalid_event" };
  return { ok: true, value: { event_id: event_id as number, source_id, event } };
}

function parseTenantChange({ tenant_id, reason }: Record<string, unknown>): Parsed<TenantTextChange> {
  if (tenant_id !== null && (typeof tenant_id !== "string" || !TENANT_ID_RE.test(tenant_id))) {
    return { ok: false, error: "invalid_tenant_id" };
  }
  if (typeof reason !== "string" || !TENANT_TEXT_REASONS.has(reason)) return { ok: false, error: "invalid_reason" };
  return { ok: true, value: { tenant_id, reason } };
}

/** The fields this route needs from the notice; anything else in the body is ignored (additive contract). A notice
 * carries `events[]` (lifecycle), `tenant_text[]` (AA-1372, minor 1.1) or both; at least one of them. */
export function parseNotice(body: string): ParsedNotice {
  let data: unknown;
  try {
    data = JSON.parse(body);
  } catch {
    return { ok: false, error: "invalid_json" };
  }
  if (!data || typeof data !== "object") return { ok: false, error: "invalid_body" };
  const { contract, events, tenant_text } = data as { contract?: unknown; events?: unknown; tenant_text?: unknown };
  if (contract !== CONTRACT) return { ok: false, error: "unknown_contract" };
  const tenants: Parsed<TenantTextChange[]> =
    tenant_text === undefined ? { ok: true, value: [] } : parseList(tenant_text, "invalid_tenant_text", parseTenantChange);
  if (!tenants.ok) return tenants;
  // A tenant_text-only notice has no events; otherwise events[] is checked as in 1.0 (also when both are absent).
  const lifecycle: Parsed<LifecycleEvent[]> =
    events === undefined && tenants.value.length > 0 ? { ok: true, value: [] } : parseList(events, "invalid_events", parseEvent);
  if (!lifecycle.ok) return lifecycle;
  return { ok: true, events: lifecycle.value, tenants: tenants.value };
}

export interface PurgeDeps {
  secret: string;
  nowS: number;
  revalidateTag: (tag: string) => void;
  revalidatePath: (path: string, type?: "page" | "layout") => void;
  log: (line: string) => void;
}

export interface PurgeAnswer {
  status: number;
  body: Record<string, unknown>;
}

/** One notice → the HTTP answer. Never throws. */
export async function handlePurge(
  signature: string | null,
  body: string,
  deps: PurgeDeps,
): Promise<PurgeAnswer> {
  const started = Date.now();
  const log = (fields: Record<string, unknown>) => deps.log(JSON.stringify({ evt: "catalog_purge", ...fields }));
  // Trimmed like the CIS side (parse_secret): a value set by piping (`echo ... | <cli> put`) carries a trailing
  // newline, and an untrimmed key would refuse every notice with 401 (NonRetryable on CIS = the purge never runs).
  const secret = deps.secret.trim();
  if (!secret) {
    log({ result: "not_configured" });
    return { status: 503, body: { error: "not_configured" } };
  }
  if (Buffer.byteLength(body, "utf8") > MAX_BODY_BYTES) {
    log({ result: "too_large" });
    return { status: 413, body: { error: "too_large" } };
  }
  const sig = verifySignature(secret, signature, body, deps.nowS);
  if (!sig.ok) {
    log({ result: "unauthorized", reason: sig.reason });
    return { status: 401, body: { error: "unauthorized" } };
  }
  const notice = parseNotice(body);
  if (!notice.ok) {
    log({ result: "invalid", error: notice.error });
    return { status: 400, body: { error: notice.error } };
  }
  const { events, tenants } = notice;
  const summary = {
    events: events.length,
    event_ids: events.map((e) => e.event_id),
    kinds: [...new Set(events.map((e) => e.event))],
    // AA-1372: counts and reasons only (no tenant id in the log, as no source id).
    ...(tenants.length ? { tenants: tenants.length, reasons: [...new Set(tenants.map((t) => t.reason))] } : {}),
  };
  const { tags, paths } = purgePlan(events.length > 0, tenants);
  try {
    for (const tag of tags) deps.revalidateTag(tag);
    for (const [path, type] of paths) deps.revalidatePath(path, type);
  } catch (e) {
    log({ result: "error", step: "next", error: errName(e), ...summary, ms: Date.now() - started });
    return { status: 502, body: { error: "purge_failed", step: "next" } };
  }
  const purged = { tags, paths: paths.map(([p]) => p) };
  log({ result: "ok", ...summary, ms: Date.now() - started });
  return { status: 200, body: { ok: true, ...summary, purged } };
}

/** What one notice drops: a lifecycle event drops the catalog tag and the AA page routes (AA-987); an agency's text
 * change drops that agency's tag (a platform change, tenant_id null: the catalog tag, which every agency read carries)
 * and the agency tour route (AA-1372). Each tag and path once. */
export function purgePlan(
  lifecycle: boolean,
  tenants: ReadonlyArray<TenantTextChange>,
): { tags: string[]; paths: (readonly [string, "page" | "layout" | undefined])[] } {
  const tags: string[] = [];
  const paths: (readonly [string, "page" | "layout" | undefined])[] = [];
  const add = (tag: string) => {
    if (!tags.includes(tag)) tags.push(tag);
  };
  if (lifecycle) {
    add(CATALOG_CACHE_TAG);
    paths.push(...PURGE_PATHS);
  }
  if (tenants.length) {
    for (const t of tenants) add(t.tenant_id === null ? CATALOG_CACHE_TAG : tenantCacheTag(t.tenant_id));
    paths.push(...TENANT_PURGE_PATHS);
  }
  return { tags, paths };
}

function errName(e: unknown): string {
  return e instanceof Error ? e.name : "unknown";
}

// ── browse BFF cache headers ─────────────────────────────────────────────────────────────────────────────────────

// The browser keeps a catalog answer at most this long (a purge cannot reach a browser cache). No shared cache keeps
// it: CloudFront does not cache /api/* (CachingDisabled), so a purge never has a CDN entry to drop.
export const BROWSER_MAX_AGE_S = 60;

/**
 * The cache headers of a /api/browse answer, from the Lambda's cache-control. A public answer with a max-age gets
 * `cache-control` capped at BROWSER_MAX_AGE_S. Anything else (no-store, private, none) passes through unchanged.
 * (The Vercel-only CDN cache-control and cache-tag headers left with the Vercel project, AA-1038.)
 */
export function browseCacheHeaders(upstream: string | null | undefined): Record<string, string> {
  const passthrough = { "cache-control": upstream || "no-store" };
  const cc = (upstream ?? "").toLowerCase();
  const m = /(?:^|[,\s])max-age=(\d+)/.exec(cc);
  if (!m || !/(?:^|[,\s])public(?:$|[,\s])/.test(cc) || /no-store|private|no-cache/.test(cc)) return passthrough;
  const ttl = Number(m[1]);
  if (ttl <= 0) return passthrough;
  return { "cache-control": `public, max-age=${Math.min(ttl, BROWSER_MAX_AGE_S)}` };
}
