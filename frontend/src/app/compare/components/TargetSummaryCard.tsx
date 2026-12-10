import Image from "next/image";

import {
  formatNumber,
  percent,
  type Side,
  type TargetSummary,
} from "../../../api/compare";
import { SIDE_COLORS, findTarget } from "../../../lib/targets";

/* =============================================================
   TARGET SUMMARY CARD
   -------------------------------------------------------------
   Head-to-head headline numbers for one target. Percentages
   are shares of the comments that mention this target.
============================================================= */

export default function TargetSummaryCard({
  side,
  input,
  summary,
}: {
  side: Side;
  input: string;
  summary: TargetSummary;
}) {
  const option = findTarget(summary.target);
  const total = summary.relevant_comments;
  const supportShare = percent(summary.stance.support, total);
  const opposeShare = percent(summary.stance.oppose, total);
  const net = Math.round((supportShare - opposeShare) * 10) / 10;
  const showAlias =
    input.trim().toLowerCase() !== summary.target.toLowerCase();

  return (
    <article className="relative overflow-hidden rounded-[20px] border border-black/[0.07] bg-white/95 p-5 shadow-[0_10px_30px_rgba(40,55,45,0.055)]">
      <div
        className="absolute inset-x-0 top-0 h-1"
        style={{ backgroundColor: SIDE_COLORS[side] }}
        aria-hidden="true"
      />

      <div className="flex items-center gap-4">
        {option ? (
          <Image
            src={option.image}
            alt={summary.target}
            width={56}
            height={56}
            className="h-14 w-14 shrink-0 rounded-2xl border border-black/10 object-cover"
          />
        ) : (
          <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl bg-[#edf7f0] text-lg font-black text-[#138a55]">
            {summary.target.slice(0, 1)}
          </div>
        )}

        <div className="min-w-0">
          <div className="flex items-center gap-2 text-[9px] font-black uppercase tracking-[0.18em] text-[#7a847d]">
            <span
              className="h-2.5 w-2.5 rounded-full"
              style={{ backgroundColor: SIDE_COLORS[side] }}
              aria-hidden="true"
            />
            {side === "target_a" ? "Target A" : "Target B"}
            {option ? ` · ${option.kind}` : ""}
          </div>

          <h2 className="truncate font-serif text-2xl font-black text-[#18231c]">
            {summary.target}
          </h2>

          {showAlias && (
            <p className="text-[10px] text-[#78827c]">
              Searched as “{input}”
            </p>
          )}
        </div>
      </div>

      <dl className="mt-5 grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Stat
          label="Mentions"
          value={formatNumber(total)}
          hint={total === 1 ? "comment" : "comments"}
        />

        <Stat
          label="Support"
          value={`${supportShare}%`}
          hint={countLabel(summary.stance.support)}
          valueClass="text-[#138a55]"
        />

        <Stat
          label="Oppose"
          value={`${opposeShare}%`}
          hint={countLabel(summary.stance.oppose)}
          valueClass="text-[#c2392d]"
        />

        <Stat
          label="Net stance"
          value={`${net > 0 ? "+" : ""}${net} pts`}
          hint="support − oppose"
        />
      </dl>

      {total === 0 && (
        <p className="mt-3 rounded-xl bg-[#fff8e6] px-3 py-2 text-xs font-semibold text-[#8a5a00]">
          No stored comment mentions {summary.target}
          {" "}for these settings.
        </p>
      )}
    </article>
  );
}

function countLabel(count: number): string {
  return `${formatNumber(count)} comment${count === 1 ? "" : "s"}`;
}

function Stat({
  label,
  value,
  hint,
  valueClass = "text-[#17211b]",
}: {
  label: string;
  value: string;
  hint: string;
  valueClass?: string;
}) {
  return (
    <div className="rounded-xl border border-black/[0.06] bg-[#faf9f4] px-3 py-2.5">
      <dt className="text-[8px] font-black uppercase tracking-[0.16em] text-[#8a938d]">
        {label}
      </dt>

      <dd className={`mt-0.5 text-lg font-black tracking-tight ${valueClass}`}>
        {value}
      </dd>

      <dd className="text-[9px] text-[#78827c]">{hint}</dd>
    </div>
  );
}
