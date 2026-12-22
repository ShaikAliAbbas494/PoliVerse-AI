/* =============================================================
   SUPPORTED POLITICAL TARGETS
   -------------------------------------------------------------
   The five canonical targets known to the backend's shared
   target matcher (backend/app/services/target_matcher.py).
   The backend also accepts aliases such as "Revanth", "K.C.R"
   or "TRS"; it resolves them and returns the canonical name in
   comparison_metadata.target_x.resolved.

   Note: AnalysisConsole.tsx and ReportButton.tsx still keep
   their own copies of this list. They are intentionally left
   untouched for now.
============================================================= */

export type TargetKind = "Leader" | "Party";

export type TargetOption = {
  name: string;
  kind: TargetKind;
  image: string;
};

export const TARGET_OPTIONS: readonly TargetOption[] = [
  {
    name: "KCR",
    kind: "Leader",
    image: "/images/targets/kcr.jpg",
  },
  {
    name: "Revanth Reddy",
    kind: "Leader",
    image: "/images/targets/revanth-reddy.jpg",
  },
  {
    name: "BRS",
    kind: "Party",
    image: "/images/targets/brs.jpg",
  },
  {
    name: "Congress",
    kind: "Party",
    image: "/images/targets/congress.jpg",
  },
  {
    name: "BJP",
    kind: "Party",
    image: "/images/targets/bjp.jpg",
  },
];

export const DEFAULT_TARGET_A = "KCR";
export const DEFAULT_TARGET_B = "Revanth Reddy";

/**
 * Finds a canonical target by name (case-insensitive).
 * Aliases are NOT resolved here; that is the backend's job.
 */
export function findTarget(
  name: string | null | undefined
): TargetOption | undefined {
  if (!name) {
    return undefined;
  }

  const normalized = name.trim().toLowerCase();

  return TARGET_OPTIONS.find(
    (option) => option.name.toLowerCase() === normalized
  );
}

/* =============================================================
   SERIES COLOURS (dark intelligence theme)
   -------------------------------------------------------------
   Identity colours for "target A" and "target B" in every
   comparison view. Validated as a pair on the dark card surface
   #111B2B: colour-blind safe (CVD ΔE 30), normal-vision ΔE 37,
   both above 3:1 contrast. Values are always also given as text.
============================================================= */

export const SIDE_COLORS = {
  target_a: "#3B82F6",
  target_b: "#F97316",
} as const;

/** Soft versions for glows, fills and tinted surfaces. */
export const SIDE_GLOWS = {
  target_a: "rgba(59, 130, 246, 0.35)",
  target_b: "rgba(249, 115, 22, 0.35)",
} as const;
