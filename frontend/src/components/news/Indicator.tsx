import type { Indicator, Tone } from "../../lib/newsModel";

/* =============================================================
   INDICATOR CHIP — one sentiment or stance value
   -------------------------------------------------------------
   Same colours as the home dashboard (SENTIMENT_COLORS /
   STANCE_COLORS in src/app/page.tsx). The coloured dot carries
   identity; the label and score are always written as text, so
   nothing depends on colour alone.
============================================================= */

export const TONE_COLORS: Record<Tone, string> = {
  positive: "#10B981",
  neutral: "#94A3B8",
  negative: "#EF4444",
  uncertain: "#F59E0B",
  nostance: "#38BDF8",
  muted: "#475569",
};

export default function IndicatorChip({
  kind,
  indicator,
  scoreLabel,
}: {
  kind: string;
  indicator: Indicator;
  scoreLabel: string;
}) {
  const color = TONE_COLORS[indicator.tone];

  return (
    <div
      className={`flex min-w-0 items-center gap-2 rounded-xl border px-3 py-2 ${
        indicator.analysed
          ? "border-[#263449] bg-[#0B1220]/70"
          : "border-dashed border-[#334155] bg-transparent"
      }`}
    >
      <span
        className="h-2 w-2 shrink-0 rounded-full"
        style={{ backgroundColor: color, boxShadow: indicator.analysed ? `0 0 8px ${color}88` : undefined }}
        aria-hidden="true"
      />
      <div className="min-w-0">
        <div className="text-[9px] font-semibold uppercase tracking-[0.18em] text-[#64748B]">{kind}</div>
        <div className={`text-[13px] font-semibold leading-5 ${indicator.analysed ? "text-[#F8FAFC]" : "text-[#94A3B8]"}`}>
          {indicator.label}
        </div>
        {indicator.score !== null && (
          <div className="text-[11px] font-medium tabular-nums text-[#94A3B8]">
            {scoreLabel} {indicator.score}
          </div>
        )}
      </div>
    </div>
  );
}
