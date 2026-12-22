"use client";

import { useState } from "react";
import {
  Area,
  AreaChart,
  Brush,
  CartesianGrid,
  ReferenceDot,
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
import { usePrefersReducedMotion } from "./motion";
import {
  Badge,
  CHART_THEME,
  ChartTooltip,
  EmptyBlock,
  Panel,
  SeriesLegend,
} from "./ui";

/* =============================================================
   TIMELINE
   -------------------------------------------------------------
   Comment counts per period (UTC; weeks start on Monday), as
   returned by the API. One metric at a time, both targets on
   the same single axis. With many periods a range slider lets
   the reader zoom; the summary always covers every period.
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
const METRIC_KEYS = Object.keys(METRICS) as MetricKey[];

const INTERVAL_NOUN: Record<Interval, { one: string; many: string }> = {
  day: { one: "day", many: "days" },
  week: { one: "week", many: "weeks" },
  month: { one: "month", many: "months" },
};

/** Above this many periods the zoom slider is shown. */
const BRUSH_THRESHOLD = 40;
const BRUSH_WINDOW = 60;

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
  const reducedMotion = usePrefersReducedMotion();
  const [metric, setMetric] = useState<MetricKey>("mentions");
  const config = METRICS[metric];
  const noun = INTERVAL_NOUN[interval];

  const points: Point[] = rows.map((row) => ({
    start: row.period_start,
    end: row.period_end,
    a: config.value(row.target_a),
    b: config.value(row.target_b),
  }));

  const showBrush = points.length > BRUSH_THRESHOLD;
  const showDots = points.length <= 24;
  const undatedTotal = undated.target_a + undated.target_b;
  const peakA = findPeak(points, "a");
  const peakB = findPeak(points, "b");
  const metricIndex = METRIC_KEYS.indexOf(metric);

  return (
    <Panel
      revealDelay={300}
      eyebrow={`Trend · per ${noun.one} · UTC${interval === "week" ? " · weeks start Monday" : ""}`}
      title="Comparison Timeline"
      badge={<Badge tone="slate">{formatNumber(points.length)} {points.length === 1 ? noun.one : noun.many}</Badge>}
      actions={
        <div
          role="radiogroup"
          aria-label="Timeline metric"
          className="relative grid grid-cols-3 rounded-xl border border-[#263449] bg-[#0B1220] p-1"
        >
          <span
            className="absolute bottom-1 top-1 rounded-lg bg-[#162235] shadow-[inset_0_0_0_1px_rgba(16,185,129,0.35)] transition-transform duration-300 ease-out motion-reduce:transition-none"
            style={{
              left: 4,
              width: "calc((100% - 8px) / 3)",
              transform: `translateX(${metricIndex * 100}%)`,
            }}
            aria-hidden="true"
          />

          {METRIC_KEYS.map((key) => (
            <button
              key={key}
              type="button"
              role="radio"
              aria-checked={metric === key}
              onClick={() => setMetric(key)}
              className={`relative z-10 rounded-lg px-3.5 py-1.5 text-[12px] font-medium transition-colors duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/50 ${
                metric === key
                  ? "text-[#F8FAFC]"
                  : "text-[#64748B] hover:text-[#CBD5E1]"
              }`}
            >
              {METRICS[key].label}
            </button>
          ))}
        </div>
      }
    >
      <p className="text-[13px] text-[#94A3B8]">
        {config.description}, by comment publish date.
      </p>

      {points.length === 0 ? (
        <div className="mt-5">
          <EmptyBlock>
            No dated comments for these settings, so there is no
            timeline to draw.
          </EmptyBlock>
        </div>
      ) : (
        <>
          <div className="mt-5 grid gap-3 sm:grid-cols-2">
            <SummaryTile
              name={nameA}
              color={SIDE_COLORS.target_a}
              points={points}
              keyName="a"
              peak={peakA}
              metricLabel={config.label}
              noun={noun}
            />
            <SummaryTile
              name={nameB}
              color={SIDE_COLORS.target_b}
              points={points}
              keyName="b"
              peak={peakB}
              metricLabel={config.label}
              noun={noun}
            />
          </div>

          <div className="mt-5 flex flex-wrap items-center justify-between gap-2">
            <SeriesLegend nameA={nameA} nameB={nameB} />

            <span className="flex items-center gap-1.5 text-[11px] text-[#64748B]">
              <span className="h-2.5 w-2.5 rounded-full border-2 border-[#F8FAFC] bg-transparent" />
              Peak {noun.one}
            </span>
          </div>

          <div className={`mt-3 w-full ${showBrush ? "h-[380px]" : "h-[320px]"}`}>
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart
                key={`${interval}-${points.length}`}
                data={points}
                margin={{ top: 12, right: 12, bottom: 0, left: -8 }}
                accessibilityLayer
              >
                <defs>
                  <linearGradient id="pv-area-a" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={SIDE_COLORS.target_a} stopOpacity={0.28} />
                    <stop offset="100%" stopColor={SIDE_COLORS.target_a} stopOpacity={0} />
                  </linearGradient>
                  <linearGradient id="pv-area-b" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={SIDE_COLORS.target_b} stopOpacity={0.22} />
                    <stop offset="100%" stopColor={SIDE_COLORS.target_b} stopOpacity={0} />
                  </linearGradient>
                </defs>

                <CartesianGrid
                  vertical={false}
                  stroke={CHART_THEME.grid}
                  strokeDasharray="3 5"
                />

                <XAxis
                  dataKey="start"
                  tickFormatter={(value: string) => formatDate(value)}
                  minTickGap={36}
                  tickLine={false}
                  axisLine={{ stroke: CHART_THEME.axis }}
                  tick={{ fontSize: 11, fill: CHART_THEME.tick }}
                  tickMargin={8}
                />

                <YAxis
                  allowDecimals={false}
                  tickLine={false}
                  axisLine={false}
                  tick={{ fontSize: 11, fill: CHART_THEME.muted }}
                  tickFormatter={(value: number) => formatNumber(value)}
                  width={46}
                />

                <Tooltip
                  cursor={{
                    stroke: "#475569",
                    strokeDasharray: "3 4",
                  }}
                  animationDuration={150}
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
                        title={title}
                        note={`${config.label} · comments per ${noun.one}`}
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

                <Area
                  type="monotone"
                  dataKey="a"
                  name={nameA}
                  stroke={SIDE_COLORS.target_a}
                  strokeWidth={2}
                  fill="url(#pv-area-a)"
                  dot={
                    showDots
                      ? { r: 4, strokeWidth: 2, stroke: CHART_THEME.surface, fill: SIDE_COLORS.target_a }
                      : false
                  }
                  activeDot={{ r: 5, strokeWidth: 2, stroke: CHART_THEME.surface }}
                  isAnimationActive={!reducedMotion}
                  animationDuration={1200}
                  animationEasing="ease-out"
                />

                <Area
                  type="monotone"
                  dataKey="b"
                  name={nameB}
                  stroke={SIDE_COLORS.target_b}
                  strokeWidth={2}
                  fill="url(#pv-area-b)"
                  dot={
                    showDots
                      ? { r: 4, strokeWidth: 2, stroke: CHART_THEME.surface, fill: SIDE_COLORS.target_b }
                      : false
                  }
                  activeDot={{ r: 5, strokeWidth: 2, stroke: CHART_THEME.surface }}
                  isAnimationActive={!reducedMotion}
                  animationBegin={150}
                  animationDuration={1200}
                  animationEasing="ease-out"
                />

                {peakA && (
                  <ReferenceDot
                    x={peakA.start}
                    y={peakA.a}
                    r={6}
                    fill={SIDE_COLORS.target_a}
                    stroke="#F8FAFC"
                    strokeWidth={2}
                  />
                )}

                {peakB && (
                  <ReferenceDot
                    x={peakB.start}
                    y={peakB.b}
                    r={6}
                    fill={SIDE_COLORS.target_b}
                    stroke="#F8FAFC"
                    strokeWidth={2}
                  />
                )}

                {showBrush && (
                  <Brush
                    dataKey="start"
                    height={28}
                    travellerWidth={10}
                    startIndex={Math.max(0, points.length - BRUSH_WINDOW)}
                    stroke="#334155"
                    fill="#0B1220"
                    tickFormatter={(value: string) => formatDate(value)}
                  />
                )}
              </AreaChart>
            </ResponsiveContainer>
          </div>

          {showBrush && (
            <p className="mt-2 text-[11px] text-[#64748B]">
              Showing the latest {BRUSH_WINDOW} of{" "}
              {formatNumber(points.length)} {noun.many}. Drag the
              slider handles to explore the full range.
            </p>
          )}
        </>
      )}

      {!filterApplied && undatedTotal > 0 && (
        <p className="mt-4 rounded-xl border border-[#263449] bg-[#0B1220]/60 px-3.5 py-2.5 text-[12px] leading-5 text-[#94A3B8]">
          <span className="font-semibold text-[#CBD5E1]">
            Not on the timeline:
          </span>{" "}
          {formatNumber(undated.target_a)} {nameA} and{" "}
          {formatNumber(undated.target_b)} {nameB} mentions have
          no published date. They are still included in the
          overall totals.
        </p>
      )}
    </Panel>
  );
}

/* -------------------------------------------------------------
   SUMMARY
------------------------------------------------------------- */

function findPeak(points: Point[], key: "a" | "b"): Point | null {
  return points.reduce<Point | null>(
    (best, point) =>
      point[key] > 0 && (!best || point[key] > best[key])
        ? point
        : best,
    null
  );
}

function SummaryTile({
  name,
  color,
  points,
  keyName,
  peak,
  metricLabel,
  noun,
}: {
  name: string;
  color: string;
  points: Point[];
  keyName: "a" | "b";
  peak: Point | null;
  metricLabel: string;
  noun: { one: string; many: string };
}) {
  const total = points.reduce((sum, point) => sum + point[keyName], 0);
  const active = points.filter((point) => point[keyName] > 0).length;
  const average = points.length > 0 ? total / points.length : 0;

  return (
    <div className="relative overflow-hidden rounded-2xl border border-[#263449] bg-[#0B1220]/70 p-4">
      <div
        className="absolute inset-y-0 left-0 w-[3px]"
        style={{ backgroundColor: color }}
        aria-hidden="true"
      />

      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-[13px] font-semibold text-[#F8FAFC]">
          {name}
        </span>
        <span className="text-[10px] uppercase tracking-[0.16em] text-[#64748B]">
          {metricLabel}
        </span>
      </div>

      <dl className="mt-3 grid grid-cols-3 gap-2">
        <div>
          <dt className="truncate text-[10px] uppercase tracking-[0.12em] text-[#64748B]">
            Total
          </dt>
          <dd className="mt-0.5 text-lg font-semibold tabular-nums text-[#F8FAFC]">
            {formatNumber(total)}
          </dd>
        </div>

        <div>
          <dt className="truncate text-[10px] uppercase tracking-[0.12em] text-[#64748B]">
            Avg / {noun.one}
          </dt>
          <dd className="mt-0.5 text-lg font-semibold tabular-nums text-[#F8FAFC]">
            {average.toFixed(1)}
          </dd>
        </div>

        <div>
          <dt className="truncate text-[10px] uppercase tracking-[0.12em] text-[#64748B]">
            Active {noun.many}
          </dt>
          <dd className="mt-0.5 text-lg font-semibold tabular-nums text-[#F8FAFC]">
            {formatNumber(active)}
          </dd>
        </div>
      </dl>

      <div className="mt-3 flex items-center gap-2 border-t border-[#1C2738] pt-2.5 text-[12px] text-[#94A3B8]">
        <span
          className="h-2 w-2 rounded-full"
          style={{ backgroundColor: color, boxShadow: `0 0 8px ${color}` }}
          aria-hidden="true"
        />
        {peak ? (
          <>
            Peak{" "}
            <span className="font-semibold tabular-nums text-[#F8FAFC]">
              {formatNumber(peak[keyName])}
            </span>{" "}
            in the {noun.one} of {formatDate(peak.start)}
          </>
        ) : (
          <>No activity in this range</>
        )}
      </div>
    </div>
  );
}
