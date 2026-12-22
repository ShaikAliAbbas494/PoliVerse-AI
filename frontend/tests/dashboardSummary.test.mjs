// Unit tests for src/lib/dashboardSummary.ts (current-video-only dashboard).
// Run: npm test   (Node's built-in test runner; no extra packages)

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  EMPTY_DASHBOARD,
  VIDEO_SCOPE_LABEL,
  dashboardFromAnalysis,
} from "../src/lib/dashboardSummary.ts";

// Shape of POST /youtube/fetch-comments for one video: 120 comments,
// 20 mention KCR. The legacy target_stance block counts the 100
// non-mentioning comments as "no_political_stance" (500% of 20).
const videoResponse = {
  video: { id: 1, youtube_video_id: "abc", title: "t", channel_name: "c" },
  total_comments: 120,
  target_relevant_comments: 20,
  target_sentiment: { total_analyzed: 20, positive: 6, neutral: 10, negative: 4 },
  target_stance: {
    total_analyzed: 20, support: 6, oppose: 4, neutral: 0, uncertain: 8,
    no_political_stance: 100,
  },
  target_summary: {
    target: "KCR",
    resolved_target: "kcr",
    scope: "video",
    unit: "comments",
    comments_analyzed: 120,
    target_mentions: 20,
    sentiment: { positive: 6, neutral: 10, negative: 4, not_analyzed: 0 },
    stance: {
      support: 6, oppose: 4, neutral: 0, uncertain: 8,
      no_political_stance: 2, not_analyzed: 0,
    },
  },
  target_summary_unavailable_reason: null,
};

const sum = (object) => Object.values(object).reduce((a, b) => a + b, 0);

test("initial dashboard state is empty (no stored data is shown)", () => {
  assert.deepEqual(EMPTY_DASHBOARD, { kind: "empty" });
  assert.equal("mentions" in EMPTY_DASHBOARD, false);
});

test("a video analysis yields metrics for that video only", () => {
  const state = dashboardFromAnalysis(videoResponse, "KCR");
  assert.equal(state.kind, "video");
  assert.equal(state.scope, "video");
  assert.equal(VIDEO_SCOPE_LABEL, "This video");
  assert.equal(state.target, "KCR");
  assert.equal(state.commentsAnalyzed, 120);
  assert.equal(state.mentions, 20);
});

test("distributions cover mentions only and add up to them", () => {
  const state = dashboardFromAnalysis(videoResponse, "KCR");
  assert.equal(sum(state.sentiment), state.mentions);
  assert.equal(sum(state.stance), state.mentions);
});

test("no share can exceed 100% (legacy no_political_stance is ignored)", () => {
  const state = dashboardFromAnalysis(videoResponse, "KCR");
  assert.equal(state.stance.noPoliticalStance, 2);
  for (const value of [...Object.values(state.sentiment), ...Object.values(state.stance)]) {
    assert.ok(value / state.mentions <= 1, `${value} / ${state.mentions}`);
  }
});

test("unsupported target: no metrics, the backend reason is shown", () => {
  const state = dashboardFromAnalysis(
    { ...videoResponse, target_summary: null,
      target_summary_unavailable_reason: "Unsupported target: …" },
    "Harish Rao",
  );
  assert.equal(state.kind, "unavailable");
  assert.equal(state.reason, "Unsupported target: …");
  assert.equal(state.target, "Harish Rao");
});

test("a summary that is not video-scoped is never displayed", () => {
  const state = dashboardFromAnalysis(
    { target_summary: { ...videoResponse.target_summary, scope: "all_stored_youtube" } },
    "KCR",
  );
  assert.equal(state.kind, "unavailable");
});

test("missing response or summary falls back to unavailable, not stored data", () => {
  assert.equal(dashboardFromAnalysis(undefined, "KCR").kind, "unavailable");
  assert.equal(dashboardFromAnalysis({}, "KCR").kind, "unavailable");
});

test("malformed counts are treated as zero", () => {
  const state = dashboardFromAnalysis(
    { target_summary: { ...videoResponse.target_summary,
      target_mentions: "x", comments_analyzed: -5,
      sentiment: {}, stance: { support: null } } },
    "KCR",
  );
  assert.equal(state.mentions, 0);
  assert.equal(state.commentsAnalyzed, 0);
  assert.equal(sum(state.stance), 0);
});
