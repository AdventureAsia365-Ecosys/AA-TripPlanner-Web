// AA-1038 R5 slice 3 (root ADR 0019 d11) — "Send to advisor" on an agency tenant's planner (/{slug}/plan): the
// traveller's answers become the `lead` of POST /trip/{id}/send-to-advisor, which the assembly Lambda turns into one
// lead.submitted.v1 for that agency (backend/assembly/leads.py; contract docs/contracts/lead.submitted.v1.openapi.yaml
// of the root repo). Pure, so `npm test` runs it.
//
// The traveller is a guest: only a name, an e-mail, an optional phone, the party, an optional start date, budget band
// and message, and the contact consent (required). The bare /plan and the AA demo tenant keep the demo notice
// (lib/advisorDemo.ts): Adventure Asia keeps no traveller record of its own.

import { LEAD, translator, type Lang } from "./planner.messages.ts";

export const DEMO_TENANT_SLUG = "aa-tripplanner";

export const BUDGET_BANDS = [
  { value: "under_1000", label: "Under 1,000 USD" },
  { value: "1000_2000", label: "1,000 to 2,000 USD" },
  { value: "2000_3500", label: "2,000 to 3,500 USD" },
  { value: "3500_5000", label: "3,500 to 5,000 USD" },
  { value: "over_5000", label: "Over 5,000 USD" },
  { value: "not_sure", label: "Not sure yet" },
] as const;

export interface LeadForm {
  name: string;
  email: string;
  phone: string;
  adults: number;
  children: string; // ages, comma separated ("4, 9")
  startDate: string; // yyyy-mm-dd or ""
  budget: string; // one of BUDGET_BANDS or ""
  message: string;
  consent: boolean;
  marketing: boolean;
}

export interface LeadBody {
  traveller: { name: string; email: string; phone: string | null; locale: "en" | "vi" };
  party: { adults: number; child_ages: number[] };
  trip: { start_date: string | null; budget_band: string | null; message: string | null };
  consent: { contact: boolean; marketing: boolean };
}

export const EMPTY_LEAD: LeadForm = {
  name: "", email: "", phone: "", adults: 2, children: "", startDate: "", budget: "", message: "", consent: false,
  marketing: false,
};

// The traveller typed or picked something: a page reload would lose it (the form keeps no copy outside React state).
export function leadFormDirty(form: LeadForm): boolean {
  return (Object.keys(EMPTY_LEAD) as (keyof LeadForm)[]).some((k) => form[k] !== EMPTY_LEAD[k]);
}

// The contract's Traveller rule (lead.submitted.v1), the SAME rule as backend/assembly/leads.py validate() and the
// CRM's traveller_errors (AA-Partner): control characters removed, Unicode NFC, trimmed (the e-mail then lower-cased),
// then the length in code points (not UTF-16 units) and the pattern. Shared test vectors: backend/tests/contracts/
// lead.submitted.v1.traveller-rules.json (a byte copy of the root docs/contracts/rules/ file), run by leadForm.test.ts.
export const EMAIL_RE = /^[^@\s]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,63}$/;
export const CONTROL_RE = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g;
export const TRAVELLER_MAX = { name: 120, email: 254, phone: 40 } as const;
export type TravellerField = keyof typeof TRAVELLER_MAX;
// The contract's Traveller.phone: E.164 with its country code ("+" first), as backend/assembly/leads.py checks it. The
// agency's CRM cannot place a local number ("090 ...") without knowing the country.
export const PHONE_RE = /^\+[1-9][0-9 ()-]{5,39}$/;
export const PHONE_HINT = "Phone with country code, optional (e.g. +44 20 7946 0000)";
// The contract's name token rule: after NFKD, at least one letter or digit (Unicode category L or N). The agency's CRM
// files the traveller by the name's tokens, so a name of punctuation, symbols or emoji only ("-", "...", an em dash)
// is refused here and by backend/assembly/leads.py (422 invalid_lead, fields [name]) before anything is stored.
export const NAME_TOKEN_RE = /[\p{L}\p{N}]/u;
export const NAME_TOKEN_NORMALISATION = "NFKD";

/** True when the cleaned name holds a letter or digit after NFKD (what the CRM can file the traveller by). */
export function hasNameToken(text: string): boolean {
  return NAME_TOKEN_RE.test(text.normalize(NAME_TOKEN_NORMALISATION));
}

/** The rule's cleaning: control characters out, NFC, trimmed (what the length and the pattern are checked on). */
export function cleanTravellerText(value: string): string {
  return value.replace(CONTROL_RE, "").normalize("NFC").trim();
}

/** True when `value` passes the Traveller rule for `field` (name and e-mail required, phone optional). */
export function travellerFieldOk(field: TravellerField, value: unknown): boolean {
  if (value === null || value === undefined) return field === "phone";
  if (typeof value !== "string") return false;
  // The e-mail is lower-cased FIRST and checked as sent: toLowerCase() turns U+0130 (capital I with dot above) into
  // two code points, so a check before lower-casing passed an address the CRM rejects (vectors dotted_capital_i_*).
  const cleaned = cleanTravellerText(value);
  const text = field === "email" ? cleaned.toLowerCase() : cleaned;
  if ([...text].length > TRAVELLER_MAX[field]) return false;
  if (field === "name") return text !== "" && hasNameToken(text);
  if (field === "email") return EMAIL_RE.test(text);
  return text === "" || PHONE_RE.test(text);
}

/** True on an agency tenant's planner: a lead goes to that agency. False on the bare path and the AA demo tenant. */
export function isAgencyPlanner(slug: string | null | undefined): boolean {
  return typeof slug === "string" && slug !== "" && slug !== DEMO_TENANT_SLUG;
}

export function childAges(raw: string): number[] | null {
  const parts = raw.split(",").map((p) => p.trim()).filter(Boolean);
  if (parts.length > 20) return null;
  const ages = parts.map((p) => (/^\d{1,2}$/.test(p) ? Number(p) : NaN));
  return ages.every((a) => Number.isInteger(a) && a >= 0 && a <= 17) ? ages : null;
}

/** Field names the form must fix before it can be sent (empty = ready). Consent is checked apart (the button). */
export function leadFormErrors(f: LeadForm): string[] {
  const bad: string[] = [];
  if (!travellerFieldOk("name", f.name)) bad.push("name");
  if (!travellerFieldOk("email", f.email)) bad.push("email");
  if (!travellerFieldOk("phone", f.phone)) bad.push("phone");
  if (!Number.isInteger(f.adults) || f.adults < 1 || f.adults > 50) bad.push("adults");
  if (childAges(f.children) === null) bad.push("child_ages");
  if (f.message.length > 1000) bad.push("message");
  return bad;
}

export function canSendLead(f: LeadForm): boolean {
  return f.consent && leadFormErrors(f).length === 0;
}

export function leadBody(f: LeadForm, locale: "en" | "vi" = "en"): LeadBody {
  return {
    traveller: { name: f.name.trim(), email: f.email.trim(), phone: f.phone.trim() || null, locale },
    party: { adults: f.adults, child_ages: childAges(f.children) ?? [] },
    trip: {
      start_date: f.startDate || null,
      budget_band: f.budget || null,
      message: f.message.trim() || null,
    },
    consent: { contact: f.consent, marketing: f.marketing },
  };
}

/** The calm line the planner shows for the Lambda's answer to a lead. */
export function leadResultMessage(
  status: number, body: { error?: string } | null | undefined, agency: string, lang?: Lang,
): string {
  // AA-1160: in the planner's language (lib/planner.messages.ts LEAD; no language = English, as translator reads it).
  const t = translator(LEAD, lang as Lang);
  if (status === 200) return t("sent", agency);
  switch (body?.error) {
    case "consent_required":
      return t("consentRequired");
    case "invalid_lead":
      return t("invalidLead");
    case "lead_route_missing":
    case "lead_channel_unavailable":
    case "lead_route_unavailable":
      return t("unavailable", agency);
    case "empty_trip":
      return t("emptyTrip");
    // AA-1038 slice 3 (S272 review): the send limits (per session / per IP per hour, per agency per day) and BotID.
    case "rate_limited":
      return t("rateLimited");
    case "lead_cap_reached":
      return t("capReached", agency);
    case "bot_check_failed":
      return t("botCheck");
    default:
      return t("failed");
  }
}

/** A budget band's label in the planner's language (BUDGET_BANDS keeps the English ones). */
export function budgetLabel(value: string, lang: Lang = "en"): string {
  const key = `budget_${value}` as `budget_${(typeof BUDGET_BANDS)[number]["value"]}`;
  return translator(LEAD, lang)(key);
}

// AA-1344 (S300 UI audit C2): every field the form (or the Lambda's 422 `fields`) can flag, in the form's order, with
// the message key of its error text. The form shows that text under the field (aria-describedby), marks the field
// aria-invalid, and on a refused send moves the focus to the first one in this order. `consent` is the form's own.
export const LEAD_FIELDS = [
  ["name", "errName"],
  ["email", "errEmail"],
  ["phone", "errPhone"],
  ["adults", "errAdults"],
  ["child_ages", "errChildAges"],
  ["start_date", "errStartDate"],
  ["budget_band", "errBudget"],
  ["message", "errMessage"],
  ["consent", "errConsent"],
] as const;
export type LeadField = (typeof LEAD_FIELDS)[number][0];
export type LeadErrorKey = (typeof LEAD_FIELDS)[number][1];

/** The fields to flag, in the form's order (unknown names from the Lambda dropped, each once). */
export function orderedLeadErrors(fields: readonly string[]): LeadField[] {
  const set = new Set(fields);
  return LEAD_FIELDS.map(([f]) => f).filter((f) => set.has(f));
}

/** The message key of a field's error text. */
export function leadErrorKey(field: LeadField): LeadErrorKey {
  return (LEAD_FIELDS.find(([f]) => f === field) as (typeof LEAD_FIELDS)[number])[1];
}

/** Every error of the form as typed, consent included (what a send attempt flags). */
export function leadSendErrors(f: LeadForm): LeadField[] {
  return orderedLeadErrors([...leadFormErrors(f), ...(f.consent ? [] : ["consent"])]);
}
