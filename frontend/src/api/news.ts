import api from "./backend";
import { makeFixtureArticles } from "../lib/newsFixtures";
import {
  createFixtureNewsClient,
  createLiveNewsClient,
  NEWS_FETCH_TIMEOUT_MS,
  NEWS_LIST_TIMEOUT_MS,
  type FixtureScenario,
  type NewsClient,
} from "../lib/newsModel";

export * from "../lib/newsModel";

/* =============================================================
   NEWS API CLIENT
   -------------------------------------------------------------
   Types and rules: src/lib/newsModel.ts (mirrors
   backend/app/news_schemas.py).

   The backend /news endpoints are NOT connected yet, so
   NEWS_LIVE_API is false and getNewsClient() always returns the
   local fixture client: no request leaves the browser. When the
   backend is ready, flip the flag; createHttpNewsClient() talks
   only to the PoliVerse backend, never to GNews directly (the
   GNews key stays on the server).
============================================================= */

export const NEWS_LIVE_API = false;

/**
 * Live client over the shared axios instance. Response checks and
 * error mapping (429 cooldown/quota/budget, 503 storage, 502 provider,
 * network, timeout, malformed bodies) live in createLiveNewsClient so
 * they are unit-tested without axios or a network.
 *
 * The time limits are set per News request, not on the shared instance,
 * so the YouTube pages' long-running requests are not cut off.
 */
export function createHttpNewsClient(): NewsClient {
  return createLiveNewsClient({
    post: (url, body) => api.post(url, body, { timeout: NEWS_FETCH_TIMEOUT_MS }),
    get: (url, params) => api.get(url, { params, timeout: NEWS_LIST_TIMEOUT_MS }),
  });
}

export function getNewsClient(scenario: FixtureScenario = "default"): NewsClient {
  if (NEWS_LIVE_API) {
    return createHttpNewsClient();
  }
  return createFixtureNewsClient(makeFixtureArticles, { scenario });
}
