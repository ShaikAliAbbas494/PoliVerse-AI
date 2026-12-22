"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  usePathname,
  useRouter,
  useSearchParams,
} from "next/navigation";

import {
  DEFAULT_INTERVAL,
  INTERVALS,
  fetchComparison,
  getComparisonErrorMessage,
  type ComparisonResponse,
  type Interval,
} from "../../api/compare";
import {
  DEFAULT_TARGET_A,
  DEFAULT_TARGET_B,
} from "../../lib/targets";

import CompareControls, {
  type CompareSettings,
} from "./components/CompareControls";
import TargetSummaryCard from "./components/TargetSummaryCard";
import StanceComparisonChart from "./components/StanceComparisonChart";
import SentimentComparisonChart from "./components/SentimentComparisonChart";
import ComparisonTimeline from "./components/ComparisonTimeline";
import AudienceOverlap from "./components/AudienceOverlap";
import PlatformBreakdown from "./components/PlatformBreakdown";
import MethodNotes from "./components/MethodNotes";
import { delay } from "./components/ui";
import motion from "./motion.module.css";

/* =============================================================
   URL <-> SETTINGS
   -------------------------------------------------------------
   The URL is the single source of truth:
   /compare?target_a=KCR&target_b=Revanth%20Reddy&interval=week
   Missing values fall back to the defaults below.
============================================================= */

const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

function readSettings(
  params: URLSearchParams
): CompareSettings {
  return {
    targetA: (params.get("target_a") ?? DEFAULT_TARGET_A).trim(),
    targetB: (params.get("target_b") ?? DEFAULT_TARGET_B).trim(),
    startDate: (params.get("start_date") ?? "").trim(),
    endDate: (params.get("end_date") ?? "").trim(),
    interval: (params.get("interval") ?? DEFAULT_INTERVAL)
      .trim()
      .toLowerCase(),
  };
}

/** Canonical query string; also the identity of one request. */
function toQueryString(settings: CompareSettings): string {
  const query = new URLSearchParams();

  query.set("target_a", settings.targetA);
  query.set("target_b", settings.targetB);

  if (settings.startDate) {
    query.set("start_date", settings.startDate);
  }

  if (settings.endDate) {
    query.set("end_date", settings.endDate);
  }

  query.set("interval", settings.interval);

  return query.toString();
}

/**
 * Checks that can be made before calling the API. Target names
 * and aliases are validated by the backend, whose message is
 * shown as is.
 */
export function validateSettings(
  settings: CompareSettings
): string | null {
  if (!settings.targetA || !settings.targetB) {
    return "Choose two leaders or parties to compare.";
  }

  if (
    settings.targetA.toLowerCase() ===
    settings.targetB.toLowerCase()
  ) {
    return "Choose two different leaders or parties.";
  }

  if (!(INTERVALS as readonly string[]).includes(settings.interval)) {
    return "Interval must be day, week or month.";
  }

  for (const value of [settings.startDate, settings.endDate]) {
    if (value && !DATE_PATTERN.test(value)) {
      return "Dates must use the YYYY-MM-DD format.";
    }
  }

  if (
    settings.startDate &&
    settings.endDate &&
    settings.startDate > settings.endDate
  ) {
    return "The start date must be on or before the end date.";
  }

  return null;
}

/* =============================================================
   DASHBOARD
============================================================= */

type RequestResult =
  | { key: string; data: ComparisonResponse; error?: undefined }
  | { key: string; error: string; data?: undefined };

export default function CompareDashboard() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  const settings = readSettings(
    new URLSearchParams(searchParams.toString())
  );
  const validationError = validateSettings(settings);
  const requestKey = validationError
    ? null
    : toQueryString(settings);

  // Holds the outcome of ONE request, tagged with the query it
  // answered. Only a result whose key matches the current URL is
  // treated as current, so an older, slower response can never
  // replace a newer selection.
  const [result, setResult] =
    useState<RequestResult | null>(null);

  useEffect(() => {
    if (!requestKey) {
      return;
    }

    const query = new URLSearchParams(requestKey);
    const controller = new AbortController();
    let active = true;

    fetchComparison(
      {
        target_a: query.get("target_a") ?? "",
        target_b: query.get("target_b") ?? "",
        start_date: query.get("start_date") ?? undefined,
        end_date: query.get("end_date") ?? undefined,
        interval: (query.get("interval") ??
          DEFAULT_INTERVAL) as Interval,
      },
      controller.signal
    )
      .then((data) => {
        if (active) {
          setResult({ key: requestKey, data });
        }
      })
      .catch((error: unknown) => {
        if (active && !controller.signal.aborted) {
          setResult({
            key: requestKey,
            error: getComparisonErrorMessage(error),
          });
        }
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [requestKey]);

  const current =
    result && result.key === requestKey ? result : null;
  const loading = requestKey !== null && current === null;

  // While a NEW request is in flight, the previous successful
  // comparison stays on screen — dimmed, non-interactive and
  // labelled as "updating" — so numbers and charts can move
  // smoothly to the new values instead of flashing. It is never
  // presented as the answer to the new selection.
  const previous = loading && result?.data ? result.data : null;
  const shown = current?.data ?? previous;
  const updating = !current?.data && previous !== null;

  const applySettings = (next: CompareSettings) => {
    router.push(`${pathname}?${toQueryString(next)}`, {
      scroll: false,
    });
  };

  return (
    <div className="space-y-6">
      {/* Remounts with fresh fields whenever the URL changes
          (e.g. browser back / forward). */}
      <CompareControls
        key={toQueryString(settings)}
        initial={settings}
        loading={loading}
        onApply={applySettings}
        validate={validateSettings}
      />

      <div aria-live="polite" className="sr-only">
        {loading ? "Loading comparison…" : ""}
      </div>

      {validationError ? (
        <Notice
          tone="warning"
          title="Check the comparison settings"
          message={validationError}
        />
      ) : current?.error ? (
        <Notice
          tone="error"
          title="The comparison could not be loaded"
          message={current.error}
        />
      ) : shown ? (
        // One tree position for both the current and the dimmed
        // previous result, so cards and charts update in place
        // (numbers count from old to new) instead of remounting.
        <div className="relative">
          {updating && (
            <UpdatingBanner
              targetA={settings.targetA}
              targetB={settings.targetB}
            />
          )}

          <div
            aria-busy={updating}
            inert={updating}
            className={`transition-[opacity,filter] duration-300 ${
              updating
                ? "pointer-events-none select-none opacity-45 saturate-50"
                : ""
            }`}
          >
            <ComparisonView data={shown} />
          </div>
        </div>
      ) : loading ? (
        <CompareSkeleton />
      ) : null}
    </div>
  );
}

/* =============================================================
   RESULT VIEW
============================================================= */

function ComparisonView({
  data,
}: {
  data: ComparisonResponse;
}) {
  const meta = data.comparison_metadata;
  const nameA = meta.target_a.resolved;
  const nameB = meta.target_b.resolved;

  if (!meta.has_data) {
    return (
      <div className="space-y-6">
        <div
          className={`${motion.fadeUp} relative overflow-hidden rounded-[22px] border border-[#263449] bg-[#111B2B]/90 px-6 py-14 text-center`}
        >
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl border border-[#263449] bg-[#162235] text-lg text-[#64748B]">
            ∅
          </div>

          <div className="mt-5 text-[10px] font-semibold uppercase tracking-[0.22em] text-[#64748B]">
            No matching comments
          </div>

          <h2 className="mt-2 text-2xl font-semibold tracking-tight text-[#F8FAFC]">
            Nothing to compare yet
          </h2>

          <p className="mx-auto mt-3 max-w-xl text-sm leading-6 text-[#94A3B8]">
            None of the {meta.comments_scanned.toLocaleString("en-IN")}{" "}
            stored comments
            {meta.date_range.filter_applied
              ? " in this date range"
              : ""}{" "}
            mention {nameA} or {nameB}. Try a wider date range,
            or analyse more YouTube videos from the main
            dashboard.
          </p>

          <Link
            href="/"
            className="mt-6 inline-flex rounded-full bg-[#10B981] px-5 py-2.5 text-[13px] font-semibold text-[#04120C] shadow-[0_0_30px_-8px_rgba(16,185,129,0.8)] transition hover:bg-[#34D399] active:scale-[0.98]"
          >
            Analyse a video
          </Link>
        </div>

        <MethodNotes metadata={meta} overall={data.overall_comparison} />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="relative grid gap-5 md:grid-cols-2">
        <TargetSummaryCard
          side="target_a"
          input={meta.target_a.input}
          summary={data.overall_comparison.target_a}
          revealDelay={0}
        />

        <TargetSummaryCard
          side="target_b"
          input={meta.target_b.input}
          summary={data.overall_comparison.target_b}
          revealDelay={90}
        />

        {/* VS marker between the cards (desktop) */}
        <div
          className={`${motion.fadeUp} pointer-events-none absolute left-1/2 top-1/2 z-10 hidden h-12 w-12 -translate-x-1/2 -translate-y-1/2 items-center justify-center md:flex`}
          style={delay(180)}
          aria-hidden="true"
        >
          <div className="flex h-12 w-12 items-center justify-center rounded-full border border-[#334155] bg-[#0B1220] text-[11px] font-bold tracking-[0.18em] text-[#94A3B8] shadow-[0_0_0_6px_#080D18]">
            VS
          </div>
        </div>
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <StanceComparisonChart
          targetA={data.overall_comparison.target_a}
          targetB={data.overall_comparison.target_b}
        />

        <SentimentComparisonChart
          targetA={data.overall_comparison.target_a}
          targetB={data.overall_comparison.target_b}
        />
      </div>

      <ComparisonTimeline
        rows={data.timeline}
        interval={meta.interval}
        nameA={nameA}
        nameB={nameB}
        undated={meta.relevant_comments_without_date}
        filterApplied={meta.date_range.filter_applied}
      />

      <div className="grid gap-6 lg:grid-cols-2">
        <AudienceOverlap
          overlap={data.audience_overlap}
          nameA={nameA}
          nameB={nameB}
        />

        <PlatformBreakdown
          youtube={data.platform_breakdown.youtube}
          sources={meta.sources}
        />
      </div>

      <MethodNotes metadata={meta} overall={data.overall_comparison} />
    </div>
  );
}

/* =============================================================
   STATES
============================================================= */

function UpdatingBanner({
  targetA,
  targetB,
}: {
  targetA: string;
  targetB: string;
}) {
  return (
    <div className="sticky top-20 z-20 mb-4 flex justify-center">
      <div
        className={`${motion.fadeIn} flex items-center gap-3 overflow-hidden rounded-full border border-[#263449] bg-[#0B1220]/95 px-4 py-2 text-xs text-[#CBD5E1] shadow-[0_12px_30px_-10px_rgba(0,0,0,0.8)] backdrop-blur`}
      >
        <span className="relative h-1 w-16 overflow-hidden rounded-full bg-[#263449]">
          <span className={motion.progress} />
        </span>
        Updating to{" "}
        <span className="font-semibold text-[#F8FAFC]">
          {targetA} vs {targetB}
        </span>
        <span className="text-[#64748B]">· previous results dimmed</span>
      </div>
    </div>
  );
}

function Notice({
  tone,
  title,
  message,
}: {
  tone: "warning" | "error";
  title: string;
  message: string;
}) {
  const styles =
    tone === "error"
      ? "border-rose-400/25 bg-rose-500/[0.07] text-rose-300"
      : "border-amber-400/25 bg-amber-400/[0.07] text-amber-200";

  return (
    <div
      role="alert"
      className={`${motion.fadeUp} flex gap-4 rounded-[20px] border p-5 ${styles}`}
    >
      <div
        className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-current/30 text-sm font-bold"
        aria-hidden="true"
      >
        !
      </div>

      <div>
        <div className="text-[11px] font-semibold uppercase tracking-[0.18em]">
          {title}
        </div>

        <p className="mt-1 text-sm text-[#F8FAFC]">{message}</p>
      </div>
    </div>
  );
}

export function CompareSkeleton() {
  const block = `${motion.shimmer} rounded-[22px] border border-[#263449] bg-[#111B2B]/70`;

  return (
    <div
      className="space-y-6"
      aria-busy="true"
      aria-label="Loading comparison"
    >
      <div className="relative h-1 overflow-hidden rounded-full bg-[#162235]">
        <span className={motion.progress} />
      </div>

      <div className="grid gap-5 md:grid-cols-2">
        <div className={`${block} h-[244px]`} />
        <div className={`${block} h-[244px]`} />
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <div className={`${block} h-[520px]`} />
        <div className={`${block} h-[520px]`} />
      </div>

      <div className={`${block} h-[460px]`} />
    </div>
  );
}
