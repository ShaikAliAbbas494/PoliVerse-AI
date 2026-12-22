import {
  displayHost,
  formatPublishedAt,
  languageLabel,
  notAnalysedReason as describeNotAnalysed,
  safeExternalUrl,
  sentimentIndicator,
  stanceIndicator,
  type NewsArticle,
} from "../../lib/newsModel";
import IndicatorChip from "./Indicator";

/* =============================================================
   ARTICLE CARD
   -------------------------------------------------------------
   Source, headline, publication time (IST) and a link that is
   rendered only for http(s) URLs (anything else, e.g.
   javascript:, is shown as plain text without a link). All text
   is rendered as text, never as HTML.
============================================================= */

export default function ArticleCard({
  article,
  target,
  now,
}: {
  article: NewsArticle;
  target: string;
  now?: Date;
}) {
  const link = safeExternalUrl(article.article_url);
  const host = displayHost(article.source_url) ?? displayHost(article.article_url);
  const published = formatPublishedAt(article.published_at, now);
  const sentiment = sentimentIndicator(article.analysis);
  const stance = stanceIndicator(article.analysis);
  const mentioned = article.analysis?.target_mentioned;
  // Page-owned wording; the stored server text is never rendered (see newsModel.ts).
  const notAnalysedReason = describeNotAnalysed(article);

  return (
    <article className="group flex h-full flex-col rounded-[20px] border border-[#263449] bg-[#111B2B]/90 p-5 shadow-[0_18px_44px_-26px_rgba(0,0,0,0.85)] transition-colors duration-300 hover:border-[#2f3f57]">
      {/* Source + time */}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-[#64748B]">
        <span className="font-semibold uppercase tracking-[0.14em] text-[#94A3B8]">
          {article.source_name || "Unknown source"}
        </span>
        {host && <span aria-label="Source website">{host}</span>}
        <span aria-hidden="true">·</span>
        {published.iso ? (
          <time dateTime={published.iso} title={published.absolute}>
            {published.absolute}
            {published.relative && <span className="ml-1 text-[#475569]">({published.relative})</span>}
          </time>
        ) : (
          <span>{published.absolute}</span>
        )}
      </div>

      {/* Headline */}
      <h3 className="mt-3 text-[17px] font-semibold leading-snug tracking-tight text-[#F8FAFC]">
        {link ? (
          <a
            href={link}
            target="_blank"
            rel="noopener noreferrer nofollow"
            className="rounded-md decoration-emerald-400/50 underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/60"
          >
            {article.title}
            <span className="sr-only"> (opens the original article in a new tab)</span>
          </a>
        ) : (
          <span>{article.title}</span>
        )}
      </h3>

      {article.description && (
        <p className="mt-2 line-clamp-3 text-sm leading-6 text-[#94A3B8]">{article.description}</p>
      )}

      {/* Target + analysis */}
      <div className="mt-auto pt-4">
        <div className="mb-2 flex flex-wrap items-center gap-2 text-[11px]">
          <span
            className={`rounded-full border px-2.5 py-0.5 font-medium ${
              mentioned
                ? "border-emerald-400/25 bg-emerald-400/10 text-emerald-300"
                : "border-[#334155] bg-[#162235] text-[#94A3B8]"
            }`}
          >
            {mentioned ? `Mentions ${target}` : `Does not mention ${target}`}
          </span>
          {article.language && (
            <span className="rounded-full border border-[#334155] px-2.5 py-0.5 text-[#94A3B8]">
              {languageLabel(article.language)}
            </span>
          )}
        </div>

        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <IndicatorChip kind="Article framing · sentiment" indicator={sentiment} scoreLabel="model score" />
          <IndicatorChip kind={`Stance toward ${target}`} indicator={stance} scoreLabel="rule weight" />
        </div>

        {notAnalysedReason && <p className="mt-2 text-[11px] text-[#64748B]">{notAnalysedReason}</p>}

        {!link && (
          <p className="mt-2 text-[11px] text-amber-200/80">Link hidden: the article URL is not a safe web address.</p>
        )}
      </div>
    </article>
  );
}
