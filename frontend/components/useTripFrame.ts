"use client";

// AA-1264 (S300 UI audit T8): a planner opened with a saved trip frames that trip's stops once (lib/tripFrame.ts
// decides), instead of the whole of Asia; a country in the URL or a search keeps its own framing, a later edit moves
// nothing. Used by components/MapView.tsx once its map is ready.
import { useEffect, useRef, type RefObject } from "react";
import type { MapEngine } from "@/lib/map-engine";
import { planTrip } from "@/lib/lines";
import { tripFrameDecision } from "@/lib/tripFrame";
import { useTrip } from "@/lib/useTrip";

export function useTripFrame(engineRef: RefObject<MapEngine | null>, mapReady: boolean): void {
  const { itinerary, filters, searchResults, ready } = useTrip();
  const tripFramedRef = useRef(false);
  useEffect(() => {
    const stops = planTrip(itinerary).stops.map((p) => p.coord);
    const decision = tripFrameDecision({
      ready: mapReady && ready,
      decided: tripFramedRef.current,
      stops: stops.length,
      country: filters.country,
      searching: searchResults !== null,
    });
    if (decision === "wait") return;
    tripFramedRef.current = true;
    if (decision === "frame") engineRef.current?.fitTo(stops, { padding: 80, maxZoom: 8, durationMs: 700 });
  }, [engineRef, itinerary, mapReady, ready, filters.country, searchResults]);
}
