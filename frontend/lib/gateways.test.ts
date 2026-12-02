// AA-1223 (UI audit B3-2): "Getting there" from the first stop's own country (lib/gateways.ts). Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { countriesVisited, gatewayFor, stopCountry } from "./gateways.ts";
import { COUNTRY_GATEWAY, COUNTRY_ISO } from "./types.ts";

const HUE = { lat: 16.4637, lng: 107.5909 };
const CU_CHI = { lat: 11.0607, lng: 106.4937 };
const LUANG_PRABANG = { lat: 19.8856, lng: 102.1347 };
const SIEM_REAP = { lat: 13.3633, lng: 103.856 };

test("a trip that starts in Hue flies into Vietnam, never Siem Reap", () => {
  const pick = gatewayFor({ ...HUE, country: "Vietnam", country_iso2: "VN" });
  assert.ok(pick);
  assert.equal(pick.country, "Vietnam");
  assert.notEqual(pick.gw.iata, "REP");
  assert.ok(pick.km < 60, `${pick.gw.iata} ${pick.km}`);
});

test("the ISO code wins over the name, and a catalogue name works alone", () => {
  assert.equal(stopCountry({ country: "Viet Nam", country_iso2: "vn" }), "Vietnam");
  assert.equal(gatewayFor({ ...CU_CHI, country: "Vietnam" })?.gw.iata, "SGN");
  assert.equal(gatewayFor({ ...SIEM_REAP, country_iso2: "KH" })?.gw.iata, "REP");
});

test("a country with no gateway in the list shows no Getting there (never one abroad)", () => {
  assert.equal(gatewayFor({ ...HUE, country: "Invented Border Land", country_iso2: "ZZ" }), null);
  assert.equal(gatewayFor({ country: "Vietnam" }), null);            // no point
  assert.equal(gatewayFor(undefined), null);
});

test("a stop from an older Lambda (no country) keeps the nearest-airport guess", () => {
  assert.equal(gatewayFor(LUANG_PRABANG)?.gw.iata, "LPQ");
});

test("countries visited come from each stop's own country", () => {
  const stops = [
    { ...LUANG_PRABANG, country: "Laos", country_iso2: "LA" },
    { ...HUE, country: "Vietnam", country_iso2: "VN" },              // was counted as Cambodia
    { ...CU_CHI, country: "Vietnam", country_iso2: "VN" },
  ];
  assert.deepEqual([...countriesVisited(stops)].sort(), ["Laos", "Vietnam"]);
});

test("every gateway country has an ISO code, so a stop's ISO country finds its gateways", () => {
  for (const name of Object.keys(COUNTRY_GATEWAY)) assert.ok(COUNTRY_ISO[name], name);
});
