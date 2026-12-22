/* =============================================================
   NEWS — MODEL, RULES AND FIXTURE CLIENT (no runtime imports)
   -------------------------------------------------------------
   Everything the News page decides lives here as plain
   functions, so it is unit-tested with Node's test runner
   (tests/news.test.mjs). React components only render it.

   Mirrors backend/app/news_schemas.py. Wording rules:
   * results describe how ARTICLE TEXT frames a target; they
     are not public opinion and never mixed with comment counts;
   * sentiment_confidence is the model's own score for its
     label; stance_rule_score is a fixed keyword-rule weight,
     NOT a probability; null means "not analysed".
============================================================= */

export type SentimentLabel = "Positive" | "Neutral" | "Negative";

export type StanceLabel =
  | "Support"
  | "Oppose"
  | "Neutral"
  | "Uncertain"
  | "No Political Stance";

export const SENTIMENT_LABELS: readonly SentimentLabel[] = ["Positive", "Neutral", "Negative"];

export const STANCE_LABELS: readonly StanceLabel[] = [
  "Support",
  "Oppose",
  "Neutral",
  "Uncertain",
  "No Political Stance",
];

export const MAX_FETCH_RESULTS = 10;
export const ANALYSED_LANGUAGES: readonly string[] = ["en"];

export const NEWS_SCOPE_TEXT =
  "These results describe how each article's headline and summary frame the selected leader or party. " +
  "They are not public opinion, not reader sentiment and not a poll, and they are never added to YouTube comment counts.";

export const ENGLISH_ONLY_TEXT =
  "Only English articles are analysed. Articles in other languages are listed but marked “Not analysed” — no sentiment or stance is guessed for them.";

export const STANCE_SCORE_TEXT =
  "Stance comes from keyword rules written for social-media comments. Its score is a fixed rule weight, not a probability.";

export const SENTIMENT_SCORE_TEXT =
  "Sentiment is the RoBERTa model's score for its chosen label on the headline and summary only.";

/* ---------- requests / responses ---------- */

export type NewsFetchRequest = {
  target: string;
  max_results?: number;
  language?: "en";
};

export type NewsAnalysis = {
  target: string;
  target_mentioned: boolean;
  sentiment: SentimentLabel | null;
  sentiment_confidence: number | null;
  stance: StanceLabel | null;
  stance_rule_score: number | null;
  stance_reason?: string | null;
  sentiment_model?: string | null;
  stance_method?: string | null;
  analyzed_at: string;
};

export type NewsArticle = {
  id: number;
  provider: string;
  source_name?: string | null;
  source_url?: string | null;
  title: string;
  description?: string | null;
  article_url: string;
  language?: string | null;
  published_at?: string | null;
  fetched_at: string;
  analysis?: NewsAnalysis | null;
};

export type NewsArticlesPage = {
  target: string;
  page: number;
  page_size: number;
  total: number;
  articles: NewsArticle[];
};

export type NewsFetchResponse = {
  target: string;
  provider: "gnews";
  received: number;
  rejected: number;
  created: number;
  updated: number;
  analyzed: number;
  not_analyzed: number;
  scope: string;
};

/** A fetch that hit the per-target cooldown: stored articles are listed instead. */
export type CooldownNotice = { retryAfterSeconds: number | null };

export type NewsResult = {
  /** null when POST /news/fetch answered 429 cooldown (nothing new was fetched) */
  fetch: NewsFetchResponse | null;
  page: NewsArticlesPage;
  cooldown?: CooldownNotice | null;
};

export interface NewsClient {
  readonly mode: "fixture" | "live";
  /**
   * Fetch, then list stored articles. On a 429 cooldown the list is
   * still loaded. Throws NewsListError when the list fails after the
   * fetch succeeded or hit the cooldown; NewsApiError otherwise.
   */
  fetchAndList(request: NewsFetchRequest): Promise<NewsResult>;
  /** GET /news/articles only: never repeats the fetch (no new cooldown). */
  listArticles(target: string): Promise<NewsArticlesPage>;
}

/* ---------- errors ---------- */

/**
 * Backend error kinds (NewsError.error in backend/app/news_schemas.py,
 * HTTP status in backend/app/routers/news_router.py) plus client kinds:
 * "network" (no response), "timeout" (no answer within NEWS_FETCH_TIMEOUT_MS /
 * NEWS_LIST_TIMEOUT_MS), "server_error" (any other 5xx, e.g. a crash)
 * and "unexpected_response" (a response this page cannot read).
 *   400 invalid_request             429 cooldown | rate_limited
 *   403 fetch_not_allowed (POST /news/fetch from another computer or via a proxy)
 *   502 provider_auth | provider_unavailable | invalid_provider_response
 *   503 not_configured | news_storage_unavailable
 */
export type NewsErrorKind =
  | "invalid_request"
  | "cooldown"
  | "rate_limited"
  | "provider_unavailable"
  | "provider_auth"
  | "invalid_provider_response"
  | "not_configured"
  | "news_storage_unavailable"
  | "fetch_not_allowed"
  | "network"
  | "timeout"
  | "server_error"
  | "unexpected_response";

const SERVER_ERRORS: readonly NewsErrorKind[] = [
  "invalid_request",
  "cooldown",
  "rate_limited",
  "provider_unavailable",
  "provider_auth",
  "invalid_provider_response",
  "not_configured",
  "news_storage_unavailable",
  "fetch_not_allowed",
];

/**
 * Client-side time limits for the News requests only (the shared axios
 * instance in src/api/backend.ts has none, so YouTube requests are not
 * affected). A fetch can legitimately take about 65 s on the backend
 * (up to 3 GNews attempts of 5 s connect + 10 s read, plus at most two
 * waits of 10 s) plus the sentiment analysis of up to 10 articles, so the
 * fetch limit leaves ample room; listing is a single database read.
 */
export const NEWS_FETCH_TIMEOUT_MS = 120_000;
export const NEWS_LIST_TIMEOUT_MS = 30_000;

/** Largest wait ever shown (24 h), as on the backend (MAX_REPORTED_RETRY_AFTER). */
export const MAX_RETRY_AFTER_SECONDS = 86400;

/**
 * A safe Retry-After in seconds from a JSON number or a header string:
 * finite, 0..MAX_RETRY_AFTER_SECONDS, or null. NaN, infinities,
 * negatives, HTTP-dates and garbage give null ("not given").
 */
export function parseRetryAfter(value: unknown): number | null {
  let seconds: number;
  if (typeof value === "number") {
    seconds = value;
  } else if (typeof value === "string" && /^\s*\d+(\.\d+)?\s*$/.test(value)) {
    seconds = Number(value);
  } else {
    return null;
  }
  if (!Number.isFinite(seconds) || seconds < 0) {
    return null;
  }
  return Math.min(seconds, MAX_RETRY_AFTER_SECONDS);
}

/**
 * Which limit a 429 rate_limited answer comes from. The backend uses one
 * error kind for all three and tells them apart only by its fixed
 * message (backend/app/services/news_service.py: _PROVIDER_ERRORS
 * "quota_exhausted" / "rate_limited" and BUDGET_EXHAUSTED_MESSAGE);
 * "unknown" covers any other 429.
 */
export type RateLimitSource = "provider_quota" | "server_budget" | "provider_rate" | "unknown";

/** Starts of the backend's fixed rate_limited messages (checked against the backend source in tests). */
export const RATE_LIMIT_MESSAGE_PREFIXES: Readonly<Record<Exclude<RateLimitSource, "unknown">, string>> = {
  provider_quota: "The news provider's daily quota is used up.",
  server_budget: "This server's daily news request budget is used up.",
  provider_rate: "The news provider's request-rate limit was reached.",
};

export function rateLimitSource(message: unknown): RateLimitSource {
  const text = typeof message === "string" ? message.trim() : "";
  for (const [source, prefix] of Object.entries(RATE_LIMIT_MESSAGE_PREFIXES)) {
    if (text.startsWith(prefix)) {
      return source as RateLimitSource;
    }
  }
  return "unknown";
}

/** A safe error: never carries URLs, keys or raw provider output. */
export class NewsApiError extends Error {
  readonly kind: NewsErrorKind;
  readonly retryAfterSeconds: number | null;
  /** Only for kind "rate_limited": which limit was reached. */
  readonly limit: RateLimitSource | null;

  constructor(
    kind: NewsErrorKind,
    message: string,
    retryAfterSeconds: number | null = null,
    limit: RateLimitSource | null = null
  ) {
    super(message);
    this.name = "NewsApiError";
    this.kind = kind;
    this.retryAfterSeconds = retryAfterSeconds;
    this.limit = kind === "rate_limited" ? limit ?? "unknown" : null;
  }
}

/** NewsListError: the fetch succeeded (or hit the cooldown) but the article list failed. */
export class NewsListError extends NewsApiError {
  readonly fetch: NewsFetchResponse | null;
  readonly cooldown: CooldownNotice | null;

  constructor(cause: NewsApiError, fetch: NewsFetchResponse | null, cooldown: CooldownNotice | null) {
    super(cause.kind, cause.message, cause.retryAfterSeconds, cause.limit);
    this.name = "NewsListError";
    this.fetch = fetch;
    this.cooldown = cooldown;
  }
}

// URLs of any scheme (https, postgresql+psycopg, file, ...), user:password@host
// credentials, keys, tokens, passwords, secrets and stack traces.
const SENSITIVE_TEXT =
  /[a-z][a-z0-9+.-]*:\/\/|[^\s:@/]+:[^\s@/]*@[^\s]|api[_-]?key|token|secret|passw(or)?d|pwd|credential|bearer|traceback|dsn/i;

/**
 * Server message kept only for logs, never shown: anything that looks
 * like a URL, credential, key or stack trace becomes a fixed sentence.
 */
export function safeErrorMessage(message: unknown): string {
  const text = typeof message === "string" ? message.trim() : "";
  if (!text || SENSITIVE_TEXT.test(text)) {
    return "The news service reported an error.";
  }
  return text.slice(0, 300);
}

/**
 * Maps an HTTP failure (status, parsed body, Retry-After header; or no
 * response at all) to a NewsApiError. A known NewsError body decides
 * the kind; otherwise (HTML, empty, FastAPI's 422 "detail", unknown
 * kind) the status does. The wait comes from the body, else from the
 * Retry-After header, always bounded. The server's message is kept
 * only for logs (sanitised); the page shows its own fixed text.
 */
export function errorFromResponse(
  status: unknown,
  body: unknown,
  retryAfterHeader?: unknown
): NewsApiError {
  if (status === undefined) {
    return new NewsApiError("network", "The PoliVerse backend could not be reached.");
  }
  if (typeof status !== "number" || !Number.isInteger(status) || status < 100 || status > 599) {
    return new NewsApiError("unexpected_response", "The backend returned an invalid HTTP status.");
  }
  const data = (body && typeof body === "object" && !Array.isArray(body) ? body : {}) as Record<string, unknown>;
  const retry = parseRetryAfter(data.retry_after_seconds) ?? parseRetryAfter(retryAfterHeader);
  const kind = data.error as NewsErrorKind;
  if (typeof data.error === "string" && SERVER_ERRORS.includes(kind)) {
    const limit = kind === "rate_limited" ? rateLimitSource(data.message) : null;
    return new NewsApiError(kind, safeErrorMessage(data.message), retry, limit);
  }
  if (status === 429) {
    return new NewsApiError("rate_limited", "Too many requests.", retry);
  }
  if (status === 503) {
    return new NewsApiError("news_storage_unavailable", "News is temporarily unavailable.", retry);
  }
  if (status === 400 || status === 422) {
    return new NewsApiError("invalid_request", "The request was rejected.");
  }
  if (status >= 500) {
    return new NewsApiError("server_error", `The backend failed (HTTP ${status}).`);
  }
  return new NewsApiError("unexpected_response", `Unexpected response (HTTP ${status}).`);
}

/* ---------- response validation (live client) ---------- */

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function count(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function optionalText(value: unknown): value is string | null | undefined {
  return value === null || value === undefined || typeof value === "string";
}

function unexpected(what: string): NewsApiError {
  return new NewsApiError("unexpected_response", `The backend returned an unreadable ${what}.`);
}

/** Same target ignoring case and spacing: the backend answers with its key ("revanth reddy"). */
export function sameTarget(a: unknown, b: unknown): boolean {
  const key = (value: unknown) => (typeof value === "string" ? value.trim().replace(/\s+/g, " ").toLowerCase() : "");
  return key(a) !== "" && key(a) === key(b);
}

function requireTarget(data: Record<string, unknown>, requested: string | undefined, what: string): void {
  if (requested !== undefined && !sameTarget(data.target, requested)) {
    throw new NewsApiError("unexpected_response", `The backend returned a ${what} for a different target.`);
  }
}

/** POST /news/fetch body (for the requested target), or NewsApiError("unexpected_response"). */
export function parseFetchResponse(data: unknown, requestedTarget?: string): NewsFetchResponse {
  if (!isRecord(data) || typeof data.target !== "string" || typeof data.scope !== "string") {
    throw unexpected("fetch result");
  }
  requireTarget(data, requestedTarget, "fetch result");
  for (const field of ["received", "rejected", "created", "updated", "analyzed", "not_analyzed"]) {
    if (!count(data[field])) {
      throw unexpected("fetch result");
    }
  }
  return data as unknown as NewsFetchResponse;
}

function parseAnalysis(value: unknown): NewsAnalysis | null {
  if (!isRecord(value) || typeof value.target !== "string" || typeof value.target_mentioned !== "boolean") {
    return null; // unreadable analysis: shown as "Not analysed", never guessed
  }
  return value as unknown as NewsAnalysis;
}

function parseArticle(value: unknown): NewsArticle | null {
  if (
    !isRecord(value) ||
    !count(value.id) ||
    typeof value.title !== "string" ||
    !value.title.trim() ||
    typeof value.article_url !== "string" ||
    typeof value.fetched_at !== "string" ||
    !optionalText(value.source_name) ||
    !optionalText(value.source_url) ||
    !optionalText(value.description) ||
    !optionalText(value.language) ||
    !optionalText(value.published_at)
  ) {
    return null;
  }
  return { ...(value as unknown as NewsArticle), analysis: parseAnalysis(value.analysis) };
}

/**
 * GET /news/articles body (for the requested target). A malformed
 * envelope or another target is an error; malformed articles and
 * repeated ids are dropped (never rendered half-read or twice) and
 * the total is reduced by the number dropped.
 */
export function parseArticlesPage(data: unknown, requestedTarget?: string): NewsArticlesPage {
  if (
    !isRecord(data) ||
    typeof data.target !== "string" ||
    !count(data.page) ||
    !count(data.page_size) ||
    !count(data.total) ||
    !Array.isArray(data.articles)
  ) {
    throw unexpected("article list");
  }
  requireTarget(data, requestedTarget, "article list");
  const seen = new Set<number>();
  const articles: NewsArticle[] = [];
  for (const raw of data.articles) {
    const article = parseArticle(raw);
    if (article && !seen.has(article.id)) {
      seen.add(article.id);
      articles.push(article);
    }
  }
  const dropped = data.articles.length - articles.length;
  const total = Math.max(articles.length, data.total - dropped);
  return { target: data.target, page: data.page, page_size: data.page_size, total, articles };
}

/* ---------- live client (transport injected; no axios here) ---------- */

export type HttpResponse = { status: number; data: unknown; headers?: unknown };

export interface NewsHttp {
  post(url: string, body: unknown): Promise<HttpResponse>;
  get(url: string, params: Record<string, string | number>): Promise<HttpResponse>;
}

function retryAfterHeader(headers: unknown): unknown {
  if (!isRecord(headers)) {
    return undefined;
  }
  return headers["retry-after"] ?? headers["Retry-After"];
}

/** Any thrown value -> NewsApiError (axios-style errors carry .response). */
export function toNewsApiError(error: unknown): NewsApiError {
  if (error instanceof NewsApiError) {
    return error;
  }
  if (isRecord(error) && isRecord(error.response)) {
    const response = error.response;
    if (response.status === undefined) {
      return new NewsApiError("unexpected_response", "The backend returned an invalid HTTP status.");
    }
    return errorFromResponse(response.status, response.data, retryAfterHeader(response.headers));
  }
  if (isRecord(error) && (error.isAxiosError === true || "request" in error)) {
    // axios reports its own timeout (NEWS_*_TIMEOUT_MS) as ECONNABORTED, or
    // ETIMEDOUT with transitional.clarifyTimeoutError.
    if (error.code === "ECONNABORTED" || error.code === "ETIMEDOUT") {
      return new NewsApiError("timeout", "The PoliVerse backend did not answer in time.");
    }
    return new NewsApiError("network", "The PoliVerse backend could not be reached.");
  }
  return new NewsApiError("unexpected_response", "Something went wrong while loading news.");
}

/**
 * Talks only to the PoliVerse backend (never GNews). Every failure
 * becomes a NewsApiError; a list failure after a completed fetch (or a
 * cooldown) becomes a NewsListError that keeps what is known.
 */
export function createLiveNewsClient(http: NewsHttp): NewsClient {
  async function listArticles(target: string): Promise<NewsArticlesPage> {
    try {
      const listed = await http.get("/news/articles", { target, page: 1, page_size: 20 });
      return parseArticlesPage(listed.data, target);
    } catch (error) {
      throw toNewsApiError(error);
    }
  }

  return {
    mode: "live",
    listArticles,
    async fetchAndList(request) {
      let fetch: NewsFetchResponse | null = null;
      let cooldown: CooldownNotice | null = null;
      try {
        const fetched = await http.post("/news/fetch", {
          target: request.target,
          max_results: Math.min(Math.max(request.max_results ?? MAX_FETCH_RESULTS, 1), MAX_FETCH_RESULTS),
          language: "en",
        });
        fetch = parseFetchResponse(fetched.data, request.target);
      } catch (error) {
        const safe = toNewsApiError(error);
        if (safe.kind !== "cooldown") {
          throw safe;
        }
        cooldown = { retryAfterSeconds: parseRetryAfter(safe.retryAfterSeconds) };
      }
      try {
        return { fetch, page: await listArticles(request.target), cooldown };
      } catch (error) {
        throw new NewsListError(toNewsApiError(error), fetch, cooldown);
      }
    },
  };
}

/* ---------- display rules ---------- */

/** Only http(s) links may be rendered as clickable; anything else is dropped. */
export function safeExternalUrl(value: unknown): string | null {
  if (typeof value !== "string") {
    return null;
  }
  const text = value.trim();
  if (!text || /[\s\u0000-\u001f\u007f]/.test(text)) {
    return null;
  }
  let url: URL;
  try {
    url = new URL(text);
  } catch {
    return null;
  }
  if ((url.protocol !== "http:" && url.protocol !== "https:") || !url.hostname) {
    return null;
  }
  if (url.username || url.password) {
    return null;
  }
  return url.toString();
}

/** Host name shown next to a source, e.g. "example.com". */
export function displayHost(value: unknown): string | null {
  const safe = safeExternalUrl(value);
  return safe ? new URL(safe).hostname.replace(/^www\./, "") : null;
}

const DATE_FORMAT = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "numeric",
  minute: "2-digit",
});

export type PublishedLabel = {
  /** e.g. "10 Dec 2026, 2:00 pm IST" or "Date unknown" */
  absolute: string;
  /** e.g. "3 h ago"; null when unknown or in the future */
  relative: string | null;
  /** machine-readable value for <time dateTime> */
  iso: string | null;
};

/** Publication time in India Standard Time; unknown/invalid stays unknown. */
export function formatPublishedAt(value: string | null | undefined, now: Date = new Date()): PublishedLabel {
  if (!value) {
    return { absolute: "Date unknown", relative: null, iso: null };
  }
  const moment = new Date(value);
  if (Number.isNaN(moment.getTime()) || !/(Z|[+-]\d{2}:?\d{2})$/i.test(value.trim())) {
    return { absolute: "Date unknown", relative: null, iso: null };
  }
  return {
    absolute: `${DATE_FORMAT.format(moment)} IST`,
    relative: relativeTime(moment, now),
    iso: moment.toISOString(),
  };
}

function relativeTime(moment: Date, now: Date): string | null {
  const seconds = Math.round((now.getTime() - moment.getTime()) / 1000);
  if (seconds < 0) {
    return null;
  }
  if (seconds < 60) {
    return "just now";
  }
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) {
    return `${minutes} min ago`;
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 24) {
    return `${hours} h ago`;
  }
  const days = Math.floor(hours / 24);
  return days === 1 ? "1 day ago" : `${days} days ago`;
}

export type Tone = "positive" | "neutral" | "negative" | "uncertain" | "nostance" | "muted";

export type Indicator = {
  label: string;
  tone: Tone;
  /** Score as text (two decimals) or null; never a percentage. */
  score: string | null;
  analysed: boolean;
};

const SENTIMENT_TONES: Record<SentimentLabel, Tone> = {
  Positive: "positive",
  Neutral: "neutral",
  Negative: "negative",
};

const STANCE_TONES: Record<StanceLabel, Tone> = {
  Support: "positive",
  Oppose: "negative",
  Neutral: "neutral",
  Uncertain: "uncertain",
  "No Political Stance": "nostance",
};

function scoreText(value: number | null | undefined): string | null {
  return typeof value === "number" && value >= 0 && value <= 1 ? value.toFixed(2) : null;
}

const NOT_ANALYSED: Indicator = { label: "Not analysed", tone: "muted", score: null, analysed: false };

export function sentimentIndicator(analysis: NewsAnalysis | null | undefined): Indicator {
  const label = analysis?.sentiment;
  if (!label || !SENTIMENT_LABELS.includes(label)) {
    return NOT_ANALYSED;
  }
  return { label, tone: SENTIMENT_TONES[label], score: scoreText(analysis.sentiment_confidence), analysed: true };
}

export function stanceIndicator(analysis: NewsAnalysis | null | undefined): Indicator {
  const label = analysis?.stance;
  if (!label || !STANCE_LABELS.includes(label)) {
    return NOT_ANALYSED;
  }
  return { label, tone: STANCE_TONES[label], score: scoreText(analysis.stance_rule_score), analysed: true };
}

export function isAnalysed(article: NewsArticle): boolean {
  return sentimentIndicator(article.analysis).analysed || stanceIndicator(article.analysis).analysed;
}

/** Human-readable language, used for the "not analysed" reason. */
export function languageLabel(code: string | null | undefined): string {
  const names: Record<string, string> = { en: "English", te: "Telugu", hi: "Hindi", ur: "Urdu" };
  if (!code) {
    return "Unknown language";
  }
  return names[code.toLowerCase()] ?? code.toUpperCase();
}

// Stored reasons written by backend/app/services/news_analysis_service.py
// (NOT_ANALYZED_SCRIPT, NOT_ANALYZED_NO_LATIN_TEXT, NOT_ANALYZED_UNKNOWN_LANGUAGE).
// Only the script name is taken from the text, and only if it is a short
// plain word; everything shown is this page's own wording.
const SCRIPT_REASON =
  /^Not analyzed: the article text is written partly or wholly in ([A-Za-z]{2,20}(?: [A-Za-z]{2,20}){0,2}) script, although the provider reported English\./;
const NO_LATIN_REASON = "Not analyzed: the article text contains no English (Latin-script) words.";
const UNKNOWN_LANGUAGE_REASON = "Not analyzed: article language is unknown.";

/**
 * Why an article was not analysed, in the page's own words, or null when
 * it was analysed. Never returns the server's text itself.
 */
export function notAnalysedReason(article: Pick<NewsArticle, "language" | "analysis">): string | null {
  if (sentimentIndicator(article.analysis).analysed || stanceIndicator(article.analysis).analysed) {
    return null;
  }
  const stored = typeof article.analysis?.stance_reason === "string" ? article.analysis.stance_reason.trim() : "";
  const script = SCRIPT_REASON.exec(stored);
  if (script) {
    return `Not analysed — text in ${script[1]} script although labelled English (English only in this phase)`;
  }
  if (stored === NO_LATIN_REASON) {
    return "Not analysed — no English (Latin-script) text found";
  }
  if (article.language && article.language.toLowerCase() !== "en") {
    return `${languageLabel(article.language)} article — English only in this phase`;
  }
  if (stored === UNKNOWN_LANGUAGE_REASON) {
    return "Not analysed — article language unknown";
  }
  return "Not analysed";
}

/* ---------- summary (ARTICLE counts only) ---------- */

export type NewsSummary = {
  articles: number;
  mentioning: number;
  analysedMentioning: number;
  notAnalysed: number;
  sentiment: Record<SentimentLabel, number>;
  stance: Record<StanceLabel, number>;
};

/**
 * Counts over ARTICLES. Sentiment and stance are counted only for
 * articles that mention the target and were analysed; articles
 * that were not analysed are counted separately, never guessed.
 */
export function summarizeArticles(articles: readonly NewsArticle[]): NewsSummary {
  const sentiment = { Positive: 0, Neutral: 0, Negative: 0 } as Record<SentimentLabel, number>;
  const stance = {
    Support: 0,
    Oppose: 0,
    Neutral: 0,
    Uncertain: 0,
    "No Political Stance": 0,
  } as Record<StanceLabel, number>;
  let mentioning = 0;
  let analysedMentioning = 0;
  let notAnalysed = 0;

  for (const article of articles) {
    const analysed = isAnalysed(article);
    if (!analysed) {
      notAnalysed += 1;
    }
    if (!article.analysis?.target_mentioned) {
      continue;
    }
    mentioning += 1;
    if (!analysed) {
      continue;
    }
    analysedMentioning += 1;
    const s = sentimentIndicator(article.analysis);
    if (s.analysed) {
      sentiment[s.label as SentimentLabel] += 1;
    }
    const t = stanceIndicator(article.analysis);
    if (t.analysed) {
      stance[t.label as StanceLabel] += 1;
    }
  }

  return { articles: articles.length, mentioning, analysedMentioning, notAnalysed, sentiment, stance };
}

/** Share of a part in a whole as a whole-number percentage (0 when empty). */
export function share(part: number, whole: number): number {
  return whole > 0 ? Math.round((part / whole) * 100) : 0;
}

/* ---------- page state ---------- */

export type NewsView =
  | { kind: "idle" }
  | { kind: "loading"; target: string }
  | { kind: "success"; target: string; result: NewsResult; summary: NewsSummary; cooldown: CooldownNotice | null }
  | { kind: "empty"; target: string; result: NewsResult }
  | {
      kind: "quota";
      target: string;
      retryAfterSeconds: number | null;
      limit: RateLimitSource;
      title: string;
      message: string;
    }
  | {
      kind: "cooldown";
      target: string;
      retryAfterSeconds: number | null;
      message: string;
      /** true when the stored list was loaded and is empty */
      noStoredArticles: boolean;
    }
  | {
      kind: "list_failed";
      target: string;
      fetch: NewsFetchResponse | null;
      cooldown: CooldownNotice | null;
      errorKind: NewsErrorKind;
      message: string;
    }
  | { kind: "error"; target: string; errorKind: NewsErrorKind; title: string; message: string };

export const IDLE_VIEW: NewsView = { kind: "idle" };

export function viewFromResult(target: string, result: NewsResult): NewsView {
  const cooldown = result.cooldown ?? null;
  if (result.page.articles.length === 0) {
    if (cooldown) {
      return {
        kind: "cooldown",
        target,
        retryAfterSeconds: cooldown.retryAfterSeconds,
        message: ERROR_MESSAGES.cooldown,
        noStoredArticles: true,
      };
    }
    return { kind: "empty", target, result };
  }
  return { kind: "success", target, result, summary: summarizeArticles(result.page.articles), cooldown };
}

// Fixed, page-owned wording: server and provider messages are never shown.
const ERROR_MESSAGES: Record<NewsErrorKind, string> = {
  invalid_request: "That request could not be processed. Choose one leader or party and try again.",
  cooldown:
    "News for this leader or party was fetched recently. To protect the news quota, a new fetch is allowed only after a short wait.",
  rate_limited: "The news quota has been reached.",
  provider_unavailable: "The news provider is temporarily unavailable. Please try again later.",
  provider_auth: "The news provider refused the request. The server's news key or plan needs attention.",
  invalid_provider_response: "The news provider returned data that could not be read safely.",
  not_configured: "News is not configured on the server yet.",
  news_storage_unavailable:
    "News is temporarily unavailable because its storage on the server is not ready. Please try again later.",
  fetch_not_allowed:
    "New articles can be fetched only on the computer running the PoliVerse backend. Stored articles can still be viewed.",
  network: "The PoliVerse backend could not be reached. Is it running?",
  timeout:
    "The PoliVerse backend did not answer in time. A fetch may still finish on the server: wait a minute, then try again. If it finished, the stored articles are shown.",
  server_error: "The PoliVerse backend ran into a problem. Please try again later.",
  unexpected_response: "The PoliVerse backend sent a response this page could not read. Please try again later.",
};

/** Cooldown wording, also used when the cooldown's stored list failed to load. */
export const COOLDOWN_MESSAGE = ERROR_MESSAGES.cooldown;

const ERROR_TITLES: Partial<Record<NewsErrorKind, string>> = {
  news_storage_unavailable: "News is temporarily unavailable",
  not_configured: "News is not available yet",
  network: "Backend not reachable",
  timeout: "Backend did not answer in time",
};

/** Fixed wording per rate limit (page-owned; the server's text is never shown). */
const RATE_LIMIT_VIEWS: Record<RateLimitSource, { title: string; message: string }> = {
  provider_quota: {
    title: "News provider quota used up",
    message:
      "The news provider's daily request quota for this server is used up. New fetches are possible after it resets at 00:00 UTC (05:30 IST).",
  },
  server_budget: {
    title: "Daily fetch limit reached",
    message:
      "This server's own daily limit on news requests has been reached. It is a local safeguard that keeps usage below the provider's quota, and it resets at 00:00 UTC (05:30 IST).",
  },
  provider_rate: {
    title: "News provider busy",
    message: "The news provider is receiving too many requests right now.",
  },
  unknown: {
    title: "News quota reached",
    message: ERROR_MESSAGES.rate_limited,
  },
};

export function viewFromError(target: string, error: unknown): NewsView {
  const safe = toNewsApiError(error);
  if (safe instanceof NewsListError) {
    return {
      kind: "list_failed",
      target,
      fetch: safe.fetch,
      cooldown: safe.cooldown,
      errorKind: safe.kind,
      message: ERROR_MESSAGES[safe.kind],
    };
  }
  if (safe.kind === "rate_limited") {
    const limit = safe.limit ?? "unknown";
    return {
      kind: "quota",
      target,
      retryAfterSeconds: parseRetryAfter(safe.retryAfterSeconds),
      limit,
      ...RATE_LIMIT_VIEWS[limit],
    };
  }
  if (safe.kind === "cooldown") {
    return {
      kind: "cooldown",
      target,
      retryAfterSeconds: parseRetryAfter(safe.retryAfterSeconds),
      message: ERROR_MESSAGES.cooldown,
      noStoredArticles: false,
    };
  }
  return {
    kind: "error",
    target,
    errorKind: safe.kind,
    title: ERROR_TITLES[safe.kind] ?? "News could not be loaded",
    message: ERROR_MESSAGES[safe.kind],
  };
}

/** "Try again in about 5 minutes" style text for the quota state. */
export function retryText(seconds: number | null): string {
  if (seconds === null || !Number.isFinite(seconds) || seconds <= 0) {
    return "Try again later.";
  }
  if (seconds < 90) {
    return `Try again in about ${Math.max(1, Math.round(seconds))} seconds.`;
  }
  const minutes = Math.round(seconds / 60);
  if (minutes < 90) {
    return `Try again in about ${minutes} minutes.`;
  }
  return `Try again in about ${Math.round(minutes / 60)} hours.`;
}

/* ---------- fixture client (no network) ---------- */

export type FixtureScenario =
  | "default"
  | "empty"
  | "error"
  | "quota"
  | "network"
  | "cooldown"
  | "unavailable"
  | "malformed"
  | "partial"
  | "cooldown_stored";

export const FIXTURE_SCENARIOS: readonly FixtureScenario[] = [
  "default",
  "empty",
  "error",
  "quota",
  "network",
  "cooldown",
  "unavailable",
  "malformed",
  "partial",
  "cooldown_stored",
];

export function parseScenario(value: string | null | undefined): FixtureScenario {
  return FIXTURE_SCENARIOS.includes(value as FixtureScenario) ? (value as FixtureScenario) : "default";
}

export type FixtureFactory = (target: string, now: Date) => NewsArticle[];

export function createFixtureNewsClient(
  makeArticles: FixtureFactory,
  options: { scenario?: FixtureScenario; delayMs?: number; now?: () => Date } = {}
): NewsClient {
  const scenario = options.scenario ?? "default";
  const delayMs = options.delayMs ?? 650;
  const now = options.now ?? (() => new Date());

  const cleanTarget = (value: string | undefined) => {
    const target = (value ?? "").trim();
    if (!target) {
      throw new NewsApiError("invalid_request", "A target is required.");
    }
    return target;
  };
  const wait = async () => {
    if (delayMs > 0) {
      await new Promise((resolve) => setTimeout(resolve, delayMs));
    }
  };
  const stored = (target: string, max = MAX_FETCH_RESULTS): NewsArticle[] => {
    const limit = Math.min(Math.max(max, 1), MAX_FETCH_RESULTS);
    return scenario === "empty" ? [] : makeArticles(target, now()).slice(0, limit);
  };
  const pageOf = (target: string, articles: NewsArticle[]): NewsArticlesPage => ({
    target,
    page: 1,
    page_size: 20,
    total: articles.length,
    articles,
  });

  return {
    mode: "fixture",
    async listArticles(requested) {
      const target = cleanTarget(requested);
      await wait();
      return pageOf(target, stored(target));
    },
    async fetchAndList(request) {
      const target = cleanTarget(request.target);
      await wait();
      if (scenario === "quota") {
        throw new NewsApiError("rate_limited", "Daily news quota reached.", 3600, "provider_quota");
      }
      if (scenario === "error") {
        throw new NewsApiError("provider_unavailable", "Provider unavailable.");
      }
      if (scenario === "network") {
        throw new NewsApiError("network", "Backend unreachable.");
      }
      if (scenario === "cooldown") {
        throw new NewsApiError("cooldown", "Fetched recently.", 600);
      }
      if (scenario === "unavailable") {
        throw new NewsApiError("news_storage_unavailable", "News tables missing.");
      }
      if (scenario === "malformed") {
        throw new NewsApiError("unexpected_response", "Unreadable response.");
      }
      if (scenario === "cooldown_stored") {
        return { fetch: null, page: pageOf(target, stored(target)), cooldown: { retryAfterSeconds: 600 } };
      }
      const articles = stored(target, request.max_results ?? MAX_FETCH_RESULTS);
      const analysed = articles.filter(isAnalysed).length;
      const fetch: NewsFetchResponse = {
        target,
        provider: "gnews",
        received: articles.length,
        rejected: 0,
        created: articles.length,
        updated: 0,
        analyzed: analysed,
        not_analyzed: articles.length - analysed,
        scope: NEWS_SCOPE_TEXT,
      };
      if (scenario === "partial") {
        // the fetch completed; the first list request fails (a retry of the list succeeds)
        throw new NewsListError(new NewsApiError("network", "List request failed."), fetch, null);
      }
      return { fetch, page: pageOf(target, articles), cooldown: null };
    },
  };
}
