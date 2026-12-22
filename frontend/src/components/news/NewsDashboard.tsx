"use client";

import { useSearchParams } from "next/navigation";
import { useMemo, useRef, useState } from "react";

import { getNewsClient } from "../../api/news";
import { FIXTURE_NOTICE } from "../../lib/newsFixtures";
import {
  COOLDOWN_MESSAGE,
  IDLE_VIEW,
  MAX_FETCH_RESULTS,
  NewsListError,
  parseScenario,
  toNewsApiError,
  viewFromError,
  viewFromResult,
  type CooldownNotice,
  type NewsFetchResponse,
  type NewsView,
} from "../../lib/newsModel";
import { DEFAULT_TARGET_A, findTarget } from "../../lib/targets";
import ArticleCard from "./ArticleCard";
import NewsControls from "./NewsControls";
import NewsNotices from "./NewsNotices";
import {
  NewsCooldown,
  NewsCooldownNotice,
  NewsEmpty,
  NewsError,
  NewsIdle,
  NewsListFailed,
  NewsLoading,
  NewsQuota,
} from "./NewsStates";
import NewsSummaryPanel from "./NewsSummaryPanel";

/* =============================================================
   NEWS DASHBOARD (client)
   -------------------------------------------------------------
   ?target=KCR selects the initial leader or party (canonical
   names only). While the backend is not connected the data is a
   local fixture; ?demo=empty|error|quota|network|cooldown|
   unavailable|malformed|partial|cooldown_stored previews the
   other states. Uses useSearchParams(), so the page wraps this
   component in <Suspense> (required for the production build).
============================================================= */

export default function NewsDashboard() {
  const params = useSearchParams();
  const initialTarget = findTarget(params.get("target"))?.name ?? DEFAULT_TARGET_A;
  const scenario = parseScenario(params.get("demo"));
  const client = useMemo(() => getNewsClient(scenario), [scenario]);

  const [target, setTarget] = useState(initialTarget);
  const [view, setView] = useState<NewsView>(IDLE_VIEW);
  const requestId = useRef(0);

  const fetchNews = async (forTarget: string = target) => {
    const id = ++requestId.current;
    setView({ kind: "loading", target: forTarget });
    try {
      const result = await client.fetchAndList({ target: forTarget, max_results: MAX_FETCH_RESULTS, language: "en" });
      if (id === requestId.current) {
        setView(viewFromResult(forTarget, result));
      }
    } catch (error) {
      if (id === requestId.current) {
        setView(viewFromError(forTarget, error));
      }
    }
  };

  // List only (GET /news/articles): never repeats the fetch, so no new cooldown.
  const reloadList = async (forTarget: string, fetch: NewsFetchResponse | null, cooldown: CooldownNotice | null) => {
    const id = ++requestId.current;
    setView({ kind: "loading", target: forTarget });
    try {
      const page = await client.listArticles(forTarget);
      if (id === requestId.current) {
        setView(viewFromResult(forTarget, { fetch, page, cooldown }));
      }
    } catch (error) {
      if (id === requestId.current) {
        setView(viewFromError(forTarget, new NewsListError(toNewsApiError(error), fetch, cooldown)));
      }
    }
  };

  const changeTarget = (next: string) => {
    setTarget(next);
    requestId.current += 1; // results for the previous target are ignored
    setView(IDLE_VIEW);
  };

  const shownTarget = view.kind === "idle" ? target : view.target;

  return (
    <div className="space-y-6">
      <NewsControls target={target} onTargetChange={changeTarget} onFetch={() => fetchNews()} busy={view.kind === "loading"} />

      <NewsNotices fixtureNotice={client.mode === "fixture" ? FIXTURE_NOTICE : null} />

      <section aria-labelledby="news-results-title" className="space-y-6">
        <h2 id="news-results-title" className="sr-only">
          News results for {shownTarget}
        </h2>

        {view.kind === "idle" && <NewsIdle target={target} />}
        {view.kind === "loading" && <NewsLoading target={view.target} />}
        {view.kind === "empty" && <NewsEmpty target={view.target} />}
        {view.kind === "error" && (
          <NewsError title={view.title} message={view.message} onRetry={() => fetchNews(view.target)} />
        )}
        {view.kind === "quota" && (
          <NewsQuota title={view.title} message={view.message} retryAfterSeconds={view.retryAfterSeconds} />
        )}
        {view.kind === "cooldown" && (
          <NewsCooldown
            message={view.message}
            retryAfterSeconds={view.retryAfterSeconds}
            target={view.target}
            noStoredArticles={view.noStoredArticles}
          />
        )}
        {view.kind === "list_failed" &&
          (view.cooldown ? (
            <NewsCooldown
              message={COOLDOWN_MESSAGE}
              retryAfterSeconds={view.cooldown.retryAfterSeconds}
              target={view.target}
              listError={view.message}
              onReloadList={() => reloadList(view.target, view.fetch, view.cooldown)}
            />
          ) : (
            <NewsListFailed
              target={view.target}
              fetch={view.fetch}
              message={view.message}
              onReloadList={() => reloadList(view.target, view.fetch, view.cooldown)}
            />
          ))}

        {view.kind === "success" && (
          <>
            {view.cooldown && (
              <NewsCooldownNotice target={view.target} retryAfterSeconds={view.cooldown.retryAfterSeconds} />
            )}
            <NewsSummaryPanel summary={view.summary} target={view.target} />
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h3 className="text-lg font-semibold text-[#F8FAFC]">Articles</h3>
              <p className="text-[12px] text-[#64748B]">
                {view.result.page.articles.length} of {view.result.page.total} articles · times in IST
              </p>
            </div>
            <ul className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
              {view.result.page.articles.map((article) => (
                <li key={article.id} className="min-w-0">
                  <ArticleCard article={article} target={view.target} />
                </li>
              ))}
            </ul>
          </>
        )}
      </section>
    </div>
  );
}

export function NewsSkeleton() {
  return (
    <div className="space-y-6" aria-hidden="true">
      <div className="h-28 animate-pulse rounded-[22px] border border-[#263449] bg-[#111B2B]/70 motion-reduce:animate-none" />
      <div className="h-32 animate-pulse rounded-2xl border border-[#263449] bg-[#0B1220]/70 motion-reduce:animate-none" />
    </div>
  );
}
