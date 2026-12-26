// Unit tests for src/lib/analysisJob.ts (background YouTube analysis jobs).
// Run: npm test   (Node's built-in test runner; no extra packages)

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  DEFAULT_JOB_FAILURE,
  DEFAULT_SUBMIT_ERROR,
  JOB_LOST_MESSAGE,
  JOB_STORAGE_KEY,
  MAX_POLL_FAILURES,
  POLL_DELAYS_MS,
  SERVER_UNREACHABLE_MESSAGE,
  followAnalysisJob,
  httpStatusOf,
  isFinalStatus,
  jobFailureMessage,
  parseStoredJob,
  pollDelayMs,
  progressLabel,
  progressPercent,
  requestErrorMessage,
  serializeStoredJob,
  submitAnalysisJob,
  submittedJobToFollow,
} from "../src/lib/analysisJob.ts";

const JOB_ID = "0123456789abcdef0123456789abcdef";

function job(overrides = {}) {
  return {
    job_id: JOB_ID,
    status: "running",
    stage: "analyzing",
    video_id: "abcdefghijk",
    target: "KCR",
    video: null,
    total_comments: 1200,
    processed_comments: 340,
    saved_comments: 300,
    queue_position: null,
    error: null,
    ...overrides,
  };
}

function httpError(status, detail) {
  return { response: { status, data: detail === undefined ? {} : { detail } } };
}

/** Fake client: answers GETs from a script of responses / errors. */
function scriptedClient(script) {
  const requests = [];
  return {
    requests,
    async get(url) {
      requests.push(url);
      if (!script.length) {
        throw new Error(`unexpected request ${url}`);
      }
      const next = script.shift();
      if (next instanceof Error || next.response) {
        throw next;
      }
      return { data: next };
    },
  };
}

function recorder() {
  const delays = [];
  return { delays, sleep: async (ms) => { delays.push(ms); } };
}

/* ---------------- sessionStorage format ---------------- */

test("stored jobs round-trip", () => {
  const stored = { jobId: JOB_ID, target: "Revanth Reddy" };
  assert.deepEqual(parseStoredJob(serializeStoredJob(stored)), stored);
  assert.equal(JOB_STORAGE_KEY, "poliverse.youtubeAnalysisJob");
});

test("missing or malformed stored jobs are ignored", () => {
  for (const raw of [
    null, undefined, "", "not json", "null", "42", "[]",
    JSON.stringify({ jobId: "short", target: "KCR" }),
    JSON.stringify({ jobId: JOB_ID.toUpperCase(), target: "KCR" }),
    JSON.stringify({ jobId: `${JOB_ID}/result`, target: "KCR" }),
    JSON.stringify({ jobId: JOB_ID }),
    JSON.stringify({ jobId: JOB_ID, target: "   " }),
    JSON.stringify({ jobId: JOB_ID, target: 7 }),
    JSON.stringify({ jobId: JOB_ID, target: "x".repeat(201) }),
  ]) {
    assert.equal(parseStoredJob(raw), null, String(raw));
  }
});

/* ---------------- status helpers ---------------- */

test("final statuses", () => {
  assert.deepEqual(
    ["queued", "running", "completed", "failed", "interrupted"].map(isFinalStatus),
    [false, false, true, true, true],
  );
});

test("polling slows down to every 3 seconds", () => {
  assert.deepEqual(POLL_DELAYS_MS, [1000, 2000, 3000]);
  assert.deepEqual([0, 1, 2, 3, 50, -1].map(pollDelayMs), [1000, 2000, 3000, 3000, 3000, 1000]);
});

test("progress labels describe each stage", () => {
  assert.equal(progressLabel(job({ status: "queued", stage: null, queue_position: 3 })),
    "Waiting in the queue (position 3)…");
  assert.equal(progressLabel(job({ status: "queued", stage: null, queue_position: 1 })), "Waiting to start…");
  assert.equal(progressLabel(job({ stage: null })), "Fetching the video and its comments…");
  assert.equal(progressLabel(job({ stage: "fetching" })), "Fetching the video and its comments…");
  assert.equal(progressLabel(job({ stage: "waiting" })),
    "Waiting for another analysis of this video to finish…");
  assert.equal(progressLabel(job()), "Analyzing 340 of 1,200 comments");
  assert.equal(progressLabel(job({ total_comments: 0 })), "Analyzing comments…");
  assert.equal(progressLabel(job({ stage: "summarizing" })), "Building the summary…");
  assert.equal(progressLabel(job({ status: "completed", stage: null })), "");
});

test("progress percentage only while comments are analysed", () => {
  assert.equal(progressPercent(job()), 28);
  assert.equal(progressPercent(job({ processed_comments: 1200 })), 100);
  assert.equal(progressPercent(job({ processed_comments: 5000 })), 100);
  assert.equal(progressPercent(job({ stage: "fetching" })), null);
  assert.equal(progressPercent(job({ total_comments: null })), null);
  assert.equal(progressPercent(job({ total_comments: 0 })), null);
  assert.equal(progressPercent(job({ status: "queued" })), null);
});

test("failure messages come from the job, with a default", () => {
  const message = "Comments are disabled for this video, so it cannot be analysed.";
  assert.equal(jobFailureMessage(job({ status: "failed", error: { code: "comments_disabled", message } })), message);
  assert.equal(jobFailureMessage(job({ status: "failed", error: null })), DEFAULT_JOB_FAILURE);
  assert.equal(jobFailureMessage(job({ status: "failed", error: { code: "x", message: "" } })), DEFAULT_JOB_FAILURE);
});

test("request errors show the backend's fixed detail or a fallback", () => {
  assert.equal(requestErrorMessage(httpError(400, "Invalid YouTube URL"), DEFAULT_SUBMIT_ERROR), "Invalid YouTube URL");
  assert.equal(requestErrorMessage(httpError(429, "Too many analyses are waiting. Please try again in a minute."),
    DEFAULT_SUBMIT_ERROR), "Too many analyses are waiting. Please try again in a minute.");
  assert.equal(requestErrorMessage(httpError(422, [{ msg: "field required" }]), DEFAULT_SUBMIT_ERROR),
    DEFAULT_SUBMIT_ERROR);
  assert.equal(requestErrorMessage(new Error("Network Error"), DEFAULT_SUBMIT_ERROR), DEFAULT_SUBMIT_ERROR);
  assert.equal(requestErrorMessage(null, DEFAULT_SUBMIT_ERROR), DEFAULT_SUBMIT_ERROR);
  assert.equal(httpStatusOf(httpError(404)), 404);
  assert.equal(httpStatusOf(new Error("Network Error")), undefined);
});

/* ---------------- following a job ---------------- */

test("polls until completed, reports every update, then fetches the result", async () => {
  const result = { total_comments: 3, target_summary: null };
  const client = scriptedClient([
    job({ status: "queued", stage: null, queue_position: 1, processed_comments: 0 }),
    job({ processed_comments: 1 }),
    job({ processed_comments: 2 }),
    job({ processed_comments: 3 }),
    job({ status: "completed", stage: null, processed_comments: 3 }),
    result,
  ]);
  const { delays, sleep } = recorder();
  const updates = [];
  const outcome = await followAnalysisJob({
    client, jobId: JOB_ID, isCancelled: () => false, sleep, onUpdate: (j) => updates.push(j.status),
  });
  assert.equal(outcome.kind, "completed");
  assert.deepEqual(outcome.result, result);
  assert.deepEqual(updates, ["queued", "running", "running", "running", "completed"]);
  assert.deepEqual(delays, [1000, 2000, 3000, 3000]);              // no wait after the final status
  assert.deepEqual(client.requests.slice(-2), [`/youtube/jobs/${JOB_ID}`, `/youtube/jobs/${JOB_ID}/result`]);
});

test("failed and interrupted jobs give their message and no result request", async () => {
  for (const status of ["failed", "interrupted"]) {
    const error = { code: "interrupted", message: "The server stopped while this analysis was running." };
    const client = scriptedClient([job({ status, stage: null, error })]);
    const outcome = await followAnalysisJob({ client, jobId: JOB_ID, isCancelled: () => false, sleep: async () => {} });
    assert.deepEqual(outcome, { kind: "failed", message: error.message, job: job({ status, stage: null, error }) });
    assert.equal(client.requests.length, 1);
  }
});

test("a lost job (404) is reported, during polling or for the result", async () => {
  const polling = await followAnalysisJob({
    client: scriptedClient([httpError(404, "Job not found.")]), jobId: JOB_ID,
    isCancelled: () => false, sleep: async () => {},
  });
  assert.deepEqual(polling, { kind: "lost", message: JOB_LOST_MESSAGE });

  const result = await followAnalysisJob({
    client: scriptedClient([job({ status: "completed", stage: null }), httpError(404)]), jobId: JOB_ID,
    isCancelled: () => false, sleep: async () => {},
  });
  assert.deepEqual(result, { kind: "lost", message: JOB_LOST_MESSAGE });
});

test("temporary failures are retried; too many in a row give up", async () => {
  const recovered = await followAnalysisJob({
    client: scriptedClient([new Error("Network Error"), httpError(502), job({ status: "completed", stage: null }), {}]),
    jobId: JOB_ID, isCancelled: () => false, sleep: async () => {},
  });
  assert.equal(recovered.kind, "completed");

  const failing = Array.from({ length: MAX_POLL_FAILURES }, () => new Error("Network Error"));
  const client = scriptedClient(failing);
  const { delays, sleep } = recorder();
  const outcome = await followAnalysisJob({ client, jobId: JOB_ID, isCancelled: () => false, sleep });
  assert.deepEqual(outcome, { kind: "unreachable", message: SERVER_UNREACHABLE_MESSAGE });
  assert.equal(client.requests.length, MAX_POLL_FAILURES);
  assert.equal(delays.length, MAX_POLL_FAILURES - 1);
});

test("the failure counter resets after a successful poll", async () => {
  const script = [];
  for (let round = 0; round < 3; round += 1) {
    for (let n = 0; n < MAX_POLL_FAILURES - 1; n += 1) script.push(new Error("Network Error"));
    script.push(job());
  }
  script.push(job({ status: "completed", stage: null }), { ok: true });
  const outcome = await followAnalysisJob({
    client: scriptedClient(script), jobId: JOB_ID, isCancelled: () => false, sleep: async () => {},
  });
  assert.equal(outcome.kind, "completed");
});

test("cancelling stops polling without further requests or updates", async () => {
  let cancelled = false;
  const updates = [];
  const client = scriptedClient([job(), job(), job()]);
  const outcome = await followAnalysisJob({
    client, jobId: JOB_ID, isCancelled: () => cancelled,
    onUpdate: (j) => updates.push(j.status),
    sleep: async () => { cancelled = true; },                    // e.g. the component unmounts
  });
  assert.deepEqual(outcome, { kind: "cancelled" });
  assert.equal(client.requests.length, 1);
  assert.deepEqual(updates, ["running"]);

  const never = scriptedClient([]);
  assert.deepEqual(
    await followAnalysisJob({ client: never, jobId: JOB_ID, isCancelled: () => true, sleep: async () => {} }),
    { kind: "cancelled" },
  );
  assert.equal(never.requests.length, 0);
});

test("a response arriving after cancellation is ignored", async () => {
  let cancelled = false;
  const updates = [];
  const client = {
    async get() { cancelled = true; return { data: job({ status: "completed", stage: null }) }; },
  };
  const outcome = await followAnalysisJob({
    client, jobId: JOB_ID, isCancelled: () => cancelled, onUpdate: (j) => updates.push(j), sleep: async () => {},
  });
  assert.deepEqual(outcome, { kind: "cancelled" });
  assert.deepEqual(updates, []);
});

test("the job ID is URL-encoded in requests", async () => {
  const client = scriptedClient([httpError(404)]);
  await followAnalysisJob({ client, jobId: "a/b?c", isCancelled: () => false, sleep: async () => {} });
  assert.deepEqual(client.requests, ["/youtube/jobs/a%2Fb%3Fc"]);
});

/* ---------------- submitting a job ---------------- */

/** Fake client whose POST resolves or rejects when the test says so. */
function deferredClient() {
  let settle;
  const posts = [];
  return {
    posts,
    post(url, body) {
      posts.push({ url, body });
      return new Promise((resolve, reject) => { settle = { resolve, reject }; });
    },
    respond(data) { settle.resolve({ data }); },
    fail(error) { settle.reject(error); },
  };
}

function submission(client, active) {
  const stored = [];
  const promise = submitAnalysisJob({
    client, url: "https://www.youtube.com/watch?v=abcdefghijk", target: "KCR",
    isActive: () => active.value, store: (s) => stored.push(s),
  });
  return { promise, stored };
}

test("a submission stores the job and returns it", async () => {
  const client = deferredClient();
  const active = { value: true };
  const { promise, stored } = submission(client, active);
  assert.deepEqual(client.posts, [{ url: "/youtube/jobs",
    body: { url: "https://www.youtube.com/watch?v=abcdefghijk", target: "KCR" } }]);
  client.respond(job({ status: "queued", stage: null }));
  const outcome = await promise;
  assert.equal(outcome.kind, "submitted");
  assert.deepEqual(outcome.stored, { jobId: JOB_ID, target: "KCR" });
  assert.deepEqual(stored, [{ jobId: JOB_ID, target: "KCR" }]);
});

test("a duplicate keeps the running job's own target", async () => {
  const client = deferredClient();
  const { promise, stored } = submission(client, { value: true });
  client.respond(job({ status: "running", target: "K.C.R", duplicate: true }));
  assert.deepEqual((await promise).stored, { jobId: JOB_ID, target: "K.C.R" });
  assert.deepEqual(stored, [{ jobId: JOB_ID, target: "K.C.R" }]);
});

test("unmounting before the submission returns stores nothing and starts no polling", async () => {
  const client = deferredClient();
  const active = { value: true };
  const { promise, stored } = submission(client, active);
  active.value = false;                                         // the component unmounts
  client.respond(job({ status: "queued", stage: null }));
  assert.deepEqual(await promise, { kind: "cancelled" });
  assert.deepEqual(stored, []);                                 // no sessionStorage write
});

test("unmounting before a failed submission returns reports nothing", async () => {
  const client = deferredClient();
  const active = { value: true };
  const { promise, stored } = submission(client, active);
  active.value = false;
  client.fail(httpError(429, "Too many analyses are waiting. Please try again in a minute."));
  assert.deepEqual(await promise, { kind: "cancelled" });
  assert.deepEqual(stored, []);
});

test("failed submissions give the backend's fixed text or the default", async () => {
  for (const [error, message] of [
    [httpError(400, "Invalid YouTube URL"), "Invalid YouTube URL"],
    [httpError(429, "Too many analyses are waiting. Please try again in a minute."),
      "Too many analyses are waiting. Please try again in a minute."],
    [new Error("Network Error"), DEFAULT_SUBMIT_ERROR],
  ]) {
    const client = deferredClient();
    const { promise, stored } = submission(client, { value: true });
    client.fail(error);
    const outcome = await promise;
    assert.equal(outcome.kind, "error");
    assert.equal(outcome.message, message);
    assert.deepEqual(stored, []);
  }
});

test("an unexpected submission response is not stored", async () => {
  for (const data of [{}, null, job({ job_id: "not-a-job-id" })]) {
    const client = deferredClient();
    const { promise, stored } = submission(client, { value: true });
    client.respond(data);
    const outcome = await promise;
    assert.equal(outcome.kind, "error");
    assert.equal(outcome.message, DEFAULT_SUBMIT_ERROR);
    assert.deepEqual(stored, []);
  }
});

test("a valid job with a target over 200 characters is stored and followed", async () => {
  const longTarget = "Regional Leader ".repeat(16).trim();            // 255 characters
  assert.ok(longTarget.length > 200);
  const client = deferredClient();
  const { promise, stored } = submission(client, { value: true });
  client.respond(job({ status: "queued", stage: null, target: longTarget }));
  const outcome = await promise;
  assert.equal(outcome.kind, "submitted");
  assert.deepEqual(outcome.stored, { jobId: JOB_ID, target: longTarget });
  assert.deepEqual(stored, [{ jobId: JOB_ID, target: longTarget }]);

  // Polling starts normally for that job.
  const gets = [];
  const followed = await followAnalysisJob({
    client: {
      get: async (url) => {
        gets.push(url);
        return { data: url.endsWith("/result") ? { total_comments: 0 } : job({ status: "completed", target: longTarget }) };
      },
    },
    jobId: outcome.stored.jobId,
    isCancelled: () => false,
    onUpdate: () => {},
    sleep: async () => {},
  });
  assert.equal(followed.kind, "completed");
  assert.deepEqual(gets, [`/youtube/jobs/${JOB_ID}`, `/youtube/jobs/${JOB_ID}/result`]);

  // Restoring after a reload keeps its 200-character limit.
  assert.equal(parseStoredJob(serializeStoredJob(outcome.stored)), null);
});

test("submitted job responses: job ID checked, target falls back to the request's", () => {
  assert.deepEqual(submittedJobToFollow({ job_id: JOB_ID, target: "K.C.R" }, "KCR"), { jobId: JOB_ID, target: "K.C.R" });
  assert.deepEqual(submittedJobToFollow({ job_id: JOB_ID }, "KCR"), { jobId: JOB_ID, target: "KCR" });
  assert.deepEqual(submittedJobToFollow({ job_id: JOB_ID, target: "  " }, "KCR"), { jobId: JOB_ID, target: "KCR" });
  for (const data of [null, undefined, "x", {}, { job_id: 5 }, { job_id: "not-a-job-id" },
    { job_id: JOB_ID.toUpperCase() }, { job_id: JOB_ID + "0" }]) {
    assert.equal(submittedJobToFollow(data, "KCR"), null);
  }
});

/* ---------------- result request retries ---------------- */

/** Client whose status says completed; result requests follow the script. */
function resultClient(script) {
  const calls = [];
  let n = 0;
  return {
    calls,
    get: async (url) => {
      calls.push(url);
      if (!url.endsWith("/result")) {
        return { data: job({ status: "completed" }) };
      }
      const step = script[Math.min(n++, script.length - 1)];
      if (step instanceof Error || (typeof step === "object" && step !== null && "response" in step)) {
        throw step;                                     // a network error or an HTTP error (httpError)
      }
      return { data: step };
    },
  };
}

function followResult(client, extra = {}) {
  const sleeps = [];
  return {
    sleeps,
    promise: followAnalysisJob({
      client, jobId: JOB_ID, isCancelled: () => false, onUpdate: () => {},
      sleep: async (ms) => { sleeps.push(ms); }, ...extra,
    }),
  };
}

const RESULT_URL = `/youtube/jobs/${JOB_ID}/result`;

test("a failed result request is retried and the second one succeeds", async () => {
  const client = resultClient([new Error("Network Error"), { total_comments: 7 }]);
  const { promise, sleeps } = followResult(client);
  const outcome = await promise;
  assert.equal(outcome.kind, "completed");
  assert.deepEqual(outcome.result, { total_comments: 7 });
  assert.deepEqual(client.calls, [`/youtube/jobs/${JOB_ID}`, RESULT_URL, RESULT_URL]);
  assert.equal(sleeps.length, 1);                        // waited before retrying
});

test("result requests give up after the same failure budget as status polling", async () => {
  const client = resultClient([httpError(502, "Bad Gateway")]);
  const { promise, sleeps } = followResult(client);
  assert.deepEqual(await promise, { kind: "unreachable", message: SERVER_UNREACHABLE_MESSAGE });
  assert.equal(client.calls.filter((url) => url === RESULT_URL).length, MAX_POLL_FAILURES);
  assert.equal(sleeps.length, MAX_POLL_FAILURES - 1);
});

test("a 404 result request ends at once, even after a transient failure", async () => {
  for (const script of [[httpError(404, "Job not found")], [new Error("Network Error"), httpError(404, "Job not found")]]) {
    const client = resultClient(script);
    const { promise } = followResult(client);
    assert.deepEqual(await promise, { kind: "lost", message: JOB_LOST_MESSAGE });
    assert.equal(client.calls.filter((url) => url === RESULT_URL).length, script.length);
  }
});

test("cancelling while a result request is retried stops without updates", async () => {
  let cancelled = false;
  const client = resultClient([new Error("Network Error"), { total_comments: 1 }]);
  const { promise } = followResult(client, {
    isCancelled: () => cancelled,
    sleep: async () => { cancelled = true; },            // the component unmounts while waiting
  });
  assert.deepEqual(await promise, { kind: "cancelled" });
  assert.equal(client.calls.filter((url) => url === RESULT_URL).length, 1);
});
