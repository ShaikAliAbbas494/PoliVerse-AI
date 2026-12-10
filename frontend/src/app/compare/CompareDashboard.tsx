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
  // ever shown, so an older, slower response can never replace a
  // newer selection.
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

  const applySettings = (next: CompareSettings) => {
    router.push(`${pathname}?${toQueryString(next)}`, {
      scroll: false,
    });
  };

  return (
    <div className="mt-6 space-y-5">
      {/* Remounts with fresh fields whenever the URL changes
          (e.g. browser back / forward). */}
      <CompareControls
        key={toQueryString(settings)}
        initial={settings}
        loading={loading}
        onApply={applySettings}
        validate={validateSettings}
      />

      {validationError ? (
        <Notice
          tone="warning"
          title="Check the comparison settings"
          message={validationError}
        />
      ) : loading ? (
        <CompareSkeleton />
      ) : current?.error ? (
        <Notice
          tone="error"
          title="The comparison could not be loaded"
          message={current.error}
        />
      ) : current?.data ? (
        <ComparisonView data={current.data} />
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
      <>
        <div className="rounded-[20px] border border-black/[0.07] bg-white/95 p-8 text-center shadow-[0_10px_30px_rgba(40,55,45,0.055)]">
          <div className="text-[9px] font-black uppercase tracking-[0.2em] text-[#7a847d]">
            No matching comments
          </div>

          <h2 className="mt-2 font-serif text-2xl font-black text-[#18231c]">
            Nothing to compare yet
          </h2>

          <p className="mx-auto mt-2 max-w-xl text-sm leading-6 text-[#5f6a63]">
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
            className="mt-5 inline-flex rounded-full bg-[#138a55] px-5 py-2.5 text-[11px] font-black text-white shadow-[0_5px_15px_rgba(19,138,85,0.18)] transition hover:bg-[#0f7748]"
          >
            Analyse a video
          </Link>
        </div>

        <MethodNotes metadata={meta} overall={data.overall_comparison} />
      </>
    );
  }

  return (
    <>
      <div className="grid gap-4 md:grid-cols-2">
        <TargetSummaryCard
          side="target_a"
          input={meta.target_a.input}
          summary={data.overall_comparison.target_a}
        />

        <TargetSummaryCard
          side="target_b"
          input={meta.target_b.input}
          summary={data.overall_comparison.target_b}
        />
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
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

      <div className="grid gap-5 lg:grid-cols-2">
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
    </>
  );
}

/* =============================================================
   STATES
============================================================= */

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
      ? "border-red-500/20 bg-[#fff0ed] text-[#b3362b]"
      : "border-amber-500/25 bg-[#fff8e6] text-[#8a5a00]";

  return (
    <div
      role="alert"
      className={`rounded-[18px] border p-5 shadow-sm ${styles}`}
    >
      <div className="text-[10px] font-black uppercase tracking-[0.18em]">
        {title}
      </div>

      <p className="mt-1 text-sm font-semibold text-[#17211b]">
        {message}
      </p>
    </div>
  );
}

export function CompareSkeleton() {
  const block =
    "rounded-[20px] border border-black/[0.06] bg-white/70 shadow-[0_10px_30px_rgba(40,55,45,0.04)]";

  return (
    <div
      className="mt-6 animate-pulse space-y-5"
      aria-busy="true"
      aria-label="Loading comparison"
    >
      <div className={`${block} h-24`} />

      <div className="grid gap-4 md:grid-cols-2">
        <div className={`${block} h-44`} />
        <div className={`${block} h-44`} />
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        <div className={`${block} h-80`} />
        <div className={`${block} h-80`} />
      </div>

      <div className={`${block} h-80`} />
    </div>
  );
}
