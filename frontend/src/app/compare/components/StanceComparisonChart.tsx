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

/* =============================================================
   TARGET-SPECIFIC STANCE
   -------------------------------------------------------------
   Grouped bars: one group per stance category, one bar per
   target. Bars show the SHARE of each target's own mentions,
   so targets with different mention volumes stay comparable.
   Counts are in the tooltip and the table below the chart.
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
      eyebrow="Target-aware analysis"
      title="Political Stance"
      badge="Per target"
      badgeClass="border-red-500/20 bg-red-50 text-red-600"
      description="Stance is decided separately for each target, from the part of the comment about that target. A comment can support one and oppose the other."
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
  badgeClass,
  description,
  rows,
  nameA,
  nameB,
  totalA,
  totalB,
  footer,
}: {
  eyebrow: string;
  title: string;
  badge: string;
  badgeClass: string;
  description: ReactNode;
  rows: ShareRow[];
  nameA: string;
  nameB: string;
  totalA: number;
  totalB: number;
  footer?: ReactNode;
}) {
  const maxShare = Math.max(0, ...rows.flatMap((row) => [row.a, row.b]));
  const yMax = Math.max(10, Math.ceil(maxShare / 10) * 10);

  return (
    <section className="rounded-[20px] border border-black/[0.07] bg-white/95 p-6 shadow-[0_10px_30px_rgba(40,55,45,0.055)]">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="text-[9px] font-black uppercase tracking-[0.2em] text-[#7a847d]">
            {eyebrow}
          </div>

          <h3 className="mt-1 font-serif text-2xl font-black text-[#18231c]">
            {title}
          </h3>
        </div>

        <div
          className={`shrink-0 rounded-lg border px-3 py-1.5 text-[9px] font-black uppercase tracking-widest ${badgeClass}`}
        >
          {badge}
        </div>
      </div>

      <p className="mt-2 text-xs leading-5 text-[#5f6a63]">
        {description}
      </p>

      <SeriesLegend nameA={nameA} nameB={nameB} />

      <div className="mt-3 h-64 w-full">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart
            data={rows}
            margin={{ top: 8, right: 4, bottom: 0, left: -12 }}
            barGap={2}
            barCategoryGap="22%"
            accessibilityLayer
          >
            <CartesianGrid vertical={false} stroke="#e9ebe7" />

            <XAxis
              dataKey="short"
              interval={0}
              tickLine={false}
              axisLine={{ stroke: "#d8dcd6" }}
              tick={{ fontSize: 10, fill: "#5f6a63", fontWeight: 600 }}
            />

            <YAxis
              domain={[0, yMax]}
              tickFormatter={(value: number) => `${value}%`}
              tickLine={false}
              axisLine={false}
              tick={{ fontSize: 10, fill: "#8a938d" }}
              width={44}
            />

            <Tooltip
              cursor={{ fill: "rgba(23,33,27,0.04)" }}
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
                        value: `${row.a}% · ${formatNumber(row.aCount)} of ${formatNumber(totalA)}`,
                      },
                      {
                        color: SIDE_COLORS.target_b,
                        name: nameB,
                        value: `${row.b}% · ${formatNumber(row.bCount)} of ${formatNumber(totalB)}`,
                      },
                    ]}
                  />
                );
              }}
            />

            <Bar
              dataKey="a"
              name={nameA}
              fill={SIDE_COLORS.target_a}
              radius={[4, 4, 0, 0]}
              maxBarSize={28}
              isAnimationActive={false}
            />

            <Bar
              dataKey="b"
              name={nameB}
              fill={SIDE_COLORS.target_b}
              radius={[4, 4, 0, 0]}
              maxBarSize={28}
              isAnimationActive={false}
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
    </section>
  );
}

/* =============================================================
   SMALL SHARED PIECES
============================================================= */

export function SeriesLegend({
  nameA,
  nameB,
}: {
  nameA: string;
  nameB: string;
}) {
  return (
    <ul className="mt-4 flex flex-wrap gap-x-5 gap-y-1 text-xs font-semibold text-[#536058]">
      <li className="flex items-center gap-2">
        <span
          className="h-3 w-3 rounded-[4px]"
          style={{ backgroundColor: SIDE_COLORS.target_a }}
          aria-hidden="true"
        />
        {nameA}
        <span className="text-[#8a938d]">(A)</span>
      </li>

      <li className="flex items-center gap-2">
        <span
          className="h-3 w-3 rounded-[4px]"
          style={{ backgroundColor: SIDE_COLORS.target_b }}
          aria-hidden="true"
        />
        {nameB}
        <span className="text-[#8a938d]">(B)</span>
      </li>
    </ul>
  );
}

export function ChartTooltip({
  title,
  lines,
}: {
  title: string;
  lines: { color: string; name: string; value: string }[];
}) {
  return (
    <div className="rounded-xl border border-black/10 bg-white px-3 py-2 text-xs shadow-[0_10px_30px_rgba(40,55,45,0.12)]">
      <div className="mb-1 font-black text-[#17211b]">{title}</div>

      {lines.map((line) => (
        <div
          key={line.name}
          className="flex items-center gap-2 text-[#536058]"
        >
          <span
            className="h-2.5 w-2.5 rounded-full"
            style={{ backgroundColor: line.color }}
            aria-hidden="true"
          />
          <span className="font-semibold">{line.name}</span>
          <span className="ml-auto pl-3 font-black text-[#17211b]">
            {line.value}
          </span>
        </div>
      ))}
    </div>
  );
}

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
    <div className="mt-4 overflow-x-auto">
      <table className="w-full text-left text-xs">
        <thead>
          <tr className="border-b border-black/[0.07] text-[9px] uppercase tracking-[0.14em] text-[#8a938d]">
            <th scope="col" className="py-2 pr-2 font-black">
              Category
            </th>
            <th scope="col" className="py-2 pr-2 text-right font-black">
              {nameA}
            </th>
            <th scope="col" className="py-2 text-right font-black">
              {nameB}
            </th>
          </tr>
        </thead>

        <tbody>
          {rows.map((row) => (
            <tr
              key={row.key}
              className="border-b border-black/[0.04] text-[#536058]"
            >
              <th scope="row" className="py-1.5 pr-2 font-semibold">
                {row.label}
              </th>
              <td className="py-1.5 pr-2 text-right">
                <span className="font-black text-[#17211b]">
                  {formatNumber(row.aCount)}
                </span>{" "}
                <span className="text-[#8a938d]">({row.a}%)</span>
              </td>
              <td className="py-1.5 text-right">
                <span className="font-black text-[#17211b]">
                  {formatNumber(row.bCount)}
                </span>{" "}
                <span className="text-[#8a938d]">({row.b}%)</span>
              </td>
            </tr>
          ))}

          <tr className="text-[#536058]">
            <th scope="row" className="py-1.5 pr-2 font-black">
              Mentions
            </th>
            <td className="py-1.5 pr-2 text-right font-black text-[#17211b]">
              {formatNumber(totalA)}
            </td>
            <td className="py-1.5 text-right font-black text-[#17211b]">
              {formatNumber(totalB)}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  );
}
