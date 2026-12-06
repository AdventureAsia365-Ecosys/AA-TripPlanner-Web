// AA-812 (S237): a fallback cover is a destination photo and must never carry the tour's title.
// Run: npm test (node --test with type stripping; no extra dependencies).
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  coverAlt, coverCaption, coverPlaceLabel, daysText, formatDayRange, formatDays, listHeading, listItems, MONTH_NAMES,
  splitLines,
} from "./text.ts";

test("own cover keeps the tour title as alt text", () => {
  assert.equal(coverAlt({ title: "Hanoi and Ha Long Bay", cover_source: "tour", cover_place: null }), "Hanoi and Ha Long Bay");
});

test("destination and country fallbacks are named as a destination photo", () => {
  for (const cover_source of ["destination", "country"] as const) {
    assert.equal(
      coverAlt({ title: "Mekong Delta by Boat", cover_source, cover_place: "Ha Long Bay" }),
      "Ha Long Bay — destination photo",
    );
  }
});

test("no photo, or a fallback without a place name, falls back to the title", () => {
  assert.equal(coverAlt({ title: "Tour", cover_source: null, cover_place: null }), "Tour");
  assert.equal(coverAlt({ title: "Tour", cover_source: "country", cover_place: null }), "Tour");
});

test("month names map 1-12 to the browse API's month values", () => {
  assert.equal(MONTH_NAMES.length, 12);
  assert.equal(MONTH_NAMES[0], "January");
  assert.equal(MONTH_NAMES[11], "December");
});

// AA-837 (D12): "1 DAYS" on one-day tours in the List of tours.
test("formatDays is singular for one day and plural otherwise", () => {
  assert.equal(formatDays(1), "1 day");
  assert.equal(formatDays(2), "2 days");
  assert.equal(formatDays(0), "0 days");
  assert.equal(formatDays(14), "14 days");
});

test("formatDayRange collapses an equal range to one length", () => {
  assert.equal(formatDayRange(1, 1), "1 day");
  assert.equal(formatDayRange(5, 5), "5 days");
  assert.equal(formatDayRange(3, 8), "3 to 8 days");
  assert.equal(formatDayRange(1, 3, "–"), "1–3 days");
});

test("daysText uses formatDays and falls back to the raw text", () => {
  assert.equal(daysText(1), "1 day");
  assert.equal(daysText(7, "7D6N"), "7 days");
  assert.equal(daysText(null, "Half day"), "Half day");
  assert.equal(daysText(0, ""), null);
});

// AA-1345 (S300 UI audit T3 / L-2): the source's own heading lines are not items, and a middle-dot bullet is stripped.
// Invented text only.
test("the Included list drops the source's heading line and its middle-dot bullets", () => {
  const text = "Included:\n· 4 nights in a lakeside lodge\n· 3 breakfasts\n· Ferry to Quillon Island";
  assert.deepEqual(listItems(text, "included"), ["4 nights in a lakeside lodge", "3 breakfasts", "Ferry to Quillon Island"]);
});

test("the Not included list drops 'Excluded:' and similar headings", () => {
  for (const heading of ["Excluded:", "EXCLUSIONS", "Not included:", "What's not included:", "Price excludes", "Exclusions -"]) {
    assert.deepEqual(listItems(`${heading}\n- Tips\n- Personal shopping`, "excluded"), ["Tips", "Personal shopping"], heading);
  }
});

test("heading variants are recognised with their kind", () => {
  assert.equal(listHeading("Included"), "included");
  assert.equal(listHeading("What’s included:"), "included");
  assert.equal(listHeading("Tour price includes:"), "included");
  assert.equal(listHeading("Included in the price:"), "included");
  assert.equal(listHeading("Inclusions"), "included");
  assert.equal(listHeading("Not included"), "excluded");
  assert.equal(listHeading("Excludes:"), "excluded");
  // ordinary items are not headings
  assert.equal(listHeading("Included lunch at the Amber Lake inn"), null);
  assert.equal(listHeading("Entrance fees not included in the guide fee"), null);
  assert.equal(listHeading("Breakfast"), null);
});

test("an inclusions text that goes on with an Excluded section keeps only the included items", () => {
  const text = "Included:\n• Guide\n• Boat to Mirelle Falls\nExcluded:\n• Flights\n• Visa";
  assert.deepEqual(listItems(text, "included"), ["Guide", "Boat to Mirelle Falls"]);
  assert.deepEqual(listItems(text, "excluded"), ["Flights", "Visa"]);
});

test("a heading prefix on an item line is dropped from the item", () => {
  assert.deepEqual(listItems("Included: airport transfers; Breakfast", "included"), ["airport transfers", "Breakfast"]);
  assert.deepEqual(listItems("Excluded: drinks", "included"), []);
});

test("a list without headings is unchanged", () => {
  assert.deepEqual(listItems("Private guide\n- Transfers; Breakfast", "included"), ["Private guide", "Transfers", "Breakfast"]);
  assert.deepEqual(listItems(null, "included"), []);
  assert.deepEqual(listItems("", "excluded"), []);
});

test("splitLines strips square, round and middle-dot bullets but keeps a middle dot inside a line", () => {
  assert.deepEqual(splitLines("▪ Kayak\n◦ Tea tasting\n· Ostral · Pennick walk"), ["Kayak", "Tea tasting", "Ostral · Pennick walk"]);
});

// AA-1345: a fallback cover's place keeps its own country; a place across the border is never captioned with the
// tour's country (cross-border stops are valid, the label must say where the place is).
test("a fallback cover of a place across the border names the place's own country", () => {
  const t = { title: "Sunward Ridge Trek", country: "Arcadia", cover_source: "destination", cover_place: "Lumen Peak",
    cover_country: "Borealia" };
  assert.equal(coverPlaceLabel(t), "Lumen Peak, Borealia");
  assert.equal(coverAlt(t), "Lumen Peak, Borealia — destination photo");
  assert.equal(coverCaption(t), "Lumen Peak · Borealia");
});

test("a fallback cover of a place in the tour's country carries no extra country in its label", () => {
  const t = { title: "Moss Lake Loop", country: "Arcadia", cover_source: "country", cover_place: "Moss Lake",
    cover_country: "arcadia" };
  assert.equal(coverPlaceLabel(t), "Moss Lake");
  assert.equal(coverCaption({ ...t, cover_country: null }), "Moss Lake · Arcadia");
  assert.equal(coverPlaceLabel({ ...t, cover_source: "tour" }), null);
  assert.equal(coverCaption({ ...t, cover_source: "tour" }), null);
});
