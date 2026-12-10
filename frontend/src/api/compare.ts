import axios from "axios";

import api from "./backend";

/* =============================================================
   GET /compare  —  RESPONSE TYPES
   -------------------------------------------------------------
   Mirrors backend/app/services/comparison_service.py
   (compare_targets). Keep in sync with the backend.
============================================================= */

export const INTERVALS = ["day", "week", "month"] as const;
export type Interval = (typeof INTERVALS)[number];
export const DEFAULT_INTERVAL: Interval = "week";

export const SIDES = ["target_a", "target_b"] as const;
export type Side = (typeof SIDES)[number];

export const STANCE_KEYS = [
  "support",
  "oppose",
  "neutral",
  "uncertain",
  "no_political_stance",
] as const;
export type StanceKey = (typeof STANCE_KEYS)[number];

export const STANCE_LABELS: Record<StanceKey, string> = {
  support: "Support",
  oppose: "Oppose",
  neutral: "Neutral",
  uncertain: "Uncertain",
  no_political_stance: "No Political Stance",
};

export const SENTIMENT_KEYS = [
  "positive",
  "neutral",
  "negative",
  "not_analyzed",
] as const;
export type SentimentKey = (typeof SENTIMENT_KEYS)[number];

export const SENTIMENT_LABELS: Record<SentimentKey, string> = {
  positive: "Positive",
  neutral: "Neutral",
  negative: "Negative",
  not_analyzed: "Not analyzed",
};

export type StanceCounts = Record<StanceKey, number>;
export type SentimentCounts = Record<SentimentKey, number>;

export type TargetSummary = {
  target: string;
  relevant_comments: number;
  stance: StanceCounts;
  sentiment: SentimentCounts;
  average_sentiment_confidence: number | null;
  average_stance_confidence: number | null;
};

export type TimelineSide = {
  mentions: number;
  stance: StanceCounts;
  sentiment: SentimentCounts;
};

export type TimelineRow = {
  period_start: string;
  period_end: string;
  target_a: TimelineSide;
  target_b: TimelineSide;
};

export type PlatformTarget = {
  target: string;
  relevant_comments: number;
  videos_with_mentions: number;
};

export type ComparisonResponse = {
  comparison_metadata: {
    target_a: { input: string; resolved: string };
    target_b: { input: string; resolved: string };
    date_range: {
      start_date: string | null;
      end_date: string | null;
      end_date_inclusive: boolean;
      timezone: string;
      filter_applied: boolean;
    };
    interval: Interval;
    sources: {
      available: string[];
      not_integrated: string[];
    };
    comments_scanned: number;
    comments_without_date: number;
    relevant_comments_without_date: Record<Side, number>;
    has_data: boolean;
    stance_method: string;
    sentiment_source: string;
    definitions: Record<string, string>;
  };
  overall_comparison: Record<Side, TargetSummary>;
  timeline: TimelineRow[];
  audience_overlap: {
    unit: "comments";
    both: number;
    only_target_a: number;
    only_target_b: number;
  };
  platform_breakdown: {
    youtube: {
      target_a: PlatformTarget;
      target_b: PlatformTarget;
      comments_mentioning_both: number;
      videos_with_both: number;
    };
  };
};

/* =============================================================
   REQUEST
============================================================= */

export type ComparisonParams = {
  target_a: string;
  target_b: string;
  start_date?: string;
  end_date?: string;
  interval: Interval;
};

export async function fetchComparison(
  params: ComparisonParams,
  signal?: AbortSignal
): Promise<ComparisonResponse> {
  // Empty optional dates are left out entirely: the backend
  // only accepts a strict YYYY-MM-DD value.
  const query: Record<string, string> = {
    target_a: params.target_a,
    target_b: params.target_b,
    interval: params.interval,
  };

  if (params.start_date) {
    query.start_date = params.start_date;
  }

  if (params.end_date) {
    query.end_date = params.end_date;
  }

  const response = await api.get<ComparisonResponse>(
    "/compare",
    { params: query, signal }
  );

  return response.data;
}

/**
 * Turns a failed request into a readable message. The backend's
 * own 400 message (e.g. an unknown or ambiguous target) is shown
 * as is.
 */
export function getComparisonErrorMessage(
  error: unknown
): string {
  if (axios.isAxiosError(error)) {
    const detail: unknown = error.response?.data?.detail;

    if (typeof detail === "string" && detail.trim()) {
      return detail;
    }

    // FastAPI validation errors (422) arrive as a list.
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0] as { msg?: unknown };

      if (typeof first?.msg === "string") {
        return first.msg;
      }
    }

    if (!error.response) {
      return "Cannot reach the PoliVerse API. Check that the backend is running.";
    }

    return `The comparison request failed (HTTP ${error.response.status}).`;
  }

  return "Something went wrong while loading the comparison.";
}

/* =============================================================
   FORMAT HELPERS
============================================================= */

/** Share of `total`, as a percentage with one decimal. */
export function percent(value: number, total: number): number {
  return total > 0
    ? Math.round((value / total) * 1000) / 10
    : 0;
}

export function formatNumber(value: number): string {
  return value.toLocaleString("en-IN");
}

/** "2026-01-05" -> "5 Jan 2026" (dates are UTC calendar days). */
export function formatDate(isoDate: string): string {
  const date = new Date(`${isoDate.slice(0, 10)}T00:00:00Z`);

  if (Number.isNaN(date.getTime())) {
    return isoDate;
  }

  return date.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}
