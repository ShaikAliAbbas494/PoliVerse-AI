"use client";

import {
  SENTIMENT_KEYS,
  SENTIMENT_LABELS,
  percent,
  type TargetSummary,
} from "../../../api/compare";

import { GroupedShareChart, type ShareRow } from "./StanceComparisonChart";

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
      eyebrow="NLP classification · RoBERTa"
      title="Whole-Comment Sentiment"
      badge="Not target-specific"
      badgeClass="border-amber-500/25 bg-[#fff8e6] text-[#8a5a00]"
      description={
        <>
          Overall tone of the comments that mention each target.
          <strong className="font-black text-[#17211b]">
            {" "}It is not sentiment about the target
          </strong>
          : a comment praising one leader and criticising the
          other has a single sentiment, counted for both. Use
          the stance chart for target-specific opinion.
        </>
      }
      rows={rows}
      nameA={targetA.target}
      nameB={targetB.target}
      totalA={targetA.relevant_comments}
      totalB={targetB.relevant_comments}
      footer={
        <p className="mt-3 text-[10px] leading-4 text-[#8a938d]">
          “Not analyzed” = mentions with no stored sentiment
          prediction; they are not guessed.
        </p>
      }
    />
  );
}
