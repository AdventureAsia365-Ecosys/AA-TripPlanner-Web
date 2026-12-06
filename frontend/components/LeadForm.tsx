"use client";

// AA-1038 R5 slice 3 (root ADR 0019 d11) — the trip request form of an agency tenant's planner (/{slug}/plan). The
// answers become one lead.submitted.v1 for that agency (lib/leadForm.ts, backend/assembly/leads.py); the traveller
// stays a guest and Adventure Asia keeps no copy once the request is delivered. The bare /plan and the AA demo tenant
// never show this form (TripPanel keeps the demo notice there).

import { useEffect, useId, useState, type ReactNode } from "react";
import { Button } from "@/ui/Button";
import { Icon } from "@/ui/Icon";
import {
  BUDGET_BANDS,
  EMPTY_LEAD,
  budgetLabel,
  canSendLead,
  leadBody,
  leadFormDirty,
  leadErrorKey,
  leadResultMessage,
  leadSendErrors,
  orderedLeadErrors,
  type LeadBody,
  type LeadField,
  type LeadForm as LeadFormState,
} from "@/lib/leadForm";
import { holdWafReload } from "@/lib/wafChallenge";
import { useBrand } from "@/components/BrandContext";
import { usePlannerLang, usePlannerT } from "@/components/PlannerLang";
import { LEAD } from "@/lib/planner.messages";

const INPUT =
  "aa-focus w-full rounded-lg border bg-k-card px-3 py-2 text-sm text-k-ink placeholder:text-k-muted";
const LABEL = "block text-xs font-semibold text-k-ink";

function field(bad: boolean): string {
  return `${INPUT} ${bad ? "border-k-danger" : "border-k-line"}`;
}

// AA-1344 (S300 UI audit C2): one labelled field: a visible <label for>, an optional hint and, when the answer needs a
// look, an error text under it. The control gets the ids through `a` (aria-invalid, aria-describedby -> hint + error),
// so a screen reader reads the label, the hint and the error with the field.
function Field({
  id,
  label,
  hint,
  error,
  children,
}: {
  id: string;
  label: string;
  hint?: string;
  error: string | null;
  children: (a: { id: string; "aria-invalid": boolean; "aria-describedby": string | undefined }) => ReactNode;
}) {
  const describedBy = [hint ? `${id}-hint` : null, error ? `${id}-error` : null].filter(Boolean).join(" ") || undefined;
  return (
    <div>
      <label htmlFor={id} className={LABEL}>
        {label}
      </label>
      <div className="mt-1">{children({ id, "aria-invalid": Boolean(error), "aria-describedby": describedBy })}</div>
      {hint && (
        <p id={`${id}-hint`} className="mt-1 text-xs text-k-muted">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="mt-1 flex items-start gap-1 text-xs font-medium text-k-danger" data-testid={`lead-error-${id.split("-").pop()}`}>
          <Icon name="info" className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          {error}
        </p>
      )}
    </div>
  );
}

export default function LeadForm({
  agency,
  onSend,
  onDone,
}: {
  agency: string;
  onSend: (lead: LeadBody) => Promise<{ status: number; body: { error?: string; fields?: string[] } }>;
  onDone: (message: string) => void;
}) {
  const [form, setForm] = useState<LeadFormState>(EMPTY_LEAD);
  // AA-1344: an answer is checked when the traveller leaves its field (blurred), and every answer on a send attempt.
  const [blurred, setBlurred] = useState<Set<string>>(new Set());
  const [attempted, setAttempted] = useState(false);
  const [serverBad, setServerBad] = useState<string[]>([]);
  const [message, setMessage] = useState<string | null>(null);
  const [summary, setSummary] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // AA-1115: the agency's own legal pages (/{slug}/privacy, /{slug}/terms), next to the form that collects the details.
  const { legal } = useBrand();
  // AA-1160: the form speaks the planner's language (the agency's locale); the lead carries it as traveller.locale.
  const lang = usePlannerLang();
  const t = usePlannerT(LEAD);
  const uid = useId();
  const idOf = (f: LeadField) => `lead${uid.replace(/[^a-zA-Z0-9]/g, "")}-${f}`;
  const typed = leadSendErrors(form);
  const bad = orderedLeadErrors([
    ...typed.filter((f) => attempted || (f !== "consent" && blurred.has(f))),
    ...serverBad,
  ]);
  const errorOf = (f: LeadField) => (bad.includes(f) ? t(leadErrorKey(f)) : null);
  const blur = (f: LeadField) => () => {
    if (!blurred.has(f)) setBlurred(new Set(blurred).add(f));
  };
  // Typed input lives only here: while it does, a challenged search or narration answers with the bot-check notice
  // instead of reloading the planner (lib/wafChallenge.ts, review S272). Released on unmount or when cleared.
  const dirty = leadFormDirty(form);
  useEffect(() => (dirty ? holdWafReload() : undefined), [dirty]);
  const set = (patch: Partial<LeadFormState>) => {
    setForm({ ...form, ...patch });
    setServerBad([]);
    setSummary(null);
  };
  // The first field that needs a look gets the focus (after the error texts render).
  const focusFirst = (fields: readonly LeadField[]) => {
    const first = fields[0];
    if (first) requestAnimationFrame(() => document.getElementById(idOf(first))?.focus());
  };

  const submit = async () => {
    setAttempted(true);
    setMessage(null);
    if (!canSendLead(form)) {
      setSummary(t("errSummary", typed.length));
      focusFirst(typed);
      return;
    }
    setSummary(null);
    setBusy(true);
    const { status, body } = await onSend(leadBody(form, lang));
    setBusy(false);
    const text = leadResultMessage(status, body, agency, lang);
    if (status === 200) {
      onDone(text);
      return;
    }
    const fields = orderedLeadErrors(body?.fields ?? []);
    setServerBad(fields);
    setMessage(text);
    focusFirst(fields);
  };

  return (
    <form
      className="space-y-3"
      data-testid="lead-form"
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <p className="text-xs text-k-muted">
        {t("intro", agency)}
      </p>
      {/* AA-1344: a refused send says how many answers need a look (read at once), then the focus is on the first. */}
      <div role="alert" aria-live="assertive" data-testid="lead-error-summary">
        {summary && (
          <p className="rounded-lg border border-k-danger-border bg-k-danger-soft px-2.5 py-1.5 text-xs font-medium text-k-danger">
            {summary}
          </p>
        )}
      </div>
      <Field id={idOf("name")} label={t("nameLabel")} error={errorOf("name")}>
        {(a) => (
          <input {...a} autoComplete="name" aria-required="true" value={form.name}
            onChange={(e) => set({ name: e.target.value })} onBlur={blur("name")} className={field(Boolean(errorOf("name")))} />
        )}
      </Field>
      <Field id={idOf("email")} label={t("emailLabel")} error={errorOf("email")}>
        {(a) => (
          <input {...a} type="email" autoComplete="email" aria-required="true" value={form.email}
            onChange={(e) => set({ email: e.target.value })} onBlur={blur("email")} className={field(Boolean(errorOf("email")))} />
        )}
      </Field>
      <Field id={idOf("phone")} label={t("phoneLabel")} hint={t("phoneHelp")} error={errorOf("phone")}>
        {(a) => (
          <input {...a} type="tel" autoComplete="tel" value={form.phone}
            onChange={(e) => set({ phone: e.target.value })} onBlur={blur("phone")} className={field(Boolean(errorOf("phone")))} />
        )}
      </Field>
      <div className="grid grid-cols-2 gap-x-2 gap-y-3">
        <Field id={idOf("adults")} label={t("adults")} error={errorOf("adults")}>
          {(a) => (
            <input {...a} type="number" min={1} max={50} inputMode="numeric" value={form.adults}
              onChange={(e) => set({ adults: Number(e.target.value) })} onBlur={blur("adults")}
              className={field(Boolean(errorOf("adults")))} />
          )}
        </Field>
        <Field id={idOf("child_ages")} label={t("childAges")} error={errorOf("child_ages")}>
          {(a) => (
            <input {...a} placeholder={t("childAgesExample")} value={form.children}
              aria-describedby={[a["aria-describedby"], `${idOf("child_ages")}-help`].filter(Boolean).join(" ")}
              onChange={(e) => set({ children: e.target.value })} onBlur={blur("child_ages")}
              className={field(Boolean(errorOf("child_ages")))} />
          )}
        </Field>
        <p id={`${idOf("child_ages")}-help`} className="col-span-2 -mt-2 text-xs text-k-muted">
          {t("childAgesHelp")}
        </p>
        <Field id={idOf("start_date")} label={t("startDate")} error={errorOf("start_date")}>
          {(a) => (
            <input {...a} type="date" value={form.startDate}
              onChange={(e) => set({ startDate: e.target.value })} onBlur={blur("start_date")}
              className={field(Boolean(errorOf("start_date")))} />
          )}
        </Field>
        <Field id={idOf("budget_band")} label={t("budget")} error={errorOf("budget_band")}>
          {(a) => (
            <select {...a} value={form.budget} onChange={(e) => set({ budget: e.target.value })} onBlur={blur("budget_band")}
              className={field(Boolean(errorOf("budget_band")))}>
              <option value="">{t("budgetChoose")}</option>
              {BUDGET_BANDS.map((b) => (
                <option key={b.value} value={b.value}>
                  {budgetLabel(b.value, lang)}
                </option>
              ))}
            </select>
          )}
        </Field>
      </div>
      <Field id={idOf("message")} label={t("messageLabel")} error={errorOf("message")}>
        {(a) => (
          <textarea {...a} placeholder={t("messagePlaceholder")} rows={3} maxLength={1000} value={form.message}
            onChange={(e) => set({ message: e.target.value })} onBlur={blur("message")}
            className={field(Boolean(errorOf("message")))} />
        )}
      </Field>
      <div>
        <label className="flex items-start gap-2 text-xs text-k-body">
          <input
            id={idOf("consent")}
            type="checkbox"
            checked={form.consent}
            aria-required="true"
            aria-invalid={Boolean(errorOf("consent"))}
            aria-describedby={errorOf("consent") ? `${idOf("consent")}-error` : undefined}
            onChange={(e) => set({ consent: e.target.checked })}
            className="aa-focus mt-0.5 h-4 w-4 shrink-0"
          />
          <span>{t("consent", agency)}</span>
        </label>
        {errorOf("consent") && (
          <p id={`${idOf("consent")}-error`} className="mt-1 flex items-start gap-1 text-xs font-medium text-k-danger" data-testid="lead-error-consent">
            <Icon name="info" className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            {errorOf("consent")}
          </p>
        )}
      </div>
      <label className="flex items-start gap-2 text-xs text-k-body">
        <input
          type="checkbox"
          checked={form.marketing}
          onChange={(e) => set({ marketing: e.target.checked })}
          className="aa-focus mt-0.5 h-4 w-4 shrink-0"
        />
        <span>{t("marketing", agency)}</span>
      </label>
      <p className="text-xs text-k-muted">
        {t("privacy", agency)}
      </p>
      <p className="text-xs text-k-muted" data-testid="lead-legal-links">
        {t("howUsed")}{" "}
        {legal.links.map((l, i) => (
          <span key={l.href}>
            {i > 0 && " · "}
            <a
              href={l.href}
              target="_blank"
              rel="noopener noreferrer"
              className="aa-focus font-semibold text-k-ink underline underline-offset-2 hover:text-k-accent-deep"
            >
              {l.label}
            </a>
          </span>
        ))}{" "}
        {t("draft")}
      </p>
      {message && (
        <p role="alert" className="rounded-lg bg-k-danger-soft px-2.5 py-1.5 text-xs font-medium text-k-danger">
          {message}
        </p>
      )}
      {/* AA-1344: never disabled for a missing answer (a disabled button explains nothing); a send attempt flags it. */}
      <Button type="submit" size="md" className="w-full" disabled={busy} aria-busy={busy}>
        {busy ? t("sending") : t("send")}
      </Button>
    </form>
  );
}
