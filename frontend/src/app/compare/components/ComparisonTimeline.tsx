"use client";

import { useState } from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import {
  formatDate,
  formatNumber,
  type Interval,
  type Side,
  type TimelineRow,
} from "../../../api/compare";
import { SIDE_COLORS } from "../../../lib/targets";

import { ChartTooltip, SeriesLegend } from "./StanceComparisonChart";

/* =============================================================
   TIMELINE
   -------------------------------------------------------------
   Comment counts per period (UTC; weeks start on Monday). One
   metric at a time, both targets on the same single axis.
============================================================= */

const METRICS = {
  mentions: {
    label: "Mentions",
    description: "Comments mentioning each target",
    value: (side: TimelineRow[Side]) => side.mentions,
  },
  support: {
    label: "Support",
    description: "Comments supporting each target (target-specific stance)",
    value: (side: TimelineRow[Side]) => side.stance.support,
  },
  oppose: {
    label: "Oppose",
    description: "Comments opposing each target (target-specific stance)",
    value: (side: TimelineRow[Side]) => side.stance.oppose,
  },
} as const;

type MetricKey = keyof typeof METRICS;

const INTERVAL_NOUN: Record<Interval, string> = {
  day: "day",
  week: "week (Mon–Sun)",
  month: "month",
};

type Point = {
  start: string;
  end: string;
  a: number;
  b: number;
};

export default function ComparisonTimeline({
  rows,
  interval,
  nameA,
  nameB,
  undated,
  filterApplied,
}: {
  rows: TimelineRow[];
  interval: Interval;
  nameA: string;
  nameB: string;
  undated: Record<Side, number>;
  filterApplied: boolean;
}) {
  const [metric, setMetric] = useState<MetricKey>("mentions");
  const config = METRICS[metric];

  const points: Point[] = rows.map((row) => ({
    start: row.period_start,
    end: row.period_end,
    a: config.value(row.target_a),
    b: config.value(row.target_b),
  }));

  const showDots = points.length <= 24;
  const undatedTotal = undated.target_a + undated.target_b;

  return (
    <section className="rounded-[20px] border border-black/[0.07] bg-white/95 p-6 shadow-[0_10px_30px_rgba(40,55,45,0.055)]">
      <div className="flex flex-col justify-between gap-4 md:flex-row md:items-start">
        <div>
          <div className="text-[9px] font-black uppercase tracking-[0.2em] text-[#7a847d]">
            Trend · per {INTERVAL_NOUN[interval]} · UTC
          </div>

          <h3 className="mt-1 font-serif text-2xl font-black text-[#18231c]">
            Timeline
          </h3>

          <p className="mt-1 text-xs text-[#5f6a63]">
            {config.description}, by comment publish date.
          </p>
        </div>

        <div
          role="group"
          aria-label="Timeline metric"
          className="flex shrink-0 rounded-full border border-black/10 bg-[#faf9f4] p-1"
        >
          {(Object.keys(METRICS) as MetricKey[]).map((key) => (
            <button
              key={key}
              type="button"
              aria-pressed={metric === key}
              onClick={() => setMetric(key)}
              className={`rounded-full px-4 py-1.5 text-[11px] font-black transition ${
                metric === key
                  ? "bg-[#138a55] text-white shadow-[0_5px_15px_rgba(19,138,85,0.18)]"
                  : "text-[#536058] hover:text-[#138a55]"
              }`}
            >
              {METRICS[key].label}
            </button>
          ))}
        </div>
      </div>

      {points.length === 0 ? (
        <div className="mt-6 rounded-2xl border border-dashed border-black/10 bg-[#faf9f4] p-8 text-center text-sm text-[#5f6a63]">
          No dated comments for these settings, so there is no
          timeline to draw.
        </div>
      ) : (
        <>
          <SeriesLegend nameA={nameA} nameB={nameB} />

          <div className="mt-3 h-72 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart
                data={points}
                margin={{ top: 8, right: 12, bottom: 0, left: -12 }}
                accessibilityLayer
              >
                <CartesianGrid vertical={false} stroke="#e9ebe7" />

                <XAxis
                  dataKey="start"
                  tickFormatter={(value: string) =>
                    formatDate(value)
                  }
                  minTickGap={28}
                  tickLine={false}
                  axisLine={{ stroke: "#d8dcd6" }}
                  tick={{ fontSize: 10, fill: "#5f6a63" }}
                />

                <YAxis
                  allowDecimals={false}
                  tickLine={false}
                  axisLine={false}
                  tick={{ fontSize: 10, fill: "#8a938d" }}
                  width={44}
                />

                <Tooltip
                  cursor={{ stroke: "#9aa39d", strokeDasharray: "3 3" }}
                  content={({ active, payload }) => {
                    const point = payload?.[0]?.payload as
                      | Point
                      | undefined;

                    if (!active || !point) {
                      return null;
                    }

                    const title =
                      point.start === point.end
                        ? formatDate(point.start)
                        : `${formatDate(point.start)} – ${formatDate(point.end)}`;

                    return (
                      <ChartTooltip
                        title={`${title} · ${config.label}`}
                        lines={[
                          {
                            color: SIDE_COLORS.target_a,
                            name: nameA,
                            value: formatNumber(point.a),
                          },
                          {
                            color: SIDE_COLORS.target_b,
                            name: nameB,
                            value: formatNumber(point.b),
                          },
                        ]}
                      />
                    );
                  }}
                />

                <Line
                  type="monotone"
                  dataKey="a"
                  name={nameA}
                  stroke={SIDE_COLORS.target_a}
                  strokeWidth={2}
                  dot={
                    showDots
                      ? { r: 4, strokeWidth: 2, stroke: "#ffffff" }
                      : false
                  }
                  activeDot={{ r: 5, strokeWidth: 2, stroke: "#ffffff" }}
                  isAnimationActive={false}
                />

                <Line
                  type="monotone"
                  dataKey="b"
                  name={nameB}
                  stroke={SIDE_COLORS.target_b}
                  strokeWidth={2}
                  dot={
                    showDots
                      ? { r: 4, strokeWidth: 2, stroke: "#ffffff" }
                      : false
                  }
                  activeDot={{ r: 5, strokeWidth: 2, stroke: "#ffffff" }}
                  isAnimationActive={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </div>

          <TimelineTotals
            points={points}
            nameA={nameA}
            nameB={nameB}
            label={config.label}
          />
        </>
      )}

      {!filterApplied && undatedTotal > 0 && (
        <p className="mt-3 text-[10px] leading-4 text-[#8a938d]">
          Not on the timeline: {formatNumber(undated.target_a)}{" "}
          {nameA} and {formatNumber(undated.target_b)} {nameB}{" "}
          mentions have no published date. They are still
          included in the overall totals above.
        </p>
      )}
    </section>
  );
}

/* Text summary of the plotted series (the orange line sits
   below 3:1 contrast on white, so its values are also given
   as text). */
function TimelineTotals({
  points,
  nameA,
  nameB,
  label,
}: {
  points: Point[];
  nameA: string;
  nameB: string;
  label: string;
}) {
  const sum = (key: "a" | "b") =>
    points.reduce((total, point) => total + point[key], 0);

  const peak = (key: "a" | "b") =>
    points.reduce<Point | null>(
      (best, point) =>
        point[key] > 0 && (!best || point[key] > best[key])
          ? point
          : best,
      null
    );

  const rows = [
    { name: nameA, color: SIDE_COLORS.target_a, total: sum("a"), peak: peak("a"), key: "a" as const },
    { name: nameB, color: SIDE_COLORS.target_b, total: sum("b"), peak: peak("b"), key: "b" as const },
  ];

  return (
    <div className="mt-4 grid gap-2 sm:grid-cols-2">
      {rows.map((row) => (
        <div
          key={row.key}
          className="flex items-center gap-3 rounded-xl border border-black/[0.06] bg-[#faf9f4] px-3 py-2 text-xs text-[#536058]"
        >
          <span
            className="h-2.5 w-2.5 shrink-0 rounded-full"
            style={{ backgroundColor: row.color }}
            aria-hidden="true"
          />
          <span className="font-semibold">{row.name}</span>
          <span className="ml-auto text-right">
            <span className="font-black text-[#17211b]">
              {formatNumber(row.total)}
            </span>{" "}
            {label.toLowerCase()} in range
            {row.peak && (
              <span className="block text-[10px] text-[#8a938d]">
                Peak {formatNumber(row.peak[row.key])} ·{" "}
                {formatDate(row.peak.start)}
              </span>
            )}
          </span>
        </div>
      ))}
    </div>
  );
}
