/* =============================================================
   DASHBOARD SUMMARY — current video only
   -------------------------------------------------------------
   The home dashboard shows metrics for the video analysed in the
   current session only. Before any analysis it is EMPTY; it never
   aggregates previously stored videos.

   Source: the "target_summary" block of POST /youtube/fetch-comments
   (backend/app/services/target_summary.py):
     comments_analyzed  every comment of the video
     target_mentions    the comments that mention the target
     sentiment / stance distributions over target_mentions only;
                        each adds up to target_mentions, so no
                        share can exceed 100%.

   The legacy target_sentiment / target_stance blocks of the same
   response are deliberately NOT used: their "no political stance"
   counted comments that do NOT mention the target.

   Pure module (no React, no network) so it can be unit-tested with
   `npm test`.
============================================================= */

export type TargetSummaryResponse = {
  target: string;
  resolved_target: string | null;
  scope: string;
  comments_analyzed: number;
  target_mentions: number;
  sentiment: Partial<
    Record<"positive" | "neutral" | "negative" | "not_analyzed", number>
  >;
  stance: Partial<
    Record<
      | "support"
      | "oppose"
      | "neutral"
      | "uncertain"
      | "no_political_stance"
      | "not_analyzed",
      number
    >
  >;
};

export type VideoMetrics = {
  kind: "video";
  scope: "video";
  target: string;
  commentsAnalyzed: number;
  mentions: number;
  sentiment: {
    positive: number;
    neutral: number;
    negative: number;
    notAnalyzed: number;
  };
  stance: {
    support: number;
    oppose: number;
    neutral: number;
    uncertain: number;
    noPoliticalStance: number;
    notAnalyzed: number;
  };
};

export type DashboardState =
  | { kind: "empty" }
  | { kind: "unavailable"; target: string; reason: string }
  | VideoMetrics;

/** Initial state: nothing analysed in this session yet. */
export const EMPTY_DASHBOARD: DashboardState = { kind: "empty" };

export const VIDEO_SCOPE_LABEL = "This video";

const DEFAULT_UNAVAILABLE_REASON =
  "Detailed target metrics are not available for this target.";

const count = (value: unknown): number => {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? Math.floor(number) : 0;
};

/**
 * Dashboard state for a completed video analysis.
 * Only a summary with scope "video" is accepted.
 */
export function dashboardFromAnalysis(
  response: unknown,
  target: string
): DashboardState {
  const data = (response ?? {}) as {
    target_summary?: TargetSummaryResponse | null;
    target_summary_unavailable_reason?: string | null;
  };

  const summary = data.target_summary;

  if (!summary || summary.scope !== "video") {
    return {
      kind: "unavailable",
      target,
      reason:
        data.target_summary_unavailable_reason ||
        DEFAULT_UNAVAILABLE_REASON,
    };
  }

  return {
    kind: "video",
    scope: "video",
    target,
    commentsAnalyzed: count(summary.comments_analyzed),
    mentions: count(summary.target_mentions),
    sentiment: {
      positive: count(summary.sentiment?.positive),
      neutral: count(summary.sentiment?.neutral),
      negative: count(summary.sentiment?.negative),
      notAnalyzed: count(summary.sentiment?.not_analyzed),
    },
    stance: {
      support: count(summary.stance?.support),
      oppose: count(summary.stance?.oppose),
      neutral: count(summary.stance?.neutral),
      uncertain: count(summary.stance?.uncertain),
      noPoliticalStance: count(summary.stance?.no_political_stance),
      notAnalyzed: count(summary.stance?.not_analyzed),
    },
  };
}
