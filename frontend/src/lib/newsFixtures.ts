import type { NewsArticle, NewsAnalysis } from "./newsModel";

/* =============================================================
   NEWS — LOCAL DEMO FIXTURE
   -------------------------------------------------------------
   FICTIONAL sample articles used while the backend /news
   endpoints are not connected. Every headline is marked
   "[Sample]", every source is "Sample News Desk" and every link
   points to the reserved example.com domain. Nothing here is a
   real article, quote or event, and the page says so.
============================================================= */

export const FIXTURE_NOTICE =
  "Sample data: the News backend is not connected yet. These articles are fictional examples on example.com, not real news.";

const SOURCE = { name: "Sample News Desk", url: "https://example.com" };

type Spec = {
  slug: string;
  title: (target: string) => string;
  description: ((target: string) => string) | null;
  language: string | null;
  hoursAgo: number | null;
  analysis: Omit<NewsAnalysis, "target" | "analyzed_at"> | null;
};

const SPECS: Spec[] = [
  {
    slug: "policy-briefing",
    title: (t) => `[Sample] ${t} outlines priorities at a policy briefing`,
    description: (t) => `Illustrative summary: ${t} spoke about welfare schemes and infrastructure plans.`,
    language: "en",
    hoursAgo: 2,
    analysis: {
      target_mentioned: true,
      sentiment: "Positive",
      sentiment_confidence: 0.81,
      stance: "Support",
      stance_rule_score: 0.85,
      stance_reason: "Support keyword near the target",
      sentiment_model: "cardiffnlp/twitter-roberta-base-sentiment-latest",
      stance_method: "keyword_rules_comment_tuned_v1",
    },
  },
  {
    slug: "opposition-criticism",
    title: (t) => `[Sample] Opposition leaders criticise ${t} over project delays`,
    description: () => "Illustrative summary: critics questioned the timeline of several pending projects.",
    language: "en",
    hoursAgo: 7,
    analysis: {
      target_mentioned: true,
      sentiment: "Negative",
      sentiment_confidence: 0.77,
      stance: "Oppose",
      stance_rule_score: 0.85,
      stance_reason: "Opposition keyword near the target",
      sentiment_model: "cardiffnlp/twitter-roberta-base-sentiment-latest",
      stance_method: "keyword_rules_comment_tuned_v1",
    },
  },
  {
    slug: "assembly-schedule",
    title: (t) => `[Sample] Assembly session schedule announced; ${t} expected to attend`,
    description: () => "Illustrative summary: the session will discuss several bills over three days.",
    language: "en",
    hoursAgo: 26,
    analysis: {
      target_mentioned: true,
      sentiment: "Neutral",
      sentiment_confidence: 0.69,
      stance: "Neutral",
      stance_rule_score: 0.6,
      stance_reason: "Target mentioned without stance keywords",
      sentiment_model: "cardiffnlp/twitter-roberta-base-sentiment-latest",
      stance_method: "keyword_rules_comment_tuned_v1",
    },
  },
  {
    slug: "telugu-report",
    title: (t) => `[Sample] ${t} ప్రసంగం (Telugu sample headline)`,
    description: () => "Illustrative Telugu-language article: listed, but not analysed in this phase.",
    language: "te",
    hoursAgo: 30,
    analysis: {
      target_mentioned: true,
      sentiment: null,
      sentiment_confidence: null,
      stance: null,
      stance_rule_score: null,
      stance_reason: "Not analyzed: article language is not supported (English only).",
      sentiment_model: null,
      stance_method: null,
    },
  },
  {
    slug: "city-weather",
    title: () => "[Sample] Heavy rain expected across Hyderabad this week",
    description: () => "Illustrative summary: an article returned by the search that does not mention the target.",
    language: "en",
    hoursAgo: 49,
    analysis: {
      target_mentioned: false,
      sentiment: "Neutral",
      sentiment_confidence: 0.88,
      stance: "No Political Stance",
      stance_rule_score: 0.6,
      stance_reason: "Target not mentioned",
      sentiment_model: "cardiffnlp/twitter-roberta-base-sentiment-latest",
      stance_method: "keyword_rules_comment_tuned_v1",
    },
  },
  {
    slug: "undated-roundup",
    title: (t) => `[Sample] Weekly political roundup mentions ${t}`,
    description: null,
    language: "en",
    hoursAgo: null,
    analysis: {
      target_mentioned: true,
      sentiment: "Neutral",
      sentiment_confidence: 0.55,
      stance: "Uncertain",
      stance_rule_score: 0.4,
      stance_reason: "Mixed or weak cues",
      sentiment_model: "cardiffnlp/twitter-roberta-base-sentiment-latest",
      stance_method: "keyword_rules_comment_tuned_v1",
    },
  },
];

/** Fictional sample articles for one target, relative to `now`. */
export function makeFixtureArticles(target: string, now: Date): NewsArticle[] {
  const analyzedAt = now.toISOString();
  const key = target.trim();
  const slugTarget = key.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "target";

  return SPECS.map((spec, index) => ({
    id: index + 1,
    provider: "gnews",
    source_name: SOURCE.name,
    source_url: SOURCE.url,
    title: spec.title(key),
    description: spec.description ? spec.description(key) : null,
    article_url: `https://example.com/sample/${slugTarget}/${spec.slug}`,
    language: spec.language,
    published_at:
      spec.hoursAgo === null ? null : new Date(now.getTime() - spec.hoursAgo * 3600_000).toISOString(),
    fetched_at: analyzedAt,
    analysis: spec.analysis
      ? { ...spec.analysis, target: key.toLowerCase(), analyzed_at: analyzedAt }
      : null,
  }));
}
