// AA-1201 (S304/S305): TripPlanner's Web Vitals server route, the endpoint of the kit reporter mounted in
// app/layout.tsx. What it does (same-site check, 204 always, forward as app "tripplanner" to the CIS ingest under
// CIS_PUBLIC_API_BASE): lib/webVitalsRoute.ts handleWebVitals. withApiErrors is only the safety net of every /api route.
import { NextRequest } from "next/server";
import { withApiErrors } from "@/lib/apiError";
import { handleWebVitals } from "@/lib/webVitalsRoute";

export const dynamic = "force-dynamic";

export const POST = withApiErrors("web-vitals", (req: NextRequest): Promise<Response> => handleWebVitals(req));
