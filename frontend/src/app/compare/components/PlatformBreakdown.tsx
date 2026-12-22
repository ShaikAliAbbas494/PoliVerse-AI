import {
  formatNumber,
  type ComparisonResponse,
} from "../../../api/compare";
import { SIDE_COLORS } from "../../../lib/targets";
import { Badge, Panel } from "./ui";

/* =============================================================
   PLATFORM BREAKDOWN
   -------------------------------------------------------------
   Integration status comes straight from the API
   (comparison_metadata.sources). Only YouTube is integrated;
   Reddit and News are shown as "Not integrated" with no
   numbers — they are never presented as live data sources.
============================================================= */

const SOURCE_LABELS: Record<string, string> = {
  youtube: "YouTube",
  reddit: "Reddit",
  news: "News",
};

const SOURCE_ICONS: Record<string, string> = {
  youtube: "▶",
  reddit: "◉",
  news: "▤",
};

export default function PlatformBreakdown({
  youtube,
  sources,
}: {
  youtube: ComparisonResponse["platform_breakdown"]["youtube"];
  sources: ComparisonResponse["comparison_metadata"]["sources"];
}) {
  const youtubeIntegrated = sources.available.includes("youtube");

  return (
    <Panel
      revealDelay={420}
      eyebrow="Data sources"
      title="Platform Breakdown"
    >
      {/* Phones: stacked cards */}
      <ul className="space-y-2.5 sm:hidden">
        <li className="rounded-2xl border border-[#263449] bg-[#0B1220]/60 p-4">
          <div className="flex items-center justify-between gap-2">
            <PlatformName source="youtube" />
            {youtubeIntegrated ? (
              <Badge tone="emerald" dot>Integrated</Badge>
            ) : (
              <Badge tone="slate">Not integrated</Badge>
            )}
          </div>

          <dl className="mt-3 grid grid-cols-3 gap-2 text-right tabular-nums">
            {[
              { label: youtube.target_a.target, color: SIDE_COLORS.target_a, comments: youtube.target_a.relevant_comments, videos: youtube.target_a.videos_with_mentions },
              { label: youtube.target_b.target, color: SIDE_COLORS.target_b, comments: youtube.target_b.relevant_comments, videos: youtube.target_b.videos_with_mentions },
              { label: "Both", color: "#94A3B8", comments: youtube.comments_mentioning_both, videos: youtube.videos_with_both },
            ].map((item) => (
              <div key={item.label} className="rounded-xl border border-[#1C2738] bg-[#0B1220] px-2.5 py-2 text-left">
                <dt className="flex items-center gap-1.5 truncate text-[10px] uppercase tracking-[0.1em] text-[#64748B]">
                  <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ backgroundColor: item.color }} />
                  <span className="truncate">{item.label}</span>
                </dt>
                <dd className="mt-1 text-[13px]">
                  <Cell comments={item.comments} videos={item.videos} />
                </dd>
              </div>
            ))}
          </dl>
        </li>

        {sources.not_integrated.map((source) => (
          <li
            key={source}
            className="flex items-center justify-between gap-2 rounded-2xl border border-[#263449] bg-[#0B1220]/40 p-4"
          >
            <span className="opacity-60">
              <PlatformName source={source} />
            </span>
            <Badge tone="slate">Not integrated</Badge>
          </li>
        ))}
      </ul>

      {/* Tablet and up: table */}
      <div className="hidden overflow-x-auto rounded-2xl border border-[#263449] bg-[#0B1220]/60 sm:block">
        <table className="w-full min-w-[440px] text-left text-[13px]">
          <thead>
            <tr className="border-b border-[#263449] text-[10px] uppercase tracking-[0.16em] text-[#64748B]">
              <th scope="col" className="px-4 py-3 font-semibold">Platform</th>
              <th scope="col" className="px-4 py-3 font-semibold">Status</th>
              <th scope="col" className="px-4 py-3 text-right font-semibold">
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: SIDE_COLORS.target_a }} />
                  {youtube.target_a.target}
                </span>
              </th>
              <th scope="col" className="px-4 py-3 text-right font-semibold">
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: SIDE_COLORS.target_b }} />
                  {youtube.target_b.target}
                </span>
              </th>
              <th scope="col" className="px-4 py-3 text-right font-semibold">Both</th>
            </tr>
          </thead>

          <tbody>
            <tr className="border-b border-[#1C2738] transition-colors hover:bg-white/[0.02]">
              <th scope="row" className="px-4 py-3.5">
                <PlatformName source="youtube" />
              </th>
              <td className="px-4 py-3.5">
                {youtubeIntegrated ? (
                  <Badge tone="emerald" dot>Integrated</Badge>
                ) : (
                  <Badge tone="slate">Not integrated</Badge>
                )}
              </td>
              <td className="px-4 py-3.5 text-right tabular-nums">
                <Cell
                  comments={youtube.target_a.relevant_comments}
                  videos={youtube.target_a.videos_with_mentions}
                />
              </td>
              <td className="px-4 py-3.5 text-right tabular-nums">
                <Cell
                  comments={youtube.target_b.relevant_comments}
                  videos={youtube.target_b.videos_with_mentions}
                />
              </td>
              <td className="px-4 py-3.5 text-right tabular-nums">
                <Cell
                  comments={youtube.comments_mentioning_both}
                  videos={youtube.videos_with_both}
                />
              </td>
            </tr>

            {sources.not_integrated.map((source) => (
              <tr
                key={source}
                className="border-b border-[#1C2738] last:border-b-0"
              >
                <th scope="row" className="px-4 py-3.5 opacity-60">
                  <PlatformName source={source} />
                </th>
                <td className="px-4 py-3.5">
                  <Badge tone="slate">Not integrated</Badge>
                </td>
                <td
                  colSpan={3}
                  className="px-4 py-3.5 text-right text-[12px] text-[#64748B]"
                >
                  No data collected from this source
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <p className="mt-3 text-[11px] leading-4 text-[#64748B]">
        Each cell: comments that mention the target, and the
        number of videos they came from.
      </p>
    </Panel>
  );
}

function PlatformName({ source }: { source: string }) {
  return (
    <span className="flex items-center gap-2.5 font-medium text-[#F8FAFC]">
      <span
        className="flex h-7 w-7 items-center justify-center rounded-lg border border-[#263449] bg-[#162235] text-[10px] text-[#94A3B8]"
        aria-hidden="true"
      >
        {SOURCE_ICONS[source] ?? "•"}
      </span>
      {SOURCE_LABELS[source] ?? source}
    </span>
  );
}

function Cell({ comments, videos }: { comments: number; videos: number }) {
  return (
    <>
      <span className="block font-semibold text-[#F8FAFC]">
        {formatNumber(comments)}
      </span>
      <span className="block text-[11px] text-[#64748B]">
        {formatNumber(videos)} video{videos === 1 ? "" : "s"}
      </span>
    </>
  );
}
