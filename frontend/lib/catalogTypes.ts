// AA-812 — shapes of the browse Lambda's /browse/catalog/* answers (backend/browse/catalog.py).
// The tour detail is the CIS contract catalog.tour v1 plus display helpers (country_slug, cover_url,
// photo url / url_small).

import type { FromPrice } from "./fromPrice";
import type { RouteProposal } from "./types";

// Where a tour's cover comes from (AA-812 D4/D5): its own photo, or — when it has none — a photo
// of its main destination / of a destination in its country, named by cover_place. A fallback is
// a destination photo and must be labelled so; it never shows the tour itself.
export type CoverSource = "tour" | "destination" | "country" | null;

// AA-1040 (EU AI Act Art. 50(2)): the machine-readable mark of the AI-written CIS Master text, added by the browse
// Lambda (backend/browse/catalog.py catalog_ai_mark) to every card and tour detail; the same object as the CIS tour
// reads. Optional: an older Lambda answer has none (the page then marks from updated_at / published_at).
export interface CatalogAiMark {
  ai_generated: boolean;
  generator: string;
  model: string | null;
  generated_at: string | null;
  human_edited: boolean | null;
}

export interface TourCard {
  source_id: string;
  tour_id: string;
  slug: string;
  title: string;
  subtitle: string | null;
  summary: string | null;
  country: string | null;
  country_slug: string;
  duration_days: number | null;
  duration_raw: string | null;
  best_time_to_go: string | null;
  highlights: string[];
  cover_url: string | null;
  cover_url_small: string | null;
  cover_url_medium?: string | null;
  cover_source: CoverSource;
  cover_place: string | null;
  // AA-1345: the fallback cover place's own country (absent from an older API; null for the tour's own cover).
  cover_country?: string | null;
  photo_count: number;
  lifecycle_stage: string | null;
  published_at: string | null;
  updated_at: string | null;
  ai?: CatalogAiMark;
}

export type TourSort = "featured" | "duration_asc" | "duration_desc" | "recent" | "title";

export interface TourList {
  total: number;
  limit: number;
  offset: number;
  tours: TourCard[];
  // AA-1094: a tenant's list (/browse/tenant/{slug}/tours) says whose tours these are: "tenant" = the agency's own
  // (catalog.v_tenant_tour_v1, its tour pages are /{slug}/tours/{tour}), "aa" = the AA catalogue (the demo tenant).
  // Absent on the AA catalogue list.
  source?: "aa" | "tenant";
  // AA-1343: a tenant's list also names the countries of all its listed tours (absent on an older browse answer).
  countries?: string[];
}

// AA-1094 (catalog.tenant_tour v1, backend/browse/tenant_tours.py tour_detail): one tour of an agency tenant with the
// tenant's own text and the AA facts of the live tour. No price (the agency is the merchant of record).
export interface TenantTourDetail {
  contract: "catalog.tenant_tour";
  version: number;
  tenant: { slug: string; name: string };
  source_system: string;
  source_id: string;
  tour_id: string;
  slug: string;
  title: string;
  subtitle: string | null;
  summary: string | null;
  highlights: string[];
  itinerary_text: string | null;
  seo_title: string | null;
  seo_meta: string | null;
  country: string | null;
  country_slug: string;
  duration_raw: string | null;
  duration_days: number | null;
  best_time_to_go: string | null;
  cover_url: string | null;
  // AA-1480: the other sizes of the same photo (absent from an answer cached before).
  cover_url_medium?: string | null;
  cover_url_small?: string | null;
  cover_source: CoverSource;
  cover_place: string | null;
  // AA-1345: the fallback cover place's own country (absent from an older API; null for the tour's own cover).
  cover_country?: string | null;
  photo_count: number;
  content_hash: string;
  ai?: CatalogAiMark;
  photos: Omit<CatalogPhoto, "destination_id">[];
}

export interface TourDay {
  day_number: number;
  title: string;
  body: string;
  places: string[];
}

export interface TourPlace {
  day_number: number | null;
  position: number;
  place_name: string;
  place_display_name: string | null;
  destination_id: string | null;
  destination_name: string | null;
  lat: number | null;
  lng: number | null;
  activity_types: string[];
  // catalog.tour v1.1 (CIS 228, AA-847): how the point was located; "area" is drawn as an area
  located_by?: "geoapify" | "mapbox" | "llm" | "manual" | null;
  // v1.2 (CIS 256): "line" = a river, road or trail, drawn from segment / shape_lo, never a pin
  precision?: "point" | "area" | "line" | null;
  segment?: { type: string; coordinates: unknown } | null;
  segment_basis?: "day_anchors" | "anchor_window" | "feature" | null;
  segment_from_destination_id?: string | null;
  segment_to_destination_id?: string | null;
  segment_km?: number | null;
  shape_lo?: { type: string; coordinates: unknown } | null;
}

export interface CatalogPhoto {
  photo_id: string;
  place_label: string | null;
  width: number | null;
  height: number | null;
  url: string | null;
  url_medium?: string | null; // AA-1480 (absent from an older answer)
  url_small: string | null;
}

export interface TourDetail {
  source_id: string;
  tour_id: string;
  slug: string;
  title: string;
  subtitle: string | null;
  summary: string | null;
  description: string | null;
  highlights: string[];
  country: string | null;
  country_slug: string;
  duration_raw: string | null;
  duration_days: number | null;
  activities: string[];
  inclusions: string | null;
  exclusions: string | null;
  best_time_to_go: string | null;
  group_size: string | null;
  lifecycle_stage: string | null;
  // Whole itinerary text; the page shows it when `days` is empty (legacy, non-canonical text).
  itinerary_text: string | null;
  cover_url: string | null;
  // AA-1480: the other sizes of the same photo (absent from an answer cached before).
  cover_url_medium?: string | null;
  cover_url_small?: string | null;
  cover_source: CoverSource;
  cover_place: string | null;
  // AA-1345: the fallback cover place's own country (absent from an older API; null for the tour's own cover).
  cover_country?: string | null;
  photo_count: number;
  published_at: string | null;
  updated_at: string | null;
  ai?: CatalogAiMark;
  /** AA-1029: the suggested retail price per person for 2 from AA-Booking (price.from.v1); null = no price shown. */
  from_price?: FromPrice | null;
  days: TourDay[];
  places: TourPlace[];
  photos: (CatalogPhoto & { position: number })[];
}

export interface CountrySummary {
  country: string;
  slug: string;
  tour_count: number;
  min_days: number | null;
  max_days: number | null;
  cover_url: string | null;
  cover_url_small: string | null;
  updated_at: string | null;
}

export interface CountryPlace {
  destination_id: string;
  name: string | null;
  lat: number;
  lng: number;
  tour_count: number;
  activity_types: string[];
  cover_url: string | null;
  located_by?: "geoapify" | "mapbox" | "llm" | "manual" | null;
  precision?: "point" | "area" | "line" | null;
  // AA-847 slice 6d: a line place's geometry (≤ 60 vertices) for the static map
  shape_lo?: { type: string; coordinates: unknown } | null;
}

// AA-1342: a tour of a country page's full list, with its filter facts (backend/browse/catalog.py tour_facets).
export interface CountryTourEntry extends TourCard {
  /** Place activity types of its days, most frequent first. */
  activity_types: string[];
  /** Travel months (1-12) its best time names; null = names no month (kept under every month). */
  months: number[] | null;
}

export interface DestinationPage {
  country: string;
  slug: string;
  tour_count: number;
  min_days: number | null;
  max_days: number | null;
  top_activities: string[];
  cover_url: string | null;
  // AA-1480: the other sizes of the same photo (absent from an answer cached before).
  cover_url_medium?: string | null;
  cover_url_small?: string | null;
  // The featured first page (12); `tour_list` is every tour of the country (AA-1342; absent from an older Lambda).
  tours: TourCard[];
  tour_list?: CountryTourEntry[];
  places: CountryPlace[];
  photos: (CatalogPhoto & { destination_id: string })[];
}

export interface SitemapData {
  tours: { slug: string; updated_at: string | null }[];
  countries: { slug: string; country: string; updated_at: string | null }[];
}

export interface TourRoute {
  tour_id: string;
  proposal: RouteProposal;
}
