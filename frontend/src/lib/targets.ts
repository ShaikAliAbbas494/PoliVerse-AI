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
   SERIES COLOURS
   -------------------------------------------------------------
   Identity colours for "target A" and "target B" in every
   comparison chart. Validated as a categorical pair (blue /
   orange: CVD-safe, normal-vision ΔE 35). Orange sits below
   3:1 contrast on white, so every chart that uses it also shows
   its values as text (labels or a table).
============================================================= */

export const SIDE_COLORS = {
  target_a: "#257de0",
  target_b: "#f47230",
} as const;
