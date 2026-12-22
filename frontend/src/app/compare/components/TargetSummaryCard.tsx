"use client";

import Image from "next/image";

import {
  formatNumber,
  percent,
  type Side,
  type TargetSummary,
} from "../../../api/compare";
import {
  SIDE_COLORS,
  SIDE_GLOWS,
  findTarget,
} from "../../../lib/targets";
import motion from "../motion.module.css";
import { AnimatedNumber } from "./motion";
import { delay } from "./ui";

/* =============================================================
   LEADER CARD
   -------------------------------------------------------------
   Head-to-head headline numbers for one target. Percentages
   are shares of the comments that mention this target; the
   values are exactly those returned by the API (only the
   on-screen count-up is animated).
============================================================= */

const oneDecimal = (value: number) =>
  (Math.round(value * 10) / 10).toFixed(1);

export default function TargetSummaryCard({
  side,
  input,
  summary,
  revealDelay = 0,
}: {
  side: Side;
  input: string;
  summary: TargetSummary;
  revealDelay?: number;
}) {
  const option = findTarget(summary.target);
  const color = SIDE_COLORS[side];
  const glow = SIDE_GLOWS[side];
  const total = summary.relevant_comments;
  const supportShare = percent(summary.stance.support, total);
  const opposeShare = percent(summary.stance.oppose, total);
  const net = Math.round((supportShare - opposeShare) * 10) / 10;
  const showAlias =
    input.trim().toLowerCase() !== summary.target.toLowerCase();
  const tag = side === "target_a" ? "A" : "B";

  return (
    <article
      style={{
        ...delay(revealDelay),
        backgroundImage: `radial-gradient(120% 90% at ${
          side === "target_a" ? "0% 0%" : "100% 0%"
        }, ${glow.replace("0.35", "0.16")}, transparent 60%), linear-gradient(180deg, #121D2F, #0F1828)`,
      }}
      className={`${motion.fadeUp} group relative overflow-hidden rounded-[24px] border border-[#263449] p-5 shadow-[0_30px_70px_-40px_rgba(0,0,0,0.9)] transition duration-300 hover:-translate-y-1 sm:p-6`}
    >
      {/* glowing identity edge */}
      <div
        className="pointer-events-none absolute inset-0 rounded-[24px] opacity-60 transition-opacity duration-300 group-hover:opacity-100"
        style={{
          boxShadow: `inset 0 0 0 1px ${color}40, 0 0 40px -18px ${glow}`,
        }}
        aria-hidden="true"
      />
      <div
        className="absolute inset-x-0 top-0 h-[3px]"
        style={{
          background: `linear-gradient(90deg, transparent, ${color}, transparent)`,
        }}
        aria-hidden="true"
      />

      <div className="relative flex items-center gap-4">
        <div
          className="relative shrink-0 rounded-[20px] p-[2px]"
          style={{
            background: `linear-gradient(135deg, ${color}, transparent 70%)`,
            boxShadow: `0 0 30px -10px ${glow}`,
          }}
        >
          {option ? (
            <Image
              src={option.image}
              alt={summary.target}
              width={80}
              height={80}
              priority
              className={`${motion.imageReveal} h-[72px] w-[72px] rounded-[18px] object-cover sm:h-20 sm:w-20`}
            />
          ) : (
            <div className="flex h-[72px] w-[72px] items-center justify-center rounded-[18px] bg-[#162235] text-2xl font-semibold text-[#94A3B8] sm:h-20 sm:w-20">
              {summary.target.slice(0, 1)}
            </div>
          )}
        </div>

        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span
              className="rounded-full px-2.5 py-1 text-[10px] font-bold uppercase tracking-[0.18em]"
              style={{
                color,
                backgroundColor: `${color}1A`,
                boxShadow: `inset 0 0 0 1px ${color}55`,
              }}
            >
              Target {tag}
            </span>

            {option && (
              <span className="text-[11px] font-medium uppercase tracking-[0.16em] text-[#64748B]">
                {option.kind}
              </span>
            )}
          </div>

          <h2 className="mt-2 truncate text-2xl font-semibold tracking-tight text-[#F8FAFC] sm:text-[28px]">
            {summary.target}
          </h2>

          {showAlias && (
            <p className="text-[11px] text-[#64748B]">
              Searched as “{input}”
            </p>
          )}
        </div>
      </div>

      <dl className="relative mt-6 grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        <Metric label="Mentions" hint={total === 1 ? "comment" : "comments"}>
          <AnimatedNumber
            value={total}
            format={(value) => formatNumber(Math.round(value))}
          />
        </Metric>

        <Metric
          label="Support"
          hint={countLabel(summary.stance.support)}
          accent="text-emerald-300"
        >
          <AnimatedNumber
            value={supportShare}
            format={(value) => `${oneDecimal(value)}%`}
          />
        </Metric>

        <Metric
          label="Oppose"
          hint={countLabel(summary.stance.oppose)}
          accent="text-rose-300"
        >
          <AnimatedNumber
            value={opposeShare}
            format={(value) => `${oneDecimal(value)}%`}
          />
        </Metric>

        <Metric label="Net stance" hint="support − oppose">
          <AnimatedNumber
            value={net}
            format={(value) => {
              const rounded = Math.round(value * 10) / 10;
              return `${rounded > 0 ? "+" : ""}${rounded.toFixed(1)}`;
            }}
          />
          <span className="ml-1 text-xs font-medium text-[#64748B]">pts</span>
        </Metric>
      </dl>

      {/* support vs oppose split, proportional to all mentions */}
      <div className="relative mt-4">
        <div className="flex h-1.5 w-full gap-[2px] overflow-hidden rounded-full bg-[#1E293B]">
          <div
            className="h-full rounded-l-full bg-emerald-400/80 transition-[width] duration-700 ease-out"
            style={{ width: `${supportShare}%` }}
          />
          <div
            className="h-full bg-rose-400/80 transition-[width] duration-700 ease-out"
            style={{ width: `${opposeShare}%` }}
          />
        </div>
        <div className="mt-1.5 flex justify-between text-[10px] text-[#64748B]">
          <span>Support / oppose share of mentions</span>
          <span>rest: neutral · uncertain · no stance</span>
        </div>
      </div>

      {total === 0 && (
        <p className="relative mt-4 rounded-xl border border-amber-400/25 bg-amber-400/[0.07] px-3 py-2 text-xs font-medium text-amber-200">
          No stored comment mentions {summary.target} for these
          settings.
        </p>
      )}
    </article>
  );
}

function countLabel(count: number): string {
  return `${formatNumber(count)} comment${count === 1 ? "" : "s"}`;
}

function Metric({
  label,
  hint,
  accent = "text-[#F8FAFC]",
  children,
}: {
  label: string;
  hint: string;
  accent?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="rounded-2xl border border-[#263449] bg-[#0B1220]/70 px-3.5 py-3 transition-colors duration-300 group-hover:border-[#2f3f57]">
      <dt className="text-[10px] font-semibold uppercase tracking-[0.16em] text-[#64748B]">
        {label}
      </dt>

      <dd
        className={`mt-1 text-[22px] font-semibold leading-tight tracking-tight tabular-nums sm:text-2xl ${accent}`}
      >
        {children}
      </dd>

      <dd className="mt-0.5 text-[11px] text-[#64748B]">{hint}</dd>
    </div>
  );
}
