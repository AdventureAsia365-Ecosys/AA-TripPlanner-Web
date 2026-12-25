// AA-995 — photo rules of the customer pages: duplicate covers, grid order, ribbon content and fill.
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  firstUseOfCover,
  photoKey,
  ribbonMode,
  ribbonRepeats,
  ribbonTileAlt,
  RIBBON_FILL_PX,
  RIBBON_STRIDE_PX,
  sortForGrid,
  gridWithPhotos,
  uniqueRibbonItems,
} from "./photos.ts";

const P = "https://api.example/content/photos";

test("photoKey ignores the size query, so small and large of one photo are the same cover", () => {
  assert.equal(photoKey(`${P}/a?size=small`), photoKey(`${P}/a?size=large`));
  assert.equal(photoKey(null), null);
  assert.equal(photoKey(""), null);
});

test("photoKey: the files of one CDN photo are one cover, a hand-made cover is its whole URL (AA-1480)", () => {
  const CDN = "https://img.lumiguides.it.com/arcadia";
  assert.equal(photoKey(`${CDN}/fern-600.webp?v=ab12`), photoKey(`${CDN}/fern-1600.webp?v=ab12`));
  assert.notEqual(photoKey(`${CDN}/fern-600.webp`), photoKey(`${CDN}/moss-600.webp`));
  assert.notEqual(photoKey("https://photos.example/show?id=1"), photoKey("https://photos.example/show?id=2"));
  assert.deepEqual(
    firstUseOfCover([`${CDN}/fern-600.webp`, `${CDN}/moss-600.webp`, `${CDN}/fern-1600.webp`, null], (u) => u),
    [true, true, false, false],
  );
});

test("a repeated cover is shown only the first time; missing covers are never shown", () => {
  const tours = [`${P}/bhutan?size=small`, `${P}/lanka?size=small`, `${P}/bhutan?size=small`, null, `${P}/lanka?size=large`];
  assert.deepEqual(firstUseOfCover(tours, (t) => t), [true, true, false, false, false]);
});

test("destinations grid: photos first, then most tours, then name", () => {
  const rows = [
    { country: "Laos", tour_count: 9, cover: null },
    { country: "Bhutan", tour_count: 5, cover: "b" },
    { country: "China", tour_count: 7, cover: "c" },
    { country: "Cambodia", tour_count: 9, cover: null },
  ];
  assert.deepEqual(sortForGrid(rows, (r) => !!r.cover).map((r) => r.country), ["China", "Bhutan", "Cambodia", "Laos"]);
});

test("destinations grid: a cover reused by a smaller country counts as no photo and goes to the end", () => {
  const rows = [
    { country: "Sri Lanka", tour_count: 4, cover: "x" },
    { country: "Laos", tour_count: 9, cover: null },
    { country: "Bhutan", tour_count: 8, cover: "x" },
    { country: "China", tour_count: 7, cover: "c" },
  ];
  const g = gridWithPhotos(rows, (r) => r.cover);
  assert.deepEqual(g.items.map((r) => r.country), ["Bhutan", "China", "Laos", "Sri Lanka"]);
  assert.deepEqual(g.shown, [true, true, false, false]);
});

test("ribbon items: no null photo, no duplicate photo, order kept", () => {
  const items = [
    { href: "/a", src: `${P}/1?size=small`, alt: "a", caption: "a" },
    { href: "/b", src: null, alt: "b", caption: "b" },
    { href: "/c", src: `${P}/1?size=large`, alt: "c", caption: "c" },
    { href: "/d", src: `${P}/2?size=small`, alt: "d", caption: "d" },
  ];
  assert.deepEqual(uniqueRibbonItems(items).map((i) => i.href), ["/a", "/d"]);
});

test("ribbon mode: >= 8 moves, 4-7 stays still, < 4 is left out", () => {
  assert.equal(ribbonMode(3), "none");
  assert.equal(ribbonMode(4), "static");
  assert.equal(ribbonMode(7), "static");
  assert.equal(ribbonMode(8), "animated");
  assert.equal(ribbonMode(30), "animated");
});

test("fill rule: one copy of the moving track is always >= 2400 px wide", () => {
  for (const n of [8, 9, 10, 12, 20]) {
    const reps = ribbonRepeats(n);
    assert.ok(n * reps * RIBBON_STRIDE_PX >= RIBBON_FILL_PX, `n=${n} reps=${reps}`);
    assert.ok(n * (reps - 1) * RIBBON_STRIDE_PX < RIBBON_FILL_PX, `n=${n} repeats more than needed`);
  }
  assert.equal(ribbonRepeats(0), 0);
});

test("ribbon alt: empty when it only repeats the visible caption, and on duplicate tiles", () => {
  assert.equal(ribbonTileAlt({ alt: "Dambulla", caption: "Dambulla" }, false), "");
  assert.equal(ribbonTileAlt({ alt: " dambulla  cave ", caption: "Dambulla Cave" }, false), "");
  assert.equal(ribbonTileAlt({ alt: "Monks at Punakha Dzong", caption: "Bhutan" }, false), "Monks at Punakha Dzong");
  assert.equal(ribbonTileAlt({ alt: "Monks at Punakha Dzong", caption: "Bhutan" }, true), "");
});
