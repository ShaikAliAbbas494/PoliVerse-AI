import { Panel } from "../../app/compare/components/ui";
import {
  SENTIMENT_LABELS,
  STANCE_LABELS,
  share,
  type NewsSummary,
  type SentimentLabel,
  type StanceLabel,
  type Tone,
} from "../../lib/newsModel";
import { TONE_COLORS } from "./Indicator";

/* =============================================================
   NEWS SUMMARY — counts of ARTICLES (never comments)
   -------------------------------------------------------------
   Sentiment and stance rows count only articles that mention
   the target AND were analysed. Not-analysed articles are a
   separate number, never folded into "Neutral". Every bar has
   its count and share written as text.
============================================================= */

const SENTIMENT_TONE: Record<SentimentLabel, Tone> = {
  Positive: "positive",
  Neutral: "neutral",
  Negative: "negative",
};

const STANCE_TONE: Record<StanceLabel, Tone> = {
  Support: "positive",
  Oppose: "negative",
  Neutral: "neutral",
  Uncertain: "uncertain",
  "No Political Stance": "nostance",
};

export default function NewsSummaryPanel({ summary, target }: { summary: NewsSummary; target: string }) {
  const base = summary.analysedMentioning;

  return (
    <Panel eyebrow="Article framing summary" title={`How these articles frame ${target}`}>
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Stat label="Articles" value={summary.articles} />
        <Stat label={`Mention ${target}`} value={summary.mentioning} />
        <Stat label="Analysed (mentioning)" value={base} />
        <Stat label="Not analysed" value={summary.notAnalysed} muted />
      </dl>

      {base === 0 ? (
        <p className="mt-5 text-sm text-[#94A3B8]">
          No analysed English article mentions {target} yet, so there is nothing to summarise.
        </p>
      ) : (
        <div className="mt-6 grid gap-6 lg:grid-cols-2">
          <Bars
            title="Sentiment of the article text"
            caption={`Out of ${base} analysed article${base === 1 ? "" : "s"} mentioning ${target}`}
            rows={SENTIMENT_LABELS.map((label) => ({
              label,
              count: summary.sentiment[label],
              tone: SENTIMENT_TONE[label],
            }))}
            base={base}
          />
          <Bars
            title={`Stance toward ${target} (keyword rules)`}
            caption={`Out of ${base} analysed article${base === 1 ? "" : "s"} mentioning ${target}`}
            rows={STANCE_LABELS.map((label) => ({
              label,
              count: summary.stance[label],
              tone: STANCE_TONE[label],
            }))}
            base={base}
          />
        </div>
      )}
    </Panel>
  );
}

function Stat({ label, value, muted = false }: { label: string; value: number; muted?: boolean }) {
  return (
    <div className="rounded-2xl border border-[#263449] bg-[#0B1220]/70 px-4 py-3">
      <dt className="text-[10px] font-semibold uppercase tracking-[0.16em] text-[#64748B]">{label}</dt>
      <dd className={`mt-1 text-2xl font-semibold tabular-nums ${muted ? "text-[#94A3B8]" : "text-[#F8FAFC]"}`}>
        {value}
      </dd>
    </div>
  );
}

function Bars({
  title,
  caption,
  rows,
  base,
}: {
  title: string;
  caption: string;
  rows: { label: string; count: number; tone: Tone }[];
  base: number;
}) {
  return (
    <figure>
      <figcaption>
        <div className="text-sm font-semibold text-[#E2E8F0]">{title}</div>
        <div className="mt-0.5 text-[11px] text-[#64748B]">{caption}</div>
      </figcaption>
      <ul className="mt-3 space-y-2.5">
        {rows.map((row) => {
          const percent = share(row.count, base);
          return (
            <li key={row.label} className="grid grid-cols-[minmax(0,9.5rem)_1fr_auto] items-center gap-3 text-[13px]">
              <span className="flex min-w-0 items-center gap-2 text-[#CBD5E1]">
                <span
                  className="h-2 w-2 shrink-0 rounded-full"
                  style={{ backgroundColor: TONE_COLORS[row.tone] }}
                  aria-hidden="true"
                />
                <span className="truncate">{row.label}</span>
              </span>
              <span className="h-2 overflow-hidden rounded-full bg-[#162235]" aria-hidden="true">
                <span
                  className="block h-full rounded-full"
                  style={{ width: `${percent}%`, backgroundColor: TONE_COLORS[row.tone] }}
                />
              </span>
              <span className="w-16 text-right tabular-nums text-[#F8FAFC]">
                {row.count}
                <span className="ml-1 text-[11px] text-[#64748B]">{percent}%</span>
              </span>
            </li>
          );
        })}
      </ul>
    </figure>
  );
}
