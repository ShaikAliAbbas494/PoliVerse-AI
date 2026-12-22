import { ENGLISH_ONLY_TEXT, NEWS_SCOPE_TEXT, SENTIMENT_SCORE_TEXT, STANCE_SCORE_TEXT } from "../../lib/newsModel";

/* =============================================================
   NEWS NOTICES — always visible on the News page
============================================================= */

export default function NewsNotices({ fixtureNotice }: { fixtureNotice?: string | null }) {
  return (
    <div className="grid gap-3 lg:grid-cols-[1.4fr_1fr]">
      <aside
        aria-label="What these results mean"
        className="rounded-2xl border border-[#263449] bg-[#0B1220]/70 px-5 py-4 text-[13px] leading-6 text-[#94A3B8]"
      >
        <div className="mb-1 text-[10px] font-semibold uppercase tracking-[0.2em] text-[#34D399]">
          Article framing, not public opinion
        </div>
        <p>{NEWS_SCOPE_TEXT}</p>
        <p className="mt-1 text-[12px] text-[#64748B]">
          {SENTIMENT_SCORE_TEXT} {STANCE_SCORE_TEXT}
        </p>
      </aside>

      <div className="grid gap-3">
        <aside
          aria-label="Language support"
          className="rounded-2xl border border-[#263449] bg-[#0B1220]/70 px-5 py-4 text-[13px] leading-6 text-[#94A3B8]"
        >
          <div className="mb-1 text-[10px] font-semibold uppercase tracking-[0.2em] text-[#93C5FD]">English only</div>
          <p>{ENGLISH_ONLY_TEXT}</p>
        </aside>

        {fixtureNotice && (
          <aside
            aria-label="Sample data"
            className="rounded-2xl border border-amber-400/30 bg-amber-400/[0.07] px-5 py-3 text-[12px] leading-5 text-amber-100"
          >
            {fixtureNotice}
          </aside>
        )}
      </div>
    </div>
  );
}
