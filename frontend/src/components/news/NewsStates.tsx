import { EmptyBlock } from "../../app/compare/components/ui";
import { retryText, type NewsFetchResponse } from "../../lib/newsModel";

/* =============================================================
   NEWS PAGE STATES — idle, loading, empty, error, quota, cooldown,
   list failed (fetch done or cooldown, article list not loaded)
============================================================= */

export function NewsIdle({ target }: { target: string }) {
  return (
    <EmptyBlock>
      Choose a leader or party and press <strong className="text-[#F8FAFC]">Fetch news</strong> to see how
      recent articles frame {target}.
    </EmptyBlock>
  );
}

export function NewsLoading({ target }: { target: string }) {
  return (
    <div role="status" aria-live="polite" aria-busy="true">
      <span className="sr-only">Loading news articles for {target}…</span>
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3" aria-hidden="true">
        {Array.from({ length: 6 }, (_, index) => (
          <div key={index} className="h-56 animate-pulse rounded-[20px] border border-[#263449] bg-[#111B2B]/70 p-5 motion-reduce:animate-none">
            <div className="h-3 w-1/3 rounded bg-[#162235]" />
            <div className="mt-4 h-4 w-5/6 rounded bg-[#162235]" />
            <div className="mt-2 h-4 w-2/3 rounded bg-[#162235]" />
            <div className="mt-6 h-10 rounded-xl bg-[#162235]" />
          </div>
        ))}
      </div>
    </div>
  );
}

export function NewsEmpty({ target }: { target: string }) {
  return (
    <EmptyBlock>
      <span role="status">No articles were found for {target}. Try again later or choose another leader or party.</span>
    </EmptyBlock>
  );
}

export function NewsError({
  title = "News could not be loaded",
  message,
  onRetry,
}: {
  title?: string;
  message: string;
  onRetry: () => void;
}) {
  return (
    <div role="alert" className="rounded-2xl border border-rose-400/25 bg-rose-400/[0.06] px-6 py-6 text-sm text-rose-200">
      <div className="font-semibold text-rose-100">{title}</div>
      <p className="mt-1 text-rose-200/90">{message}</p>
      <button
        type="button"
        onClick={onRetry}
        className="mt-4 rounded-full border border-rose-300/30 px-4 py-2 text-[13px] font-medium text-rose-100 transition hover:bg-rose-400/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-300/60"
      >
        Try again
      </button>
    </div>
  );
}

const RELOAD_BUTTON =
  "mt-4 rounded-full border px-4 py-2 text-[13px] font-medium transition focus-visible:outline-none focus-visible:ring-2";

function ReloadListButton({ onReloadList, tone }: { onReloadList: () => void; tone: "sky" | "rose" }) {
  const colours =
    tone === "sky"
      ? "border-sky-300/30 text-sky-100 hover:bg-sky-400/10 focus-visible:ring-sky-300/60"
      : "border-rose-300/30 text-rose-100 hover:bg-rose-400/10 focus-visible:ring-rose-300/60";
  return (
    <button type="button" onClick={onReloadList} className={`${RELOAD_BUTTON} ${colours}`}>
      Reload article list
    </button>
  );
}

/**
 * 429 cooldown: this target was fetched recently; a new fetch waits.
 * listError: the stored list could not be loaded (offers a list-only reload).
 */
export function NewsCooldown({
  message,
  retryAfterSeconds,
  target,
  noStoredArticles = false,
  listError,
  onReloadList,
}: {
  message: string;
  retryAfterSeconds: number | null;
  target: string;
  noStoredArticles?: boolean;
  listError?: string;
  onReloadList?: () => void;
}) {
  return (
    <div role="alert" className="rounded-2xl border border-sky-400/30 bg-sky-400/[0.07] px-6 py-6 text-sm text-sky-100">
      <div className="font-semibold">Fetched recently</div>
      <p className="mt-1 text-sky-100/90">
        {message} {retryText(retryAfterSeconds)} No request is repeated automatically.
      </p>
      {noStoredArticles && <p className="mt-2 text-sky-100/90">No articles are stored for {target} yet.</p>}
      {listError && (
        <p className="mt-2 text-sky-100/90">
          The stored articles for {target} could not be loaded. {listError}
        </p>
      )}
      {listError && onReloadList && <ReloadListButton onReloadList={onReloadList} tone="sky" />}
    </div>
  );
}

/** Shown above stored articles when the fetch hit the cooldown. */
export function NewsCooldownNotice({ target, retryAfterSeconds }: { target: string; retryAfterSeconds: number | null }) {
  return (
    <div role="status" className="rounded-2xl border border-sky-400/30 bg-sky-400/[0.07] px-5 py-4 text-sm text-sky-100">
      <span className="font-semibold">Showing stored articles.</span> News for {target} was fetched recently, so no
      new fetch was made. {retryText(retryAfterSeconds)}
    </div>
  );
}

/** POST /news/fetch completed, GET /news/articles failed: articles may be stored. */
export function NewsListFailed({
  target,
  fetch,
  message,
  onReloadList,
}: {
  target: string;
  fetch: NewsFetchResponse | null;
  message: string;
  onReloadList: () => void;
}) {
  return (
    <div role="alert" className="rounded-2xl border border-rose-400/25 bg-rose-400/[0.06] px-6 py-6 text-sm text-rose-200">
      <div className="font-semibold text-rose-100">News fetched, but the article list could not be loaded</div>
      <p className="mt-1 text-rose-200/90">
        The fetch for {target} completed
        {fetch && ` (${fetch.received} received, ${fetch.created} new, ${fetch.updated} updated)`}, so articles may
        already be stored. {message}
      </p>
      <p className="mt-1 text-rose-200/90">Reloading the list does not fetch news again.</p>
      <ReloadListButton onReloadList={onReloadList} tone="rose" />
    </div>
  );
}

export function NewsQuota({
  title = "News quota reached",
  message,
  retryAfterSeconds,
}: {
  title?: string;
  message: string;
  retryAfterSeconds: number | null;
}) {
  return (
    <div role="alert" className="rounded-2xl border border-amber-400/30 bg-amber-400/[0.07] px-6 py-6 text-sm text-amber-100">
      <div className="font-semibold">{title}</div>
      <p className="mt-1 text-amber-100/90">
        {message} {retryText(retryAfterSeconds)} Articles already stored remain available once the backend is
        connected; no request is repeated automatically.
      </p>
    </div>
  );
}
