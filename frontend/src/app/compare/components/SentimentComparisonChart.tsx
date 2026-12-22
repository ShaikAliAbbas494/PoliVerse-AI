"use client";

import {
  SENTIMENT_KEYS,
  SENTIMENT_LABELS,
  percent,
  type TargetSummary,
} from "../../../api/compare";

import { GroupedShareChart, type ShareRow } from "./StanceComparisonChart";
import { Badge } from "./ui";

/* =============================================================
   WHOLE-COMMENT SENTIMENT
   -------------------------------------------------------------
   The stored RoBERTa prediction describes the ENTIRE comment,
   not the target. "KCR good, Revanth bad" has one sentiment and
   is counted for both targets. This chart therefore must never
   be read as "sentiment towards the target"; the stance chart
   is the target-specific measure.
============================================================= */

export default function SentimentComparisonChart({
  targetA,
  targetB,
}: {
  targetA: TargetSummary;
  targetB: TargetSummary;
}) {
  const rows: ShareRow[] = SENTIMENT_KEYS.map((key) => ({
    key,
    label: SENTIMENT_LABELS[key],
    short: SENTIMENT_LABELS[key],
    aCount: targetA.sentiment[key],
    bCount: targetB.sentiment[key],
    a: percent(targetA.sentiment[key], targetA.relevant_comments),
    b: percent(targetB.sentiment[key], targetB.relevant_comments),
  }));

  return (
    <GroupedShareChart
      revealDelay={240}
      eyebrow="NLP classification · RoBERTa"
      title="Whole-Comment Sentiment"
      badge={<Badge tone="amber" dot>Not target-specific</Badge>}
      description={
        <>
          <span className="mb-3 flex gap-3 rounded-xl border border-amber-400/20 bg-amber-400/[0.06] px-3.5 py-2.5 text-[12.5px] leading-5 text-amber-100/90">
            <span aria-hidden="true" className="mt-0.5 text-amber-300">
              ◐
            </span>
            <span>
              <span className="font-semibold text-amber-200">
                Overall tone of the whole comment — not
                sentiment about the target.
              </span>{" "}
              A comment praising one leader and criticising the
              other has a single sentiment, counted for both.
            </span>
          </span>
          For target-specific opinion, use the Political Stance
          chart.
        </>
      }
      rows={rows}
      nameA={targetA.target}
      nameB={targetB.target}
      totalA={targetA.relevant_comments}
      totalB={targetB.relevant_comments}
      footer={
        <p className="mt-3 text-[11px] leading-4 text-[#64748B]">
          “Not analyzed” = mentions with no stored sentiment
          prediction; they are not guessed.
        </p>
      }
    />
  );
}
