import type { CSSProperties, ReactNode } from "react";

import { SIDE_COLORS } from "../../../lib/targets";
import motion from "../motion.module.css";

/* =============================================================
   DARK INTELLIGENCE THEME — SHARED UI
   -------------------------------------------------------------
   Design tokens (kept in one place):
     page #080D18 · secondary #0B1220 · card #111B2B
     elevated #162235 · border #263449 · accent #10B981
     text #F8FAFC / #94A3B8 / #64748B
============================================================= */

export const CHART_THEME = {
  grid: "#263449",
  axis: "#334155",
  tick: "#94A3B8",
  muted: "#64748B",
  cursor: "rgba(148, 163, 184, 0.06)",
  surface: "#111B2B",
} as const;

/** Stagger helper for the entrance animation. */
export function delay(ms: number): CSSProperties {
  return { "--pv-delay": `${ms}ms` } as CSSProperties;
}

/* -------------------------------------------------------------
   PANEL — the standard analytics card
------------------------------------------------------------- */

export function Panel({
  eyebrow,
  title,
  badge,
  actions,
  children,
  className = "",
  revealDelay = 0,
  id,
}: {
  eyebrow?: ReactNode;
  title?: ReactNode;
  badge?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  revealDelay?: number;
  id?: string;
}) {
  return (
    <section
      id={id}
      style={delay(revealDelay)}
      className={`${motion.fadeUp} relative min-w-0 rounded-[22px] border border-[#263449] bg-[#111B2B]/90 p-5 shadow-[0_24px_60px_-28px_rgba(0,0,0,0.8)] ring-1 ring-inset ring-white/[0.02] backdrop-blur-sm transition-colors duration-300 hover:border-[#2f3f57] sm:p-6 ${className}`}
    >
      {/* top hairline highlight */}
      <div
        className="pointer-events-none absolute inset-x-6 top-0 h-px bg-gradient-to-r from-transparent via-white/10 to-transparent"
        aria-hidden="true"
      />

      {(eyebrow || title || badge || actions) && (
        <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0">
            {eyebrow && (
              <div className="text-[10px] font-semibold uppercase tracking-[0.22em] text-[#64748B]">
                {eyebrow}
              </div>
            )}

            {title && (
              <h3 className="mt-1.5 text-xl font-semibold tracking-tight text-[#F8FAFC] sm:text-[22px]">
                {title}
              </h3>
            )}
          </div>

          {(badge || actions) && (
            <div className="flex shrink-0 flex-wrap items-center gap-2">
              {badge}
              {actions}
            </div>
          )}
        </div>
      )}

      {children}
    </section>
  );
}

/* -------------------------------------------------------------
   BADGE
------------------------------------------------------------- */

const BADGE_TONES = {
  emerald: "border-emerald-400/25 bg-emerald-400/10 text-emerald-300",
  amber: "border-amber-400/30 bg-amber-400/10 text-amber-200",
  slate: "border-[#334155] bg-[#162235] text-[#94A3B8]",
  rose: "border-rose-400/25 bg-rose-400/10 text-rose-300",
} as const;

export function Badge({
  tone = "slate",
  children,
  dot = false,
}: {
  tone?: keyof typeof BADGE_TONES;
  children: ReactNode;
  dot?: boolean;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-1 text-[10px] font-semibold uppercase tracking-[0.14em] ${BADGE_TONES[tone]}`}
    >
      {dot && (
        <span
          className="h-1.5 w-1.5 rounded-full bg-current"
          aria-hidden="true"
        />
      )}
      {children}
    </span>
  );
}

/* -------------------------------------------------------------
   SERIES LEGEND + TOOLTIP
------------------------------------------------------------- */

export function SeriesLegend({
  nameA,
  nameB,
}: {
  nameA: string;
  nameB: string;
}) {
  const items = [
    { name: nameA, tag: "A", color: SIDE_COLORS.target_a },
    { name: nameB, tag: "B", color: SIDE_COLORS.target_b },
  ];

  return (
    <ul className="flex flex-wrap gap-x-5 gap-y-1.5 text-[13px] font-medium text-[#CBD5E1]">
      {items.map((item) => (
        <li key={item.tag} className="flex items-center gap-2">
          <span
            className="h-2.5 w-2.5 rounded-[3px]"
            style={{
              backgroundColor: item.color,
              boxShadow: `0 0 10px ${item.color}66`,
            }}
            aria-hidden="true"
          />
          {item.name}
          <span className="text-[11px] text-[#64748B]">
            Target {item.tag}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function ChartTooltip({
  title,
  lines,
  note,
}: {
  title: string;
  lines: { color: string; name: string; value: string }[];
  note?: string;
}) {
  return (
    <div
      className={`${motion.popIn} min-w-[200px] rounded-xl border border-[#334155] bg-[#0B1220]/95 px-3.5 py-2.5 text-xs shadow-[0_18px_40px_-12px_rgba(0,0,0,0.85)] backdrop-blur`}
    >
      <div className="mb-1.5 font-semibold text-[#F8FAFC]">{title}</div>

      {lines.map((line) => (
        <div
          key={line.name}
          className="flex items-center gap-2 py-0.5 text-[#94A3B8]"
        >
          <span
            className="h-2 w-2 rounded-full"
            style={{ backgroundColor: line.color }}
            aria-hidden="true"
          />
          <span>{line.name}</span>
          <span className="ml-auto pl-4 font-semibold tabular-nums text-[#F8FAFC]">
            {line.value}
          </span>
        </div>
      ))}

      {note && (
        <div className="mt-1.5 border-t border-[#263449] pt-1.5 text-[10px] text-[#64748B]">
          {note}
        </div>
      )}
    </div>
  );
}

/* -------------------------------------------------------------
   EMPTY BLOCK
------------------------------------------------------------- */

export function EmptyBlock({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-2xl border border-dashed border-[#263449] bg-[#0B1220]/60 px-6 py-10 text-center text-sm text-[#94A3B8]">
      {children}
    </div>
  );
}
