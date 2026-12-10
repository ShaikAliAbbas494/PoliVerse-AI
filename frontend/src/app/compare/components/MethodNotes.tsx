import {
  formatDate,
  formatNumber,
  type ComparisonResponse,
} from "../../../api/compare";

/* =============================================================
   METHOD NOTES
   -------------------------------------------------------------
   Shows how every number was produced, using the definitions
   the backend returns with each response.
============================================================= */

const DEFINITION_TITLES: Record<string, string> = {
  relevant_comments: "Mentions",
  stance: "Stance (target-specific)",
  sentiment: "Sentiment (whole comment)",
  not_analyzed: "Not analyzed",
  confidence: "Confidence",
  audience_overlap: "Audience overlap",
  timeline: "Timeline",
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
  const range = metadata.date_range;

  const rangeLabel = range.filter_applied
    ? `${range.start_date ? formatDate(range.start_date) : "Earliest"} – ${
        range.end_date ? formatDate(range.end_date) : "Latest"
      } (${range.timezone}${range.end_date_inclusive ? ", end date inclusive" : ""})`
    : "All dates";

  const facts = [
    { label: "Date range", value: rangeLabel },
    {
      label: "Comments scanned",
      value: formatNumber(metadata.comments_scanned),
    },
    {
      label: "Stored comments without a date",
      value: formatNumber(metadata.comments_without_date),
    },
    { label: "Stance method", value: metadata.stance_method },
    { label: "Sentiment source", value: metadata.sentiment_source },
  ];

  const definitions = Object.entries(metadata.definitions);

  return (
    <section className="rounded-[20px] border border-black/[0.07] bg-white/95 p-6 shadow-[0_10px_30px_rgba(40,55,45,0.055)]">
      <div className="text-[9px] font-black uppercase tracking-[0.2em] text-[#7a847d]">
        Transparency
      </div>

      <h3 className="mt-1 font-serif text-2xl font-black text-[#18231c]">
        How These Numbers Are Made
      </h3>

      <dl className="mt-5 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {facts.map((fact) => (
          <div
            key={fact.label}
            className="rounded-xl border border-black/[0.06] bg-[#faf9f4] px-3 py-2.5"
          >
            <dt className="text-[8px] font-black uppercase tracking-[0.16em] text-[#8a938d]">
              {fact.label}
            </dt>
            <dd className="mt-0.5 text-xs font-bold text-[#17211b]">
              {fact.value}
            </dd>
          </div>
        ))}

        <div className="rounded-xl border border-black/[0.06] bg-[#faf9f4] px-3 py-2.5">
          <dt className="text-[8px] font-black uppercase tracking-[0.16em] text-[#8a938d]">
            Avg. stance score · heuristic, not a probability
          </dt>
          <dd className="mt-0.5 text-xs font-bold text-[#17211b]">
            {overall.target_a.target}{" "}
            {formatConfidence(overall.target_a.average_stance_confidence)}
            {" · "}
            {overall.target_b.target}{" "}
            {formatConfidence(overall.target_b.average_stance_confidence)}
          </dd>
        </div>
      </dl>

      {definitions.length > 0 && (
        <details className="group mt-5 rounded-2xl border border-black/[0.07] bg-[#faf9f4] p-4">
          <summary className="cursor-pointer list-none text-[11px] font-black uppercase tracking-[0.14em] text-[#138a55]">
            <span className="group-open:hidden">Show definitions ↓</span>
            <span className="hidden group-open:inline">Hide definitions ↑</span>
          </summary>

          <dl className="mt-3 space-y-3">
            {definitions.map(([key, text]) => (
              <div key={key}>
                <dt className="text-xs font-black text-[#17211b]">
                  {DEFINITION_TITLES[key] ?? key}
                </dt>
                <dd className="mt-0.5 text-xs leading-5 text-[#5f6a63]">
                  {text}
                </dd>
              </div>
            ))}
          </dl>
        </details>
      )}
    </section>
  );
}
