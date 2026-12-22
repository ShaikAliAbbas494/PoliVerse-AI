// Unit tests for the News page (src/lib/newsModel.ts, src/lib/newsFixtures.ts)
// plus source checks on the News components and navigation.
// Run: npm test   (Node's built-in test runner; no extra packages, no network)

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import {
  ENGLISH_ONLY_TEXT,
  FIXTURE_SCENARIOS,
  IDLE_VIEW,
  MAX_FETCH_RESULTS,
  NEWS_SCOPE_TEXT,
  NewsApiError,
  NewsListError,
  STANCE_SCORE_TEXT,
  MAX_RETRY_AFTER_SECONDS,
  createFixtureNewsClient,
  createLiveNewsClient,
  displayHost,
  errorFromResponse,
  formatPublishedAt,
  isAnalysed,
  languageLabel,
  parseArticlesPage,
  parseFetchResponse,
  parseRetryAfter,
  parseScenario,
  retryText,
  safeErrorMessage,
  sameTarget,
  safeExternalUrl,
  sentimentIndicator,
  share,
  stanceIndicator,
  summarizeArticles,
  toNewsApiError,
  viewFromError,
  viewFromResult,
  NEWS_FETCH_TIMEOUT_MS,
  NEWS_LIST_TIMEOUT_MS,
  RATE_LIMIT_MESSAGE_PREFIXES,
  notAnalysedReason,
  rateLimitSource,
} from "../src/lib/newsModel.ts";
import { FIXTURE_NOTICE, makeFixtureArticles } from "../src/lib/newsFixtures.ts";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (path) => readFileSync(join(ROOT, path), "utf8");
const NOW = new Date("2026-12-11T12:00:00Z");

function analysis(overrides = {}) {
  return {
    target: "kcr",
    target_mentioned: true,
    sentiment: "Positive",
    sentiment_confidence: 0.8,
    stance: "Support",
    stance_rule_score: 0.85,
    analyzed_at: NOW.toISOString(),
    ...overrides,
  };
}

function article(id, analysisOverrides = {}, overrides = {}) {
  return {
    id,
    provider: "gnews",
    title: `t${id}`,
    article_url: `https://example.com/${id}`,
    fetched_at: NOW.toISOString(),
    language: "en",
    analysis: analysisOverrides === null ? null : analysis(analysisOverrides),
    ...overrides,
  };
}

function result(articles) {
  return {
    fetch: { target: "KCR", provider: "gnews", received: articles.length, rejected: 0, created: 0, updated: 0,
             analyzed: 0, not_analyzed: 0, scope: NEWS_SCOPE_TEXT },
    page: { target: "KCR", page: 1, page_size: 20, total: articles.length, articles },
  };
}

/* ---------------- links ---------------- */

test("only http(s) article links are rendered", () => {
  assert.equal(safeExternalUrl("https://example.com/a?b=1"), "https://example.com/a?b=1");
  assert.equal(safeExternalUrl(" http://example.com "), "http://example.com/");
  for (const bad of [
    "javascript:alert(1)", "JAVASCRIPT:alert(1)", "data:text/html,x", "vbscript:x", "file:///c:/x",
    "ftp://example.com", "//example.com", "/relative", "", "   ", null, undefined, 42,
    "https://user:pw@example.com/", "https://exa mple.com", "https://example.com/\nx", "mailto:a@b.c",
  ]) {
    assert.equal(safeExternalUrl(bad), null, String(bad));
  }
});

test("display host strips www and refuses unsafe URLs", () => {
  assert.equal(displayHost("https://www.Example.com/news"), "example.com");
  assert.equal(displayHost("javascript:alert(1)"), null);
});

/* ---------------- dates ---------------- */

test("publication time is shown in IST with a relative label", () => {
  const label = formatPublishedAt("2026-12-11T08:30:00Z", NOW);
  assert.match(label.absolute, /11 Dec 2026/);
  assert.match(label.absolute, /2:00\s?pm IST/i);
  assert.equal(label.relative, "3 h ago");
  assert.equal(label.iso, "2026-12-11T08:30:00.000Z");
  assert.equal(formatPublishedAt("2026-12-11T11:59:30Z", NOW).relative, "just now");
  assert.equal(formatPublishedAt("2026-12-09T12:00:00+00:00", NOW).relative, "2 days ago");
});

test("unknown, invalid, naive or future times are never guessed", () => {
  for (const value of [null, undefined, "", "yesterday", "2026-12-11T08:30:00"]) {
    const label = formatPublishedAt(value, NOW);
    assert.deepEqual(label, { absolute: "Date unknown", relative: null, iso: null }, String(value));
  }
  assert.equal(formatPublishedAt("2026-12-12T08:30:00Z", NOW).relative, null);
});

/* ---------------- indicators ---------------- */

test("indicators show labels and raw scores, never percentages", () => {
  const s = sentimentIndicator(analysis({ sentiment: "Negative", sentiment_confidence: 0.834 }));
  assert.deepEqual(s, { label: "Negative", tone: "negative", score: "0.83", analysed: true });
  const t = stanceIndicator(analysis({ stance: "No Political Stance", stance_rule_score: 0.6 }));
  assert.deepEqual(t, { label: "No Political Stance", tone: "nostance", score: "0.60", analysed: true });
  assert.ok(!JSON.stringify([s, t]).includes("%"));
});

test("missing or unknown analysis is 'Not analysed' with no score", () => {
  for (const value of [null, undefined, analysis({ sentiment: null, sentiment_confidence: null }),
                       analysis({ sentiment: "Happy" })]) {
    assert.deepEqual(sentimentIndicator(value), { label: "Not analysed", tone: "muted", score: null, analysed: false });
  }
  assert.equal(stanceIndicator(analysis({ stance: null })).analysed, false);
  assert.equal(sentimentIndicator(analysis({ sentiment_confidence: 7 })).score, null);
  assert.equal(stanceIndicator(analysis({ stance_rule_score: -1 })).score, null);
});

test("language labels", () => {
  assert.equal(languageLabel("te"), "Telugu");
  assert.equal(languageLabel("EN"), "English");
  assert.equal(languageLabel("fr"), "FR");
  assert.equal(languageLabel(null), "Unknown language");
});

/* ---------------- summary ---------------- */

test("summary counts articles; only analysed mentioning articles get labels", () => {
  const articles = [
    article(1, { sentiment: "Positive", stance: "Support" }),
    article(2, { sentiment: "Negative", stance: "Oppose" }),
    article(3, { sentiment: "Neutral", stance: "Neutral", target_mentioned: false }),  // not mentioning
    article(4, { sentiment: null, sentiment_confidence: null, stance: null, stance_rule_score: null }, { language: "te" }),
    article(5, null),                                                                    // no analysis row
  ];
  const summary = summarizeArticles(articles);
  assert.equal(summary.articles, 5);
  assert.equal(summary.mentioning, 3);
  assert.equal(summary.analysedMentioning, 2);
  assert.equal(summary.notAnalysed, 2);
  assert.deepEqual(summary.sentiment, { Positive: 1, Neutral: 0, Negative: 1 });
  assert.deepEqual(summary.stance, { Support: 1, Oppose: 1, Neutral: 0, Uncertain: 0, "No Political Stance": 0 });
  assert.equal(isAnalysed(articles[3]), false);
});

test("share is a whole percentage and 0 for an empty base", () => {
  assert.equal(share(1, 3), 33);
  assert.equal(share(2, 3), 67);
  assert.equal(share(0, 0), 0);
});

/* ---------------- page states ---------------- */

test("results become success or empty views", () => {
  assert.equal(IDLE_VIEW.kind, "idle");
  const success = viewFromResult("KCR", result([article(1)]));
  assert.equal(success.kind, "success");
  assert.equal(success.summary.articles, 1);
  assert.equal(viewFromResult("KCR", result([])).kind, "empty");
});

test("rate limits become the quota view; other errors the error view", () => {
  const quota = viewFromError("KCR", new NewsApiError("rate_limited", "x", 300));
  assert.equal(quota.kind, "quota");
  assert.equal(quota.retryAfterSeconds, 300);
  for (const kind of ["provider_unavailable", "provider_auth", "invalid_provider_response",
                      "not_configured", "network", "invalid_request", "fetch_not_allowed"]) {
    const view = viewFromError("KCR", new NewsApiError(kind, "raw https://gnews.io/?apikey=SECRET"));
    assert.equal(view.kind, "error");
    assert.equal(view.errorKind, kind);
    assert.ok(!view.message.includes("SECRET") && !view.message.includes("http"));
  }
  const unknown = viewFromError("KCR", new Error("boom https://x?apikey=SECRET"));
  assert.equal(unknown.kind, "error");
  assert.ok(!unknown.message.includes("SECRET"));
});

test("retry text", () => {
  assert.equal(retryText(null), "Try again later.");
  assert.equal(retryText(0), "Try again later.");
  assert.equal(retryText(30), "Try again in about 30 seconds.");
  assert.equal(retryText(300), "Try again in about 5 minutes.");
  assert.equal(retryText(3600 * 6), "Try again in about 6 hours.");
});

/* ---------------- HTTP error mapping (live client) ---------------- */

test("backend error bodies map to safe errors", () => {
  const quota = errorFromResponse(429, { error: "rate_limited", message: "Daily quota", retry_after_seconds: 120 });
  assert.equal(quota.kind, "rate_limited");
  assert.equal(quota.retryAfterSeconds, 120);
  assert.equal(errorFromResponse(429, "<html>").kind, "rate_limited");
  assert.equal(errorFromResponse(undefined, null).kind, "network");
  assert.equal(errorFromResponse(500, null).kind, "server_error");
  assert.equal(errorFromResponse(400, { error: "made_up", message: "x" }).kind, "invalid_request");
  assert.equal(errorFromResponse(500, { error: "made_up", message: "x" }).kind, "server_error");
  const leaky = errorFromResponse(502, { error: "provider_unavailable", message: "GET https://gnews.io?apikey=SECRET" });
  assert.equal(leaky.message, "The news service reported an error.");
  assert.equal(safeErrorMessage("api_key=abc"), "The news service reported an error.");
  assert.equal(safeErrorMessage("x".repeat(500)).length, 300);
});

/* ---------------- backend error scenarios (live client, fake transport) ---------------- */

const LEAK = "Traceback psycopg.OperationalError at postgresql://user:pw@db/x GET https://gnews.io/?apikey=SECRET";
const fetchOk = { target: "KCR", provider: "gnews", received: 1, rejected: 0, created: 1, updated: 0,
                  analyzed: 1, not_analyzed: 0, scope: NEWS_SCOPE_TEXT };
const articleOk = (id) => ({ id, title: `Story ${id}`, description: null, article_url: `https://example.com/${id}`,
                             source_name: "Desk", source_url: null, language: "en", published_at: null,
                             fetched_at: "2026-12-11T10:00:00Z",
                             analysis: { target: "kcr", target_mentioned: true, sentiment: "neutral" } });
const pageOk = { target: "KCR", page: 1, page_size: 20, total: 1, articles: [articleOk(1)] };

/** Fake transport recording every call; axios-style rejections for HTTP errors. */
function fakeHttp({ post, get }) {
  const calls = [];
  const queues = { post: Array.isArray(post) ? [...post] : null, get: Array.isArray(get) ? [...get] : null };
  const next = (name, spec) => (queues[name] ? queues[name].shift() : spec);
  const answer = (spec) => {
    if (spec instanceof Error || (spec && spec.reject)) {
      return Promise.reject(spec.reject ?? spec);
    }
    return Promise.resolve({ status: 200, data: spec, headers: {} });
  };
  return {
    calls,
    post: (url, body) => { calls.push(["POST", url, body]); return answer(next("post", post)); },
    get: (url, params) => { calls.push(["GET", url, params]); return answer(next("get", get)); },
  };
}
const httpError = (status, data, headers = {}) =>
  ({ reject: Object.assign(new Error(`Request failed with status code ${status}`),
                           { isAxiosError: true, response: { status, data, headers } }) });

async function liveView(post, get = pageOk) {
  const http = fakeHttp({ post, get });
  try {
    return { view: viewFromResult("KCR", await createLiveNewsClient(http).fetchAndList({ target: "KCR" })), http };
  } catch (error) {
    assert.ok(error instanceof NewsApiError, "every failure is a NewsApiError");
    return { view: viewFromError("KCR", error), http, error };
  }
}
const pageEmpty = { ...pageOk, total: 0, articles: [] };

function assertNoLeak(view) {
  const shown = JSON.stringify(view);
  for (const fragment of ["SECRET", "gnews.io", "postgresql://", "Traceback", "psycopg", "http"]) {
    assert.ok(!shown.includes(fragment), `view leaks ${fragment}: ${shown}`);
  }
}

test("429 cooldown: clear wait from the body, then from Retry-After, else 'later'", async () => {
  const body = { error: "cooldown", message: LEAK, retry_after_seconds: 540 };
  const { view } = await liveView(httpError(429, body, { "retry-after": "999" }), pageEmpty);
  assert.equal(view.kind, "cooldown");
  assert.equal(view.noStoredArticles, true);
  assert.equal(view.retryAfterSeconds, 540);               // body wins over the header
  assert.match(view.message, /fetched recently/);
  assert.equal(retryText(view.retryAfterSeconds), "Try again in about 9 minutes.");
  assertNoLeak(view);

  const header = await liveView(httpError(429, { error: "cooldown", message: "x", retry_after_seconds: null },
                                          { "retry-after": "120" }), pageEmpty);
  assert.equal(header.view.kind, "cooldown");
  assert.equal(header.view.retryAfterSeconds, 120);

  const missing = await liveView(httpError(429, { error: "cooldown", message: "x" }, {}), pageEmpty);
  assert.equal(missing.view.kind, "cooldown");
  assert.equal(missing.view.retryAfterSeconds, null);
  assert.equal(retryText(missing.view.retryAfterSeconds), "Try again later.");

  const noHeaders = await liveView({ reject: { isAxiosError: true, response: { status: 429, data: { error: "cooldown" } } } },
                                  pageEmpty);
  assert.equal(noHeaders.view.retryAfterSeconds, null);
});

test("429 provider quota and 429 with an unreadable body stay the quota view", async () => {
  const quota = await liveView(httpError(429, { error: "rate_limited", message: LEAK, retry_after_seconds: 3600 }));
  assert.equal(quota.view.kind, "quota");
  assert.equal(quota.view.retryAfterSeconds, 3600);
  assertNoLeak(quota.view);
  const html = await liveView(httpError(429, "<html>Too Many Requests</html>", { "Retry-After": "30" }));
  assert.equal(html.view.kind, "quota");
  assert.equal(html.view.retryAfterSeconds, 30);
  const bare = await liveView(httpError(429, null));
  assert.equal(bare.view.kind, "quota");
  assert.equal(bare.view.retryAfterSeconds, null);
});

test("Retry-After values are always bounded and safe", () => {
  assert.equal(parseRetryAfter(120), 120);
  assert.equal(parseRetryAfter("45"), 45);
  assert.equal(parseRetryAfter(" 7.5 "), 7.5);
  assert.equal(parseRetryAfter(0), 0);
  assert.equal(parseRetryAfter(1e308), MAX_RETRY_AFTER_SECONDS);
  assert.equal(parseRetryAfter("99999999"), MAX_RETRY_AFTER_SECONDS);
  for (const bad of [undefined, null, "", "soon", "-5", -5, NaN, Infinity, -Infinity,
                     "Wed, 21 Oct 2026 07:28:00 GMT", "1e3", {}, [], true]) {
    assert.equal(parseRetryAfter(bad), null, String(bad));
  }
  const capped = errorFromResponse(429, { error: "cooldown", retry_after_seconds: 1e308 });
  assert.equal(capped.retryAfterSeconds, MAX_RETRY_AFTER_SECONDS);
  assert.equal(retryText(capped.retryAfterSeconds), "Try again in about 24 hours.");
  const negative = errorFromResponse(429, { error: "cooldown", retry_after_seconds: -1 }, "Wed, 21 Oct 2026 07:28:00 GMT");
  assert.equal(negative.retryAfterSeconds, null);
  // a view built from a hand-made error is bounded too
  assert.equal(viewFromError("KCR", new NewsApiError("cooldown", "x", Infinity)).retryAfterSeconds, null);
});

test("503 storage unavailable: temporary-unavailability message, no internals", async () => {
  for (const data of [{ error: "news_storage_unavailable", message: LEAK }, "<html>Service Unavailable</html>", null, ""]) {
    const { view } = await liveView(httpError(503, data));
    assert.equal(view.kind, "error", JSON.stringify(data));
    assert.equal(view.errorKind, "news_storage_unavailable");
    assert.equal(view.title, "News is temporarily unavailable");
    assert.match(view.message, /temporarily unavailable/);
    assert.match(view.message, /try again later/i);
    assertNoLeak(view);
  }
  const notConfigured = await liveView(httpError(503, { error: "not_configured", message: "GNEWS_API_KEY missing" }));
  assert.equal(notConfigured.view.errorKind, "not_configured");
  assert.ok(!notConfigured.view.message.includes("GNEWS_API_KEY"));
});

test("502 provider failures never expose server or provider details", async () => {
  for (const kind of ["provider_unavailable", "provider_auth", "invalid_provider_response"]) {
    const { view, error } = await liveView(httpError(502, { error: kind, message: LEAK }));
    assert.equal(view.kind, "error");
    assert.equal(view.errorKind, kind);
    assertNoLeak(view);
    assert.equal(error.message, "The news service reported an error.");   // sanitised even for logs
  }
  for (const data of ["<html><pre>Traceback ...</pre></html>", { detail: LEAK }, [], 42]) {
    const { view } = await liveView(httpError(502, data));
    assert.equal(view.errorKind, "server_error");        // a gateway page is not blamed on the provider
    assertNoLeak(view);
  }
});

test("network errors (no response) and non-HTTP failures are handled safely", async () => {
  const offline = await liveView({ reject: Object.assign(new Error("Network Error"), { isAxiosError: true, request: {} }) });
  assert.equal(offline.view.kind, "error");
  assert.equal(offline.view.errorKind, "network");
  assert.equal(offline.view.title, "Backend not reachable");
  const timeout = await liveView({ reject: Object.assign(new Error("timeout of 120000ms exceeded"),
                                                       { isAxiosError: true, code: "ECONNABORTED", request: {} }) });
  assert.equal(timeout.view.errorKind, "timeout");
  assert.equal(timeout.view.title, "Backend did not answer in time");
  assert.match(timeout.view.message, /may still finish on the server/);
  assert.ok(!timeout.view.message.includes("120000"));
  const clarified = await liveView({ reject: Object.assign(new Error("timeout exceeded"),
                                                         { isAxiosError: true, code: "ETIMEDOUT", request: {} }) });
  assert.equal(clarified.view.errorKind, "timeout");
  const thrown = await liveView(new TypeError(`Cannot read properties of undefined ${LEAK}`));
  assert.equal(thrown.view.errorKind, "unexpected_response");
  assertNoLeak(thrown.view);
  for (const odd of [undefined, null, "string failure", 7, { response: "nope" }, { response: { status: "500" } }]) {
    assert.ok(toNewsApiError(odd) instanceof NewsApiError, String(odd));
  }
  assert.equal(viewFromError("KCR", "plain string").kind, "error");
});

test("unexpected HTTP statuses and FastAPI 422 bodies map to safe kinds", async () => {
  const validation = await liveView(httpError(422, { detail: [{ loc: ["body", "target"], msg: LEAK }] }));
  assert.equal(validation.view.errorKind, "invalid_request");
  assertNoLeak(validation.view);
  assert.equal((await liveView(httpError(404, { detail: "Not Found" }))).view.errorKind, "unexpected_response");
  const crash = (await liveView(httpError(500, "Internal Server Error"))).view;
  assert.equal(crash.errorKind, "server_error");
  assert.equal(crash.message, "The PoliVerse backend ran into a problem. Please try again later.");
  assert.ok(!/provider/i.test(crash.message + crash.title));
  for (const status of [Number.NaN, 200.5, "500", null, 42, 700, Infinity]) {
    assert.equal(errorFromResponse(status, null).kind, "unexpected_response", String(status));
  }
  assert.equal(errorFromResponse(undefined, null).kind, "network");            // no response at all
  for (const status of ["502", 503.2, undefined]) {
    const { view } = await liveView({ reject: { isAxiosError: true, response: { status, data: null } } });
    assert.equal(view.errorKind, "unexpected_response", String(status));
  }
});

test("malformed success responses become a safe error, never a half-rendered page", async () => {
  for (const bad of ["<html>", null, [], {}, { ...fetchOk, received: "1" }, { ...fetchOk, created: -1 },
                     { ...fetchOk, scope: undefined }]) {
    const { view, http } = await liveView(bad);
    assert.equal(view.kind, "error", JSON.stringify(bad));
    assert.equal(view.errorKind, "unexpected_response");
    assert.equal(http.calls.length, 1, "articles are not requested after a bad fetch result");
  }
  for (const bad of [null, "<html>", { ...pageOk, articles: "none" }, { ...pageOk, total: -1 },
                     { ...pageOk, target: 5 }, { articles: [] }]) {
    const { view } = await liveView(fetchOk, bad);
    assert.equal(view.kind, "list_failed", JSON.stringify(bad));
    assert.equal(view.errorKind, "unexpected_response", JSON.stringify(bad));
    assert.deepEqual(view.fetch, fetchOk);
  }
  assert.throws(() => parseFetchResponse(undefined), (e) => e.kind === "unexpected_response");
  assert.throws(() => parseArticlesPage(undefined), (e) => e.kind === "unexpected_response");
});

test("malformed articles are dropped and unreadable analysis shows as not analysed", async () => {
  const page = { ...pageOk, total: 6, articles: [
    articleOk(1),
    { ...articleOk(2), title: "   " },
    { ...articleOk(3), article_url: null },
    "junk",
    { ...articleOk(5), source_name: { html: "<b>x</b>" } },
    { ...articleOk(6), analysis: { sentiment: "positive" } },
  ] };
  const { view } = await liveView(fetchOk, page);
  assert.equal(view.kind, "success");
  assert.deepEqual(view.result.page.articles.map((a) => a.id), [1, 6]);
  assert.equal(view.result.page.articles[1].analysis, null);
  assert.equal(isAnalysed(view.result.page.articles[1]), false);
  const empty = await liveView(fetchOk, { ...pageOk, total: 0, articles: [] });
  assert.equal(empty.view.kind, "empty");
});

test("live client talks only to the PoliVerse /news endpoints and caps max_results", async () => {
  const http = fakeHttp({ post: fetchOk, get: pageOk });
  const result = await createLiveNewsClient(http).fetchAndList({ target: "KCR", max_results: 99 });
  assert.equal(result.page.articles.length, 1);
  assert.deepEqual(http.calls.map(([method, url]) => `${method} ${url}`), ["POST /news/fetch", "GET /news/articles"]);
  assert.equal(http.calls[0][2].max_results, MAX_FETCH_RESULTS);
  assert.deepEqual(http.calls[1][2], { target: "KCR", page: 1, page_size: 20 });
});

/* ---------------- stored articles stay reachable (partial failures) ---------------- */

test("POST succeeds, GET fails: fetch result kept, list-failed view, no leak", async () => {
  for (const failure of [httpError(503, { error: "news_storage_unavailable", message: LEAK }),
                         httpError(500, "<pre>Traceback</pre>"),
                         { reject: Object.assign(new Error("Network Error"), { isAxiosError: true, request: {} }) },
                         "<html>"]) {
    const { view, error, http } = await liveView(fetchOk, failure);
    assert.ok(error instanceof NewsListError);
    assert.equal(view.kind, "list_failed");
    assert.deepEqual(view.fetch, fetchOk);             // the completed fetch is not lost
    assert.equal(view.cooldown, null);
    assert.deepEqual(http.calls.map(([m]) => m), ["POST", "GET"]);
    assertNoLeak({ ...view, fetch: null });
  }
});

test("reloading the list after a GET failure never repeats the POST", async () => {
  const http = fakeHttp({ post: fetchOk, get: [httpError(503, { error: "news_storage_unavailable" }), pageOk] });
  const client = createLiveNewsClient(http);
  let failed;
  try {
    await client.fetchAndList({ target: "KCR" });
  } catch (error) {
    failed = viewFromError("KCR", error);
  }
  assert.equal(failed.kind, "list_failed");
  const page = await client.listArticles("KCR");          // what "Reload article list" calls
  const view = viewFromResult("KCR", { fetch: failed.fetch, page, cooldown: failed.cooldown });
  assert.equal(view.kind, "success");
  assert.equal(view.result.page.articles.length, 1);
  assert.deepEqual(http.calls.map(([m, url]) => `${m} ${url}`),
                   ["POST /news/fetch", "GET /news/articles", "GET /news/articles"]);
  // a failing reload stays list_failed and still sends no POST
  const again = fakeHttp({ post: fetchOk, get: httpError(500, null) });
  await assert.rejects(createLiveNewsClient(again).listArticles("KCR"), (e) => e.kind === "server_error");
  assert.deepEqual(again.calls.map(([m]) => m), ["GET"]);
  const dashboard = read(`${NEWS_COMPONENT_DIR}/NewsDashboard.tsx`);
  assert.match(dashboard, /client\.listArticles\(forTarget\)/);
  assert.match(dashboard, /new NewsListError\(toNewsApiError\(error\), fetch, cooldown\)/);
});

test("429 cooldown + stored articles: articles shown with a cooldown notice", async () => {
  const { view, http } = await liveView(httpError(429, { error: "cooldown", message: LEAK, retry_after_seconds: 300 }), pageOk);
  assert.equal(view.kind, "success");
  assert.deepEqual(view.cooldown, { retryAfterSeconds: 300 });
  assert.equal(view.result.fetch, null);
  assert.equal(view.result.page.articles.length, 1);
  assert.deepEqual(http.calls.map(([m]) => m), ["POST", "GET"]);
  const dashboard = read(`${NEWS_COMPONENT_DIR}/NewsDashboard.tsx`);
  assert.match(dashboard, /view\.cooldown && \(\s*<NewsCooldownNotice/);
  // a plain fetch has no cooldown notice
  assert.equal((await liveView(fetchOk, pageOk)).view.cooldown, null);
});

test("429 cooldown + failed GET: cooldown kept, list-only reload offered", async () => {
  const { view, error } = await liveView(httpError(429, { error: "cooldown", retry_after_seconds: 60 }),
                                         httpError(503, { error: "news_storage_unavailable", message: LEAK }));
  assert.ok(error instanceof NewsListError);
  assert.equal(view.kind, "list_failed");
  assert.deepEqual(view.cooldown, { retryAfterSeconds: 60 });
  assert.equal(view.fetch, null);
  assert.equal(view.errorKind, "news_storage_unavailable");
  assertNoLeak(view);
  const states = read(`${NEWS_COMPONENT_DIR}/NewsStates.tsx`);
  assert.match(states, /Reload article list/);
  assert.match(states, /Reloading the list does not fetch news again/);
});

test("429 quota (not cooldown) does not list articles and stays the quota view", async () => {
  const { view, http } = await liveView(httpError(429, { error: "rate_limited", retry_after_seconds: 60 }), pageOk);
  assert.equal(view.kind, "quota");
  assert.deepEqual(http.calls.map(([m]) => m), ["POST"]);
});

test("no stored articles: plain fetch is empty, cooldown says nothing is stored", async () => {
  assert.equal((await liveView(fetchOk, pageEmpty)).view.kind, "empty");
  const cooled = (await liveView(httpError(429, { error: "cooldown" }), pageEmpty)).view;
  assert.equal(cooled.kind, "cooldown");
  assert.equal(cooled.noStoredArticles, true);
  assert.equal(viewFromError("KCR", new NewsApiError("cooldown", "x", 5)).noStoredArticles, false);
});

test("duplicate ids and malformed articles: dropped, and counts match what is shown", async () => {
  const page = { ...pageOk, total: 7, articles: [
    articleOk(1), articleOk(1), { ...articleOk(1), title: "Same id, other title" },
    articleOk(2), { ...articleOk(3), id: 3.5 }, { ...articleOk(4), id: -4 }, null,
  ] };
  const { view } = await liveView(fetchOk, page);
  assert.equal(view.kind, "success");
  assert.deepEqual(view.result.page.articles.map((a) => a.id), [1, 2]);
  assert.equal(view.result.page.articles[0].title, "Story 1");          // first copy wins
  assert.equal(view.result.page.total, 2);                               // 7 - 5 dropped
  assert.equal(view.summary.articles, 2);                                // summary counts shown articles
  // a later page (total larger than this page) keeps the server total minus drops
  const big = parseArticlesPage({ ...pageOk, total: 50, articles: [articleOk(1), articleOk(1)] }, "KCR");
  assert.equal(big.total, 49);
  assert.equal(parseArticlesPage({ ...pageOk, total: 0, articles: [articleOk(1)] }, "KCR").total, 1);
});

test("responses for another target are rejected safely (fetch and list)", async () => {
  const wrongFetch = await liveView({ ...fetchOk, target: "BJP" });
  assert.equal(wrongFetch.view.kind, "error");
  assert.equal(wrongFetch.view.errorKind, "unexpected_response");
  assert.equal(wrongFetch.http.calls.length, 1);
  const wrongList = await liveView(fetchOk, { ...pageOk, target: "Congress" });
  assert.equal(wrongList.view.kind, "list_failed");
  assert.equal(wrongList.view.errorKind, "unexpected_response");
  const wrongCooldownList = await liveView(httpError(429, { error: "cooldown" }), { ...pageOk, target: "BRS" });
  assert.equal(wrongCooldownList.view.kind, "list_failed");
  assert.ok(wrongCooldownList.view.cooldown);
  // the backend answers with its lowercase key: that is the same target
  const keyed = await liveView({ ...fetchOk, target: "kcr" }, { ...pageOk, target: " kcr " });
  assert.equal(keyed.view.kind, "success");
  assert.ok(sameTarget("Revanth Reddy", "revanth  reddy"));
  assert.ok(!sameTarget("", ""));
  assert.ok(!sameTarget(null, "KCR"));
  assert.throws(() => parseFetchResponse({ ...fetchOk, target: "BJP" }, "KCR"), (e) => e.kind === "unexpected_response");
});

test("server messages with URLs, database URLs, passwords or traces are redacted", () => {
  const redacted = "The news service reported an error.";
  for (const message of [
    "connect failed: postgresql+psycopg://poliverse:pw@localhost:5432/poliverse_ai",
    "could not connect to postgres://db/x",
    "ftp://files.example/x", "file:///etc/passwd", "redis://cache:6379/0",
    "login admin:hunter2@db.internal failed", "password authentication failed for user x",
    "PASSWD wrong", "pwd=abc", "Bearer abc.def", "token expired", "client secret missing",
    "GNEWS_API_KEY=abc", "apikey=abc", "Traceback (most recent call last)", "bad DSN", "invalid credentials",
  ]) {
    assert.equal(safeErrorMessage(message), redacted, message);
    const error = errorFromResponse(502, { error: "provider_unavailable", message });
    assert.equal(error.message, redacted, message);
    assertNoLeak(viewFromError("KCR", error));
  }
  assert.equal(safeErrorMessage("Daily quota reached."), "Daily quota reached.");
  assert.equal(safeErrorMessage("Try again at 10:30."), "Try again at 10:30.");   // a colon alone is fine
});

/* ---------------- fixture client ---------------- */

test("fixture client returns local sample data with no delay in tests", async () => {
  const client = createFixtureNewsClient(makeFixtureArticles, { delayMs: 0, now: () => NOW });
  assert.equal(client.mode, "fixture");
  const data = await client.fetchAndList({ target: "KCR" });
  assert.equal(data.page.articles.length, 6);
  assert.equal(data.fetch.received, 6);
  assert.equal(data.fetch.not_analyzed, 1);            // the Telugu sample
  assert.equal(data.fetch.analyzed, 5);
  const limited = await client.fetchAndList({ target: "KCR", max_results: 2 });
  assert.equal(limited.page.articles.length, 2);
  const capped = await client.fetchAndList({ target: "KCR", max_results: 99 });
  assert.ok(capped.page.articles.length <= MAX_FETCH_RESULTS);
});

test("fixture scenarios produce every page state", async () => {
  const run = async (scenario) => {
    const client = createFixtureNewsClient(makeFixtureArticles, { scenario, delayMs: 0, now: () => NOW });
    try {
      return viewFromResult("KCR", await client.fetchAndList({ target: "KCR" })).kind;
    } catch (error) {
      return viewFromError("KCR", error).kind;
    }
  };
  assert.deepEqual(await Promise.all(FIXTURE_SCENARIOS.map(run)),
                   ["success", "empty", "error", "quota", "error", "cooldown", "error", "error",
                    "list_failed", "success"]);
  assert.equal(parseScenario("quota"), "quota");
  assert.equal(parseScenario("<script>"), "default");
  assert.equal(parseScenario(null), "default");
});

test("fixture partial and cooldown_stored scenarios mirror the live behaviour", async () => {
  const partial = createFixtureNewsClient(makeFixtureArticles, { scenario: "partial", delayMs: 0, now: () => NOW });
  const failed = await partial.fetchAndList({ target: "KCR" }).catch((error) => viewFromError("KCR", error));
  assert.equal(failed.kind, "list_failed");
  assert.equal(failed.fetch.received, 6);
  const page = await partial.listArticles("KCR");
  assert.equal(viewFromResult("KCR", { fetch: failed.fetch, page, cooldown: null }).kind, "success");
  const stored = createFixtureNewsClient(makeFixtureArticles, { scenario: "cooldown_stored", delayMs: 0, now: () => NOW });
  const view = viewFromResult("KCR", await stored.fetchAndList({ target: "KCR" }));
  assert.equal(view.kind, "success");
  assert.deepEqual(view.cooldown, { retryAfterSeconds: 600 });
  await assert.rejects(stored.listArticles(" "), (e) => e.kind === "invalid_request");
  const empty = createFixtureNewsClient(makeFixtureArticles, { scenario: "empty", delayMs: 0 });
  assert.equal((await empty.listArticles("KCR")).articles.length, 0);
});

test("fixture client refuses an empty target", async () => {
  const client = createFixtureNewsClient(makeFixtureArticles, { delayMs: 0 });
  await assert.rejects(client.fetchAndList({ target: "  " }), (error) => error.kind === "invalid_request");
});

test("fixture articles are clearly fictional and safe", () => {
  const articles = makeFixtureArticles("Revanth Reddy", NOW);
  for (const item of articles) {
    assert.ok(item.title.startsWith("[Sample]"), item.title);
    assert.equal(new URL(item.article_url).hostname, "example.com");
    assert.equal(item.source_name, "Sample News Desk");
    assert.equal(safeExternalUrl(item.article_url), item.article_url);
    assert.ok(!("content" in item));
  }
  assert.match(FIXTURE_NOTICE, /not real news/);
  assert.ok(articles.some((item) => item.published_at === null));          // unknown date case
  assert.ok(articles.some((item) => item.language === "te" && !isAnalysed(item)));
  assert.ok(articles.some((item) => item.analysis && !item.analysis.target_mentioned));
  assert.equal(articles[0].analysis.target, "revanth reddy");
});

/* ---------------- wording ---------------- */

test("notices say article framing is not public opinion, English only, rule weight not probability", () => {
  assert.match(NEWS_SCOPE_TEXT, /not public opinion/);
  assert.match(NEWS_SCOPE_TEXT, /never added to YouTube comment counts/);
  assert.match(ENGLISH_ONLY_TEXT, /Only English articles are analysed/);
  assert.match(STANCE_SCORE_TEXT, /not a probability/);
});

/* ---------------- source checks (components, API client, navigation) ---------------- */

const NEWS_COMPONENT_DIR = "src/components/news";
const newsSources = [
  "src/app/news/page.tsx",
  "src/api/news.ts",
  ...readdirSync(join(ROOT, NEWS_COMPONENT_DIR)).map((name) => `${NEWS_COMPONENT_DIR}/${name}`),
];

test("news UI renders text only and opens links safely", () => {
  for (const path of newsSources) {
    const source = read(path);
    assert.ok(!source.includes("dangerouslySetInnerHTML"), path);
    assert.ok(!/NEXT_PUBLIC_|GNEWS_API_KEY|apikey/i.test(source), path);
  }
  const card = read(`${NEWS_COMPONENT_DIR}/ArticleCard.tsx`);
  assert.match(card, /safeExternalUrl\(article\.article_url\)/);
  assert.match(card, /rel="noopener noreferrer nofollow"/);
});

test("no live requests: the fixture client is used and GNews is never called from the browser", () => {
  const client = read("src/api/news.ts");
  assert.match(client, /export const NEWS_LIVE_API = false;/);
  assert.ok(!client.includes("gnews.io"));
  const dashboard = read(`${NEWS_COMPONENT_DIR}/NewsDashboard.tsx`);
  assert.match(dashboard, /getNewsClient\(/);
  assert.ok(!dashboard.includes("createHttpNewsClient"));
  assert.match(client, /createLiveNewsClient\(/);           // the tested mapping is the one wired in
  assert.ok(!client.includes("axios.isAxiosError"));
});

test("page wraps the search-param dashboard in Suspense and exports metadata", () => {
  const page = read("src/app/news/page.tsx");
  assert.match(page, /export const metadata/);
  assert.match(page, /<Suspense fallback=\{<NewsSkeleton \/>\}>\s*<NewsDashboard \/>/);
  assert.match(page, /<CompareNav active="\/news" \/>/);
  assert.ok(!page.includes('"use client"'));
});

test("every state has a component and is rendered by the dashboard", () => {
  const dashboard = read(`${NEWS_COMPONENT_DIR}/NewsDashboard.tsx`);
  for (const kind of ["idle", "loading", "empty", "error", "quota", "cooldown", "list_failed", "success"]) {
    assert.match(dashboard, new RegExp(`view\\.kind === "${kind}"`), kind);
  }
  const states = read(`${NEWS_COMPONENT_DIR}/NewsStates.tsx`);
  assert.match(states, /role="status"/);
  assert.match(states, /role="alert"/);
  assert.match(states, /aria-busy="true"/);
});

test("navigation adds News and keeps every existing destination", () => {
  const compareNav = read("src/app/compare/components/CompareNav.tsx");
  for (const href of ['"/"', '"/#analytics"', '"/#insights"', '"/compare"', '"/news"']) {
    assert.ok(compareNav.includes(`href: ${href}`), href);
  }
  assert.match(compareNav, /active = "\/compare"/);          // /compare keeps Compare active
  const navbar = read("src/app/components/Navbar.tsx");
  assert.equal((navbar.match(/href="\/compare"/g) ?? []).length, 2);
  assert.equal((navbar.match(/href="\/news"/g) ?? []).length, 2);  // desktop + mobile
  for (const section of ['target: "home"', 'target: "analytics"', 'target: "insights"']) {
    assert.ok(navbar.includes(section), section);
  }
});

test("a fetch refused as not local (403 fetch_not_allowed) gets its own message, never 'unexpected'", () => {
  const error = errorFromResponse(403, {
    error: "fetch_not_allowed",
    message: "News can be fetched only from the computer running the PoliVerse backend.",
    retry_after_seconds: null,
  });
  assert.equal(error.kind, "fetch_not_allowed");
  assert.equal(error.retryAfterSeconds, null);
  const view = viewFromError("KCR", error);
  assert.equal(view.kind, "error");
  assert.match(view.message, /only on the computer running the PoliVerse backend/);
  // a bare 403 without a readable body stays "unexpected_response"
  assert.equal(errorFromResponse(403, "<html>Forbidden</html>").kind, "unexpected_response");
});

test("the three backend 429 rate limits get distinct titles and wording", async () => {
  const backend = read("../backend/app/services/news_service.py");
  // the prefixes the page relies on are the backend's real, fixed messages
  for (const prefix of Object.values(RATE_LIMIT_MESSAGE_PREFIXES)) {
    assert.ok(backend.includes(prefix), prefix);
  }
  const cases = [
    ["The news provider's daily quota is used up. It resets at 00:00 UTC.", "provider_quota", "News provider quota used up", /provider's daily request quota/],
    ["This server's daily news request budget is used up. It resets at 00:00 UTC.", "server_budget", "Daily fetch limit reached", /local safeguard/],
    ["The news provider's request-rate limit was reached. Try again shortly.", "provider_rate", "News provider busy", /too many requests right now/],
    [LEAK, "unknown", "News quota reached", /The news quota has been reached/],
  ];
  const titles = new Set();
  for (const [message, limit, title, wording] of cases) {
    assert.equal(rateLimitSource(message), limit);
    const { view } = await liveView(httpError(429, { error: "rate_limited", message, retry_after_seconds: 600 }), pageOk);
    assert.equal(view.kind, "quota");
    assert.equal(view.limit, limit);
    assert.equal(view.title, title);
    assert.match(view.message, wording);
    assert.equal(view.retryAfterSeconds, 600);
    assertNoLeak(view);
    titles.add(view.title);
  }
  assert.equal(titles.size, 4);
  // a quota/budget message is never shown as the server's own text, and a bare 429 stays "unknown"
  assert.equal(errorFromResponse(429, "<html>").limit, "unknown");
  assert.equal(rateLimitSource(undefined), "unknown");
  assert.equal(new NewsApiError("cooldown", "x", 5, "server_budget").limit, null);
  // the page component shows the view's title
  const dashboard = read("src/components/news/NewsDashboard.tsx");
  assert.match(dashboard, /<NewsQuota title=\{view\.title\}/);
});

test("News requests have bounded per-request timeouts; the shared axios instance has none", () => {
  assert.ok(Number.isFinite(NEWS_FETCH_TIMEOUT_MS) && Number.isFinite(NEWS_LIST_TIMEOUT_MS));
  // longer than the backend's worst case for one fetch (3 x 15 s + 2 x 10 s = 65 s) plus analysis
  assert.ok(NEWS_FETCH_TIMEOUT_MS >= 90_000 && NEWS_FETCH_TIMEOUT_MS <= 300_000);
  assert.ok(NEWS_LIST_TIMEOUT_MS >= 10_000 && NEWS_LIST_TIMEOUT_MS <= NEWS_FETCH_TIMEOUT_MS);
  const client = read("src/api/news.ts");
  assert.match(client, /api\.post\(url, body, \{ timeout: NEWS_FETCH_TIMEOUT_MS \}\)/);
  assert.match(client, /api\.get\(url, \{ params, timeout: NEWS_LIST_TIMEOUT_MS \}\)/);
  assert.ok(!read("src/api/backend.ts").includes("timeout"), "YouTube requests must keep no client timeout");
});

test("not-analysed articles show a page-owned reason, including the script safeguard", () => {
  const notAnalysed = (reason, language = "en") =>
    article(1, { sentiment: null, stance: null, sentiment_confidence: null, stance_rule_score: null,
                 stance_reason: reason }, { language });
  const telugu = notAnalysed("Not analyzed: the article text is written partly or wholly in Telugu script, "
                             + "although the provider reported English. The models read English only.");
  assert.equal(notAnalysedReason(telugu),
               "Not analysed — text in Telugu script although labelled English (English only in this phase)");
  const cjk = notAnalysed("Not analyzed: the article text is written partly or wholly in CJK script, "
                          + "although the provider reported English. The models read English only.");
  assert.match(notAnalysedReason(cjk), /text in CJK script/);
  assert.equal(notAnalysedReason(notAnalysed("Not analyzed: the article text contains no English (Latin-script) words.")),
               "Not analysed — no English (Latin-script) text found");
  assert.equal(notAnalysedReason(notAnalysed("Not analyzed: article language is unknown.", null)),
               "Not analysed — article language unknown");
  assert.equal(notAnalysedReason(notAnalysed("Not analyzed: article language is not supported (English only).", "te")),
               "Telugu article — English only in this phase");
  assert.equal(notAnalysedReason(article(2, null, { language: "en" })), "Not analysed");
  assert.equal(notAnalysedReason(article(3)), null);                       // analysed: no reason
  // server text is never passed through: odd or hostile "script names" fall back to the generic text
  for (const hostile of [
    `Not analyzed: the article text is written partly or wholly in <img src=x onerror=alert(1)> script, although the provider reported English.`,
    `Not analyzed: the article text is written partly or wholly in ${"A".repeat(80)} script, although the provider reported English.`,
    LEAK,
    "Not analysed: something else entirely",
  ]) {
    const shown = notAnalysedReason(notAnalysed(hostile));
    assert.equal(shown, "Not analysed", hostile);
  }
  // the backend wording the page parses is the backend's real text
  const backend = read("../backend/app/services/news_analysis_service.py");
  for (const fragment of [
    "Not analyzed: the article text is written partly or wholly in {script} script, ",
    "although the provider reported English.",
    "Not analyzed: the article text contains no English (Latin-script) words.",
    "Not analyzed: article language is unknown.",
  ]) {
    assert.ok(backend.includes(fragment), fragment);
  }
  const card = read("src/components/news/ArticleCard.tsx");
  assert.ok(card.includes("describeNotAnalysed(article)"));
  assert.ok(!card.includes("stance_reason"), "the card never renders the stored text itself");
});
