"use client";

import {
  formatNumber,
  percent,
  type ComparisonResponse,
} from "../../../api/compare";
import { SIDE_COLORS } from "../../../lib/targets";
import motion from "../motion.module.css";
import { AnimatedNumber } from "./motion";
import { Badge, EmptyBlock, Panel, delay } from "./ui";

/* =============================================================
   AUDIENCE OVERLAP
   -------------------------------------------------------------
   Counted per COMMENT, not per unique commenter: author names
   are not a reliable identity, so the backend does not try.
============================================================= */

const BOTH_COLOR = "#94A3B8";

export default function AudienceOverlap({
  overlap,
  nameA,
  nameB,
}: {
  overlap: ComparisonResponse["audience_overlap"];
  nameA: string;
  nameB: string;
}) {
  const total =
    overlap.only_target_a + overlap.both + overlap.only_target_b;

  const segments = [
    {
      key: "only_a",
      label: `Only ${nameA}`,
      short: "Only A",
      value: overlap.only_target_a,
      color: SIDE_COLORS.target_a,
    },
    {
      key: "both",
      label: "Both targets",
      short: "Both",
      value: overlap.both,
      color: BOTH_COLOR,
    },
    {
      key: "only_b",
      label: `Only ${nameB}`,
      short: "Only B",
      value: overlap.only_target_b,
      color: SIDE_COLORS.target_b,
    },
  ];

  return (
    <Panel
      revealDelay={360}
      eyebrow="Co-mentions"
      title="Audience Overlap"
      badge={<Badge tone="slate">Unit: {overlap.unit}</Badge>}
    >
      <p className="text-[13px] leading-6 text-[#94A3B8]">
        How many comments mention one target, the other, or both.{" "}
        <span className="font-semibold text-[#F8FAFC]">
          These are comment counts, not unique people
        </span>{" "}
        — one person can write many comments.
      </p>

      {total === 0 ? (
        <div className="mt-5">
          <EmptyBlock>No comments mention either target.</EmptyBlock>
        </div>
      ) : (
        <>
          {/* proportional strip */}
          <div
            className="mt-6 flex h-5 w-full gap-[2px] overflow-hidden rounded-full bg-[#1E293B]"
            role="img"
            aria-label={segments
              .map((segment) => `${segment.label}: ${segment.value} comments`)
              .join(", ")}
          >
            {segments
              .filter((segment) => segment.value > 0)
              .map((segment, index) => (
                <div
                  key={segment.key}
                  className={`${motion.growX} h-full first:rounded-l-full last:rounded-r-full`}
                  style={{
                    ...delay(200 + index * 120),
                    width: `${(segment.value / total) * 100}%`,
                    backgroundColor: segment.color,
                    boxShadow: `0 0 18px -4px ${segment.color}`,
                  }}
                  title={`${segment.label}: ${formatNumber(segment.value)}`}
                />
              ))}
          </div>

          <div className="mt-2 flex justify-between text-[10px] uppercase tracking-[0.14em] text-[#64748B]">
            <span>{nameA}</span>
            <span>{nameB}</span>
          </div>

          {/* tiles */}
          <div className="mt-5 grid grid-cols-3 gap-2.5">
            {segments.map((segment) => (
              <div
                key={segment.key}
                className="rounded-2xl border border-[#263449] bg-[#0B1220]/70 p-3.5 transition duration-300 hover:-translate-y-0.5 hover:border-[#334155]"
              >
                <div className="flex items-center gap-1.5">
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: segment.color }}
                    aria-hidden="true"
                  />
                  <span className="truncate text-[11px] font-medium text-[#94A3B8]">
                    <span className="sm:hidden">{segment.short}</span>
                    <span className="hidden sm:inline">{segment.label}</span>
                  </span>
                </div>

                <div className="mt-2 text-xl font-semibold tabular-nums text-[#F8FAFC] sm:text-2xl">
                  <AnimatedNumber
                    value={segment.value}
                    format={(value) => formatNumber(Math.round(value))}
                  />
                </div>

                <div className="text-[11px] tabular-nums text-[#64748B]">
                  {percent(segment.value, total)}% of comments
                </div>
              </div>
            ))}
          </div>

          <div className="mt-4 flex items-center justify-between rounded-2xl border border-[#263449] bg-[#0B1220]/60 px-4 py-3">
            <span className="text-[12px] text-[#94A3B8]">
              Comments mentioning either target
            </span>
            <span className="text-lg font-semibold tabular-nums text-[#F8FAFC]">
              {formatNumber(total)}
            </span>
          </div>
        </>
      )}
    </Panel>
  );
}
