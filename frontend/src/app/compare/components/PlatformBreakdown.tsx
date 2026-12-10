import {
  formatNumber,
  type ComparisonResponse,
} from "../../../api/compare";
import { SIDE_COLORS } from "../../../lib/targets";

/* =============================================================
   PLATFORM BREAKDOWN
   -------------------------------------------------------------
   Only YouTube is integrated. Reddit and News come from the
   backend's "not_integrated" list and are shown as such; they
   are never presented as live data sources.
============================================================= */

const SOURCE_LABELS: Record<string, string> = {
  youtube: "YouTube",
  reddit: "Reddit",
  news: "News",
};

export default function PlatformBreakdown({
  youtube,
  sources,
}: {
  youtube: ComparisonResponse["platform_breakdown"]["youtube"];
  sources: ComparisonResponse["comparison_metadata"]["sources"];
}) {
  const sides = [
    { key: "target_a" as const, data: youtube.target_a },
    { key: "target_b" as const, data: youtube.target_b },
  ];

  return (
    <section className="rounded-[20px] border border-black/[0.07] bg-white/95 p-6 shadow-[0_10px_30px_rgba(40,55,45,0.055)]">
      <div className="text-[9px] font-black uppercase tracking-[0.2em] text-[#7a847d]">
        Data sources
      </div>

      <h3 className="mt-1 font-serif text-2xl font-black text-[#18231c]">
        Platform Breakdown
      </h3>

      {sources.available.includes("youtube") && (
        <div className="mt-5 rounded-2xl border border-black/[0.07] bg-[#faf9f4] p-4">
          <div className="flex items-center justify-between">
            <span className="text-sm font-black text-[#17211b]">
              YouTube
            </span>

            <span className="rounded-full bg-emerald-50 px-3 py-1 text-[9px] font-black uppercase tracking-widest text-emerald-700">
              Integrated
            </span>
          </div>

          <table className="mt-3 w-full text-left text-xs">
            <thead>
              <tr className="text-[9px] uppercase tracking-[0.14em] text-[#8a938d]">
                <th scope="col" className="pb-1.5 font-black">
                  Target
                </th>
                <th scope="col" className="pb-1.5 text-right font-black">
                  Comments
                </th>
                <th scope="col" className="pb-1.5 text-right font-black">
                  Videos
                </th>
              </tr>
            </thead>

            <tbody className="text-[#536058]">
              {sides.map(({ key, data }) => (
                <tr key={key} className="border-t border-black/[0.05]">
                  <th scope="row" className="py-1.5 font-semibold">
                    <span className="flex items-center gap-2">
                      <span
                        className="h-2.5 w-2.5 rounded-full"
                        style={{ backgroundColor: SIDE_COLORS[key] }}
                        aria-hidden="true"
                      />
                      {data.target}
                    </span>
                  </th>
                  <td className="py-1.5 text-right font-black text-[#17211b]">
                    {formatNumber(data.relevant_comments)}
                  </td>
                  <td className="py-1.5 text-right font-black text-[#17211b]">
                    {formatNumber(data.videos_with_mentions)}
                  </td>
                </tr>
              ))}

              <tr className="border-t border-black/[0.05]">
                <th scope="row" className="py-1.5 font-semibold">
                  Both targets
                </th>
                <td className="py-1.5 text-right font-black text-[#17211b]">
                  {formatNumber(youtube.comments_mentioning_both)}
                </td>
                <td className="py-1.5 text-right font-black text-[#17211b]">
                  {formatNumber(youtube.videos_with_both)}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      )}

      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        {sources.not_integrated.map((source) => (
          <div
            key={source}
            className="rounded-2xl border border-dashed border-black/15 bg-white p-4 opacity-80"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-black text-[#7a847d]">
                {SOURCE_LABELS[source] ?? source}
              </span>

              <span className="rounded-full bg-[#eeeeea] px-3 py-1 text-[9px] font-black uppercase tracking-widest text-[#68736d]">
                Not integrated
              </span>
            </div>

            <p className="mt-2 text-[10px] leading-4 text-[#8a938d]">
              No data is collected from this source yet.
            </p>
          </div>
        ))}
      </div>
    </section>
  );
}
