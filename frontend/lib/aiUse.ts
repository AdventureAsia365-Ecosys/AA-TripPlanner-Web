// AA-1346: the AI features shown at the top of the "ai" section of every legal page. aiUse.generated.json is made from the
// public table of the root AI Use Register (docs/architecture/ai-use-register.md) by .github/scripts/gen_legal_annex.py;
// the workflow ai-register-sync.yml (.github/scripts/check_ai_use.py) fails when it is stale. Never edit the JSON by hand.
import type { LegalAiFact } from "@/ui/core/LegalDocument";
import generated from "./aiUse.generated.json" with { type: "json" };

/** The features a planner has. An agency that keeps the planning chat off does not show it. */
export function aiUse({ planChat = true }: { planChat?: boolean } = {}): LegalAiFact[] {
  return generated.surfaces.tripplanner.filter((f) => planChat || f.key !== "planning-chat");
}
