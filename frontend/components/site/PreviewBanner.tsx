// AA-1181 (b) — the marks of a TripPlanner preview of an unpublished hand-made tour (app/preview/tours/[token]):
// the "Preview — not published" banner under the site header, and the note that replaces the "Make it yours" card
// (a preview takes no booking and sends nothing to an advisor). Server components, kit tokens only.
import { formatPreviewExpiry } from "@/lib/tourPreview";
import { Icon } from "@/ui";

export default function PreviewBanner({ expiresAt }: { expiresAt: string }) {
  const until = formatPreviewExpiry(expiresAt);
  return (
    <div role="status" data-testid="preview-banner" className="border-b border-k-accent-border bg-k-accent-tint">
      <div className="mx-auto flex max-w-page items-start gap-3 px-gutter py-3 text-small text-k-ink">
        <Icon name="info" className="mt-0.5 h-4 w-4 shrink-0 text-k-accent-deep" />
        <p>
          <strong className="font-semibold">Preview — not published.</strong>{" "}
          This page shows a draft for review: travellers cannot find it, search engines do not index it and booking is
          off.{until ? ` The link works until ${until} or until the tour is changed.` : ""}
        </p>
      </div>
    </div>
  );
}

export function PreviewNote() {
  return (
    <div data-testid="preview-note" className="rounded-panel border border-dashed border-k-accent-border bg-k-card p-6">
      <p className="font-script text-script-sm text-k-ink">Preview</p>
      <p className="mt-3 text-small text-k-muted">
        This is how the tour page will look once it is published. Booking, the trip planner and the advisor are off in
        a preview.
      </p>
    </div>
  );
}
