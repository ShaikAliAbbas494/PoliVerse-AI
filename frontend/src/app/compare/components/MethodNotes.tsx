"use client";

import { useId, useState } from "react";

import {
  formatDate,
  formatNumber,
  type ComparisonResponse,
} from "../../../api/compare";
import { Badge, Panel } from "./ui";

/* =============================================================
   METHODOLOGY
   -------------------------------------------------------------
   Every explanation shown here is the text the backend returns
   in comparison_metadata.definitions, plus the metadata of this
   exact request. The key limitations are always visible; the
   full definitions expand on demand.
============================================================= */

const DEFINITION_GROUPS: {
  key: string;
  title: string;
  icon: string;
}[] = [
  { key: "relevant_comments", title: "Target detection", icon: "◎" },
  { key: "stance", title: "Stance analysis (target-specific)", icon: "⚖" },
  { key: "sentiment", title: "Whole-comment sentiment", icon: "◐" },
  { key: "not_analyzed", title: "Not analyzed", icon: "∅" },
  { key: "confidence", title: "Confidence limitations", icon: "≈" },
  { key: "timeline", title: "Date handling", icon: "◷" },
  { key: "audience_overlap", title: "Audience overlap", icon: "⋂" },
];

const SOURCE_LABELS: Record<string, string> = {
  youtube: "YouTube",
  reddit: "Reddit",
  news: "News",
};

function formatConfidence(value: number | null): string {
  return value === null ? "—" : value.toFixed(2);
}

export default function MethodNotes({
  metadata,
  overall,
}: {
  metadata: ComparisonResponse["comparison_metadata"];
  overall: ComparisonResponse["overall_comparison"];
}) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const range = metadata.date_range;
  const definitions = metadata.definitions;

  const rangeLabel = range.filter_applied
    ? `${range.start_date ? formatDate(range.start_date) : "Earliest"} – ${
        range.end_date ? formatDate(range.end_date) : "Latest"
      }`
    : "All dates";

  const sourceLabel = (list: string[]) =>
    list.map((source) => SOURCE_LABELS[source] ?? source).join(", ");

  const facts = [
    {
      label: "Date range",
      value: rangeLabel,
      hint: `${range.timezone}${range.end_date_inclusive ? " · end date inclusive" : ""}`,
    },
    {
      label: "Comments scanned",
      value: formatNumber(metadata.comments_scanned),
      hint: "stored comments in range",
    },
    {
      label: "Without a date",
      value: formatNumber(metadata.comments_without_date),
      hint: "stored comments",
    },
    {
      label: "Avg. stance score",
      value: `${formatConfidence(overall.target_a.average_stance_confidence)} · ${formatConfidence(overall.target_b.average_stance_confidence)}`,
      hint: `${overall.target_a.target} · ${overall.target_b.target} — heuristic`,
    },
  ];

  const limitations = [
    "Sentiment describes the whole comment, not the target.",
    "Stance scores are fixed heuristic rule scores, not calibrated probabilities.",
    "Overlap counts comments, not unique people.",
    `Only ${sourceLabel(metadata.sources.available) || "no source"} is integrated${
      metadata.sources.not_integrated.length
        ? `; ${sourceLabel(metadata.sources.not_integrated)} are not.`
        : "."
    }`,
  ];

  return (
    <Panel
      id="compare-methodology"
      revealDelay={480}
      eyebrow="Transparency"
      title="Methodology & Limitations"
      badge={<Badge tone="emerald">Read-only analysis</Badge>}
    >
      <dl className="grid gap-2.5 sm:grid-cols-2 xl:grid-cols-4">
        {facts.map((fact) => (
          <div
            key={fact.label}
            className="rounded-2xl border border-[#263449] bg-[#0B1220]/70 px-4 py-3"
          >
            <dt className="text-[10px] font-semibold uppercase tracking-[0.16em] text-[#64748B]">
              {fact.label}
            </dt>
            <dd className="mt-1 text-[15px] font-semibold tabular-nums text-[#F8FAFC]">
              {fact.value}
            </dd>
            <dd className="text-[11px] text-[#64748B]">{fact.hint}</dd>
          </div>
        ))}
      </dl>

      <div className="mt-4 grid gap-4 lg:grid-cols-[1.1fr_0.9fr]">
        <div className="rounded-2xl border border-amber-400/20 bg-amber-400/[0.05] p-4">
          <div className="text-[10px] font-semibold uppercase tracking-[0.18em] text-amber-300">
            Key limitations
          </div>

          <ul className="mt-2.5 space-y-2">
            {limitations.map((item) => (
              <li key={item} className="flex gap-2.5 text-[13px] leading-5 text-[#E2E8F0]">
                <span className="mt-[7px] h-1.5 w-1.5 shrink-0 rounded-full bg-amber-300" aria-hidden="true" />
                {item}
              </li>
            ))}
          </ul>
        </div>

        <div className="rounded-2xl border border-[#263449] bg-[#0B1220]/70 p-4">
          <div className="text-[10px] font-semibold uppercase tracking-[0.18em] text-[#64748B]">
            How this request was computed
          </div>

          <dl className="mt-2.5 space-y-2 text-[13px]">
            <div>
              <dt className="text-[#64748B]">Stance method</dt>
              <dd className="text-[#E2E8F0]">{metadata.stance_method}</dd>
            </div>
            <div>
              <dt className="text-[#64748B]">Sentiment source</dt>
              <dd className="text-[#E2E8F0]">{metadata.sentiment_source}</dd>
            </div>
          </dl>
        </div>
      </div>

      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        aria-controls={panelId}
        className="mt-5 flex w-full items-center justify-between rounded-2xl border border-[#263449] bg-[#162235]/60 px-4 py-3 text-left text-[13px] font-semibold text-[#E2E8F0] transition duration-200 hover:border-emerald-400/35 hover:bg-[#162235] active:scale-[0.995] focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-emerald-400/20"
      >
        <span>
          Full methodology
          <span className="ml-2 font-normal text-[#64748B]">
            {open ? "Hide definitions" : "Show all definitions"}
          </span>
        </span>
        <span
          className={`text-[#10B981] transition-transform duration-300 ${open ? "rotate-180" : ""}`}
          aria-hidden="true"
        >
          ▾
        </span>
      </button>

      <div
        id={panelId}
        className={`grid transition-[grid-template-rows,opacity] duration-300 ease-out motion-reduce:transition-none ${
          open ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0"
        }`}
      >
        <div className="min-h-0 overflow-hidden" inert={!open}>
          <dl className="grid gap-3 pt-4 md:grid-cols-2">
            {DEFINITION_GROUPS.filter((group) => definitions[group.key]).map((group) => (
              <div
                key={group.key}
                className="rounded-2xl border border-[#263449] bg-[#0B1220]/60 p-4"
              >
                <dt className="flex items-center gap-2.5 text-[13px] font-semibold text-[#F8FAFC]">
                  <span
                    className="flex h-7 w-7 items-center justify-center rounded-lg border border-[#263449] bg-[#162235] text-[12px] text-[#10B981]"
                    aria-hidden="true"
                  >
                    {group.icon}
                  </span>
                  {group.title}
                </dt>
                <dd className="mt-2 text-[13px] leading-6 text-[#94A3B8]">
                  {definitions[group.key]}
                </dd>
              </div>
            ))}

            {/* Any definition the backend adds later still shows. */}
            {Object.entries(definitions)
              .filter(([key]) => !DEFINITION_GROUPS.some((group) => group.key === key))
              .map(([key, text]) => (
                <div
                  key={key}
                  className="rounded-2xl border border-[#263449] bg-[#0B1220]/60 p-4"
                >
                  <dt className="text-[13px] font-semibold text-[#F8FAFC]">{key}</dt>
                  <dd className="mt-2 text-[13px] leading-6 text-[#94A3B8]">{text}</dd>
                </div>
              ))}

            <div className="rounded-2xl border border-[#263449] bg-[#0B1220]/60 p-4">
              <dt className="flex items-center gap-2.5 text-[13px] font-semibold text-[#F8FAFC]">
                <span
                  className="flex h-7 w-7 items-center justify-center rounded-lg border border-[#263449] bg-[#162235] text-[12px] text-[#10B981]"
                  aria-hidden="true"
                >
                  ⊞
                </span>
                Data-source limitations
              </dt>
              <dd className="mt-2 text-[13px] leading-6 text-[#94A3B8]">
                Integrated: {sourceLabel(metadata.sources.available) || "none"}.
                {metadata.sources.not_integrated.length > 0 &&
                  ` Not integrated: ${sourceLabel(metadata.sources.not_integrated)} — no data is collected from them.`}{" "}
                Only comments already stored by analysing YouTube
                videos are included.
              </dd>
            </div>
          </dl>
        </div>
      </div>
    </Panel>
  );
}
