import {
  formatNumber,
  percent,
  type ComparisonResponse,
} from "../../../api/compare";
import { SIDE_COLORS } from "../../../lib/targets";

/* =============================================================
   AUDIENCE OVERLAP
   -------------------------------------------------------------
   Counted per COMMENT, not per unique commenter: author names
   are not a reliable identity, so the backend does not try.
============================================================= */

const BOTH_COLOR = "#8a938d";

export default function AudienceOverlap({
  overlap,
  nameA,
  nameB,
}: {
  overlap: ComparisonResponse["audience_overlap"];
  nameA: string;
  nameB: string;
}) {
  const total =
    overlap.only_target_a + overlap.both + overlap.only_target_b;

  const segments = [
    {
      key: "only_a",
      label: `Only ${nameA}`,
      value: overlap.only_target_a,
      color: SIDE_COLORS.target_a,
    },
    {
      key: "both",
      label: "Both",
      value: overlap.both,
      color: BOTH_COLOR,
    },
    {
      key: "only_b",
      label: `Only ${nameB}`,
      value: overlap.only_target_b,
      color: SIDE_COLORS.target_b,
    },
  ];

  return (
    <section className="rounded-[20px] border border-black/[0.07] bg-white/95 p-6 shadow-[0_10px_30px_rgba(40,55,45,0.055)]">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="text-[9px] font-black uppercase tracking-[0.2em] text-[#7a847d]">
            Co-mentions
          </div>

          <h3 className="mt-1 font-serif text-2xl font-black text-[#18231c]">
            Audience Overlap
          </h3>
        </div>

        <div className="shrink-0 rounded-lg border border-black/10 bg-[#faf9f4] px-3 py-1.5 text-[9px] font-black uppercase tracking-widest text-[#536058]">
          Unit: {overlap.unit}
        </div>
      </div>

      <p className="mt-2 text-xs leading-5 text-[#5f6a63]">
        How many comments mention one target, the other, or
        both. Counted per comment, <strong className="font-black text-[#17211b]">not per unique commenter</strong>.
      </p>

      {total === 0 ? (
        <div className="mt-5 rounded-2xl border border-dashed border-black/10 bg-[#faf9f4] p-6 text-center text-sm text-[#5f6a63]">
          No comments mention either target.
        </div>
      ) : (
        <>
          <div
            className="mt-5 flex h-4 w-full gap-[2px] overflow-hidden rounded-full bg-[#e9ebe7]"
            role="img"
            aria-label={segments
              .map((segment) => `${segment.label}: ${segment.value} comments`)
              .join(", ")}
          >
            {segments
              .filter((segment) => segment.value > 0)
              .map((segment) => (
                <div
                  key={segment.key}
                  className="h-full first:rounded-l-full last:rounded-r-full"
                  style={{
                    width: `${(segment.value / total) * 100}%`,
                    backgroundColor: segment.color,
                  }}
                  title={`${segment.label}: ${formatNumber(segment.value)}`}
                />
              ))}
          </div>

          <ul className="mt-5 space-y-3">
            {segments.map((segment) => (
              <li
                key={segment.key}
                className="flex items-center justify-between text-xs"
              >
                <span className="flex items-center gap-2 font-semibold text-[#536058]">
                  <span
                    className="h-3 w-3 rounded-[4px]"
                    style={{ backgroundColor: segment.color }}
                    aria-hidden="true"
                  />
                  {segment.label}
                </span>

                <span className="font-black text-[#17211b]">
                  {formatNumber(segment.value)}
                  <span className="ml-1 font-normal text-[#8a938d]">
                    ({percent(segment.value, total)}%)
                  </span>
                </span>
              </li>
            ))}
          </ul>

          <div className="mt-5 rounded-2xl border border-black/[0.07] bg-[#faf9f4] p-4">
            <div className="text-[9px] font-black uppercase tracking-[0.18em] text-[#8b938e]">
              Comments mentioning either target
            </div>

            <div className="mt-1 text-lg font-black text-[#17211b]">
              {formatNumber(total)}
            </div>
          </div>
        </>
      )}
    </section>
  );
}
