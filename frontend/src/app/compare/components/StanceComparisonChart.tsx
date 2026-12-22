"use client";

import type { ReactNode } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import {
  STANCE_KEYS,
  STANCE_LABELS,
  formatNumber,
  percent,
  type TargetSummary,
} from "../../../api/compare";
import { SIDE_COLORS } from "../../../lib/targets";
import { usePrefersReducedMotion } from "./motion";
import {
  Badge,
  CHART_THEME,
  ChartTooltip,
  Panel,
  SeriesLegend,
} from "./ui";

/* =============================================================
   TARGET-SPECIFIC STANCE
   -------------------------------------------------------------
   Grouped bars: one group per stance category, one bar per
   target. Bars show the SHARE of each target's own mentions,
   so targets with different mention volumes stay comparable.
   Raw counts are in the tooltip and the table under the chart.
============================================================= */

const SHORT_STANCE_LABELS: Record<string, string> = {
  support: "Support",
  oppose: "Oppose",
  neutral: "Neutral",
  uncertain: "Uncertain",
  no_political_stance: "No stance",
};

export default function StanceComparisonChart({
  targetA,
  targetB,
}: {
  targetA: TargetSummary;
  targetB: TargetSummary;
}) {
  const rows: ShareRow[] = STANCE_KEYS.map((key) => ({
    key,
    label: STANCE_LABELS[key],
    short: SHORT_STANCE_LABELS[key],
    aCount: targetA.stance[key],
    bCount: targetB.stance[key],
    a: percent(targetA.stance[key], targetA.relevant_comments),
    b: percent(targetB.stance[key], targetB.relevant_comments),
  }));

  return (
    <GroupedShareChart
      revealDelay={160}
      eyebrow="Target-aware analysis"
      title="Political Stance"
      badge={<Badge tone="emerald" dot>Per target</Badge>}
      description={
        <>
          Stance is decided{" "}
          <span className="font-semibold text-[#F8FAFC]">
            separately for each target
          </span>
          , from the part of the comment about that target. One
          comment can support one target and oppose the other.
        </>
      }
      rows={rows}
      nameA={targetA.target}
      nameB={targetB.target}
      totalA={targetA.relevant_comments}
      totalB={targetB.relevant_comments}
    />
  );
}

/* =============================================================
   SHARED GROUPED-BAR CHART (stance + sentiment)
============================================================= */

export type ShareRow = {
  key: string;
  label: string;
  short: string;
  a: number;
  b: number;
  aCount: number;
  bCount: number;
};

export function GroupedShareChart({
  eyebrow,
  title,
  badge,
  description,
  rows,
  nameA,
  nameB,
  totalA,
  totalB,
  footer,
  revealDelay = 0,
}: {
  eyebrow: string;
  title: string;
  badge: ReactNode;
  description: ReactNode;
  rows: ShareRow[];
  nameA: string;
  nameB: string;
  totalA: number;
  totalB: number;
  footer?: ReactNode;
  revealDelay?: number;
}) {
  const reducedMotion = usePrefersReducedMotion();
  const maxShare = Math.max(0, ...rows.flatMap((row) => [row.a, row.b]));
  const yMax = Math.max(10, Math.ceil(maxShare / 10) * 10);

  return (
    <Panel
      eyebrow={eyebrow}
      title={title}
      badge={badge}
      revealDelay={revealDelay}
      className="flex flex-col"
    >
      <p className="text-[13px] leading-6 text-[#94A3B8]">
        {description}
      </p>

      <div className="mt-4">
        <SeriesLegend nameA={nameA} nameB={nameB} />
      </div>

      <div className="mt-3 h-[260px] w-full sm:h-[280px]">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart
            data={rows}
            margin={{ top: 10, right: 4, bottom: 0, left: -8 }}
            barGap={3}
            barCategoryGap="24%"
            accessibilityLayer
          >
            <CartesianGrid
              vertical={false}
              stroke={CHART_THEME.grid}
              strokeDasharray="3 5"
            />

            <XAxis
              dataKey="short"
              interval={0}
              tickLine={false}
              axisLine={{ stroke: CHART_THEME.axis }}
              tick={<WrappedTick />}
              height={44}
            />

            <YAxis
              domain={[0, yMax]}
              tickFormatter={(value: number) => `${value}%`}
              tickLine={false}
              axisLine={false}
              tick={{ fontSize: 11, fill: CHART_THEME.muted }}
              width={46}
            />

            <Tooltip
              cursor={{ fill: CHART_THEME.cursor, radius: 8 }}
              animationDuration={150}
              content={({ active, payload }) => {
                const row = payload?.[0]?.payload as ShareRow | undefined;

                if (!active || !row) {
                  return null;
                }

                return (
                  <ChartTooltip
                    title={row.label}
                    lines={[
                      {
                        color: SIDE_COLORS.target_a,
                        name: nameA,
                        value: `${row.a}% · ${formatNumber(row.aCount)} / ${formatNumber(totalA)}`,
                      },
                      {
                        color: SIDE_COLORS.target_b,
                        name: nameB,
                        value: `${row.b}% · ${formatNumber(row.bCount)} / ${formatNumber(totalB)}`,
                      },
                    ]}
                    note="Share of each target's own mentions"
                  />
                );
              }}
            />

            <Bar
              dataKey="a"
              name={nameA}
              fill={SIDE_COLORS.target_a}
              radius={[4, 4, 0, 0]}
              maxBarSize={30}
              isAnimationActive={!reducedMotion}
              animationDuration={900}
              animationEasing="ease-out"
            />

            <Bar
              dataKey="b"
              name={nameB}
              fill={SIDE_COLORS.target_b}
              radius={[4, 4, 0, 0]}
              maxBarSize={30}
              isAnimationActive={!reducedMotion}
              animationBegin={120}
              animationDuration={900}
              animationEasing="ease-out"
            />
          </BarChart>
        </ResponsiveContainer>
      </div>

      <ShareTable
        rows={rows}
        nameA={nameA}
        nameB={nameB}
        totalA={totalA}
        totalB={totalB}
      />

      {footer}
    </Panel>
  );
}

/* -------------------------------------------------------------
   X-AXIS TICK — one word per line, so long category names
   ("No stance", "Not analyzed") never collide on phones.
------------------------------------------------------------- */

function WrappedTick({
  x = 0,
  y = 0,
  payload,
}: {
  x?: number | string;
  y?: number | string;
  payload?: { value?: string | number };
}) {
  const words = String(payload?.value ?? "").split(" ");

  return (
    <text
      x={Number(x)}
      y={Number(y) + 6}
      textAnchor="middle"
      fill={CHART_THEME.tick}
      fontSize={12}
    >
      {words.map((word, index) => (
        <tspan key={index} x={Number(x)} dy={index === 0 ? 10 : 14}>
          {word}
        </tspan>
      ))}
    </text>
  );
}

/* -------------------------------------------------------------
   COUNTS + PERCENTAGES TABLE
------------------------------------------------------------- */

function ShareTable({
  rows,
  nameA,
  nameB,
  totalA,
  totalB,
}: {
  rows: ShareRow[];
  nameA: string;
  nameB: string;
  totalA: number;
  totalB: number;
}) {
  return (
    <div className="mt-5 overflow-x-auto rounded-2xl border border-[#263449] bg-[#0B1220]/60">
      <table className="w-full text-left text-[12.5px] sm:text-[13px]">
        <thead>
          <tr className="border-b border-[#263449] text-[10px] uppercase tracking-[0.16em] text-[#64748B]">
            <th scope="col" className="px-3 py-2.5 font-semibold sm:px-4">
              Category
            </th>
            <th scope="col" className="px-3 py-2.5 text-right font-semibold sm:px-4">
              <span className="inline-flex items-center gap-1.5">
                <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: SIDE_COLORS.target_a }} />
                {nameA}
              </span>
            </th>
            <th scope="col" className="px-3 py-2.5 text-right font-semibold sm:px-4">
              <span className="inline-flex items-center gap-1.5">
                <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: SIDE_COLORS.target_b }} />
                {nameB}
              </span>
            </th>
          </tr>
        </thead>

        <tbody>
          {rows.map((row) => (
            <tr
              key={row.key}
              className="border-b border-[#1C2738] text-[#94A3B8] transition-colors hover:bg-white/[0.02]"
            >
              <th scope="row" className="px-3 py-2 font-medium text-[#CBD5E1] sm:px-4">
                {row.label}
              </th>
              <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums sm:px-4">
                <span className="font-semibold text-[#F8FAFC]">
                  {formatNumber(row.aCount)}
                </span>{" "}
                <span className="text-[#64748B]">({row.a}%)</span>
              </td>
              <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums sm:px-4">
                <span className="font-semibold text-[#F8FAFC]">
                  {formatNumber(row.bCount)}
                </span>{" "}
                <span className="text-[#64748B]">({row.b}%)</span>
              </td>
            </tr>
          ))}

          <tr className="text-[#94A3B8]">
            <th scope="row" className="px-3 py-2.5 font-semibold text-[#F8FAFC] sm:px-4">
              Mentions
            </th>
            <td className="px-3 py-2.5 text-right font-semibold tabular-nums text-[#F8FAFC] sm:px-4">
              {formatNumber(totalA)}
            </td>
            <td className="px-3 py-2.5 text-right font-semibold tabular-nums text-[#F8FAFC] sm:px-4">
              {formatNumber(totalB)}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  );
}
