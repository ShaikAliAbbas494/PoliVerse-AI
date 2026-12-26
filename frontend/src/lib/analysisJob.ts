/* =========================================================
   Background YouTube analysis jobs (frontend side)

   The backend runs an analysis as a job (backend/app/routers/
   youtube_router.py, app/services/youtube_jobs.py):

     POST /youtube/jobs              -> 202 (or 200 for a duplicate)
     GET  /youtube/jobs/{id}         -> status and progress
     GET  /youtube/jobs/{id}/result  -> the fetch-comments response

   Job state lives in the API's memory: after an API restart (or 30
   minutes after the job finished) the job is gone (404). Analyses
   that were already saved are kept and reused by a new submission.

   Everything here is free of React and the browser, so it can be
   tested with Node's test runner (tests/analysisJob.test.mjs).
   ========================================================= */

export type JobStatus =
  | "queued"
  | "running"
  | "completed"
  | "failed"
  | "interrupted";

export type AnalysisJob = {
  job_id: string;
  status: JobStatus;
  stage: string | null;
  video_id: string;
  target: string;
  video: { youtube_video_id: string; title: string } | null;
  total_comments: number | null;
  processed_comments: number;
  saved_comments: number;
  queue_position: number | null;
  error: { code: string; message: string } | null;
  duplicate?: boolean;
};

/** The job being followed, kept in sessionStorage across reloads. */
export type StoredJob = { jobId: string; target: string };

export const JOB_STORAGE_KEY = "poliverse.youtubeAnalysisJob";

/** Poll quickly at first, then every 3 seconds. */
export const POLL_DELAYS_MS = [1000, 2000, 3000];

/** Consecutive failed status requests before giving up. */
export const MAX_POLL_FAILURES = 5;

export const DEFAULT_SUBMIT_ERROR = "Unable to analyze the YouTube video.";

export const JOB_LOST_MESSAGE =
  "This analysis is no longer available because it expired or the server restarted. " +
  "Comments analysed so far are saved, so analysing the video again is faster.";

export const SERVER_UNREACHABLE_MESSAGE =
  "Lost contact with the server. Reload the page to check the analysis again.";

export const DEFAULT_JOB_FAILURE = "The analysis could not be completed. Please try again.";

const JOB_ID = /^[0-9a-f]{32}$/;
const MAX_TARGET_LENGTH = 200;

/* ---------------- sessionStorage format ---------------- */

export function serializeStoredJob(job: StoredJob): string {
  return JSON.stringify({ jobId: job.jobId, target: job.target });
}

/** The stored job, or null for anything missing or malformed. */
export function parseStoredJob(raw: string | null | undefined): StoredJob | null {
  if (!raw) {
    return null;
  }
  try {
    const value: unknown = JSON.parse(raw);
    if (typeof value !== "object" || value === null) {
      return null;
    }
    const { jobId, target } = value as { jobId?: unknown; target?: unknown };
    if (
      typeof jobId !== "string" ||
      !JOB_ID.test(jobId) ||
      typeof target !== "string" ||
      !target.trim() ||
      target.length > MAX_TARGET_LENGTH
    ) {
      return null;
    }
    return { jobId, target };
  } catch {
    return null;
  }
}

/**
 * The job to follow from a POST /youtube/jobs response, or null when
 * it has no valid job ID. Unlike parseStoredJob there is no target
 * length limit: the backend accepted and queued the job, so it must
 * be followed whatever the target's length (a saved job with a very
 * long target is still not restored after a reload).
 */
export function submittedJobToFollow(data: unknown, fallbackTarget: string): StoredJob | null {
  if (typeof data !== "object" || data === null) {
    return null;
  }
  const { job_id: jobId, target } = data as { job_id?: unknown; target?: unknown };
  if (typeof jobId !== "string" || !JOB_ID.test(jobId)) {
    return null;
  }
  return {
    jobId,
    target: typeof target === "string" && target.trim() ? target : fallbackTarget,
  };
}

/* ---------------- status helpers ---------------- */

export function isFinalStatus(status: JobStatus): boolean {
  return status === "completed" || status === "failed" || status === "interrupted";
}

export function pollDelayMs(attempt: number): number {
  return POLL_DELAYS_MS[Math.min(Math.max(attempt, 0), POLL_DELAYS_MS.length - 1)];
}

const numberFormat = new Intl.NumberFormat("en-US");

/** One line describing what the job is doing now. */
export function progressLabel(job: AnalysisJob): string {
  if (job.status === "queued") {
    return job.queue_position && job.queue_position > 1
      ? `Waiting in the queue (position ${job.queue_position})…`
      : "Waiting to start…";
  }
  if (job.status !== "running") {
    return "";
  }
  switch (job.stage) {
    case "waiting":
      return "Waiting for another analysis of this video to finish…";
    case "analyzing":
      if (job.total_comments) {
        return `Analyzing ${numberFormat.format(job.processed_comments)} of ${numberFormat.format(job.total_comments)} comments`;
      }
      return "Analyzing comments…";
    case "summarizing":
      return "Building the summary…";
    default:
      return "Fetching the video and its comments…";
  }
}

/** Percentage while comments are analysed; null when unknown. */
export function progressPercent(job: AnalysisJob): number | null {
  if (job.status !== "running" || job.stage !== "analyzing" || !job.total_comments) {
    return null;
  }
  const percent = (job.processed_comments / job.total_comments) * 100;
  return Math.min(100, Math.max(0, Math.round(percent)));
}

export function jobFailureMessage(job: AnalysisJob): string {
  const message = job.error?.message;
  return typeof message === "string" && message ? message : DEFAULT_JOB_FAILURE;
}

/* ---------------- HTTP errors (axios-shaped) ---------------- */

type HttpError = { response?: { status?: unknown; data?: { detail?: unknown } } } | null;

export function httpStatusOf(error: unknown): number | undefined {
  const status = (error as HttpError)?.response?.status;
  return typeof status === "number" ? status : undefined;
}

/**
 * The backend's HTTPException detail is a fixed text; anything else
 * (no response, or a non-text detail) shows the fallback.
 */
export function requestErrorMessage(error: unknown, fallback: string): string {
  const detail = (error as HttpError)?.response?.data?.detail;
  return (typeof detail === "string" && detail) || fallback;
}

/* ---------------- submitting a job ---------------- */

export type SubmitClient = {
  post: (url: string, body: unknown) => Promise<{ data: unknown }>;
};

export type SubmitOutcome =
  | { kind: "submitted"; job: AnalysisJob; stored: StoredJob }
  | { kind: "error"; message: string; error: unknown }
  | { kind: "cancelled" };

export type SubmitOptions = {
  client: SubmitClient;
  url: string;
  target: string;
  /** False once the caller is gone (e.g. the component unmounted). */
  isActive: () => boolean;
  /** Saves the job to follow (sessionStorage); only called when active. */
  store: (stored: StoredJob) => void;
};

/**
 * POST /youtube/jobs. When the caller is no longer active by the time
 * the response (or the error) arrives, nothing is stored and
 * "cancelled" is returned, so no polling starts for a component that
 * is gone. A duplicate returns the job already running for this video
 * and (resolved) target, so the job's own target is kept.
 */
export async function submitAnalysisJob({
  client,
  url,
  target,
  isActive,
  store,
}: SubmitOptions): Promise<SubmitOutcome> {
  let data: unknown;
  try {
    data = (await client.post("/youtube/jobs", { url, target })).data;
  } catch (error) {
    if (!isActive()) {
      return { kind: "cancelled" };
    }
    return { kind: "error", message: requestErrorMessage(error, DEFAULT_SUBMIT_ERROR), error };
  }
  if (!isActive()) {
    return { kind: "cancelled" };
  }
  const stored = submittedJobToFollow(data, target);
  if (!stored) {
    return { kind: "error", message: DEFAULT_SUBMIT_ERROR, error: new Error("unexpected job response") };
  }
  store(stored);
  return { kind: "submitted", job: data as AnalysisJob, stored };
}

/* ---------------- following a job ---------------- */

export type JobClient = {
  get: (url: string) => Promise<{ data: unknown }>;
};

export type JobOutcome<Result> =
  | { kind: "completed"; result: Result; job: AnalysisJob }
  | { kind: "failed"; message: string; job: AnalysisJob }
  | { kind: "lost"; message: string }
  | { kind: "unreachable"; message: string }
  | { kind: "cancelled" };

export type FollowOptions = {
  client: JobClient;
  jobId: string;
  /** True once the caller no longer wants updates (e.g. unmounted). */
  isCancelled: () => boolean;
  onUpdate?: (job: AnalysisJob) => void;
  sleep?: (ms: number) => Promise<void>;
};

const realSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/**
 * Poll the job until it is final, then fetch the result.
 *
 * - completed: the result (same body as POST /youtube/fetch-comments);
 * - failed / interrupted: the job's fixed error message;
 * - 404 (expired or server restarted): "lost";
 * - MAX_POLL_FAILURES failed requests in a row: "unreachable" (the
 *   caller keeps the stored job so a reload can try again);
 * - isCancelled(): stops without further requests or updates.
 */
export async function followAnalysisJob<Result>({
  client,
  jobId,
  isCancelled,
  onUpdate,
  sleep = realSleep,
}: FollowOptions): Promise<JobOutcome<Result>> {
  const path = `/youtube/jobs/${encodeURIComponent(jobId)}`;
  let attempt = 0;
  let failures = 0;

  while (!isCancelled()) {
    let job: AnalysisJob;
    try {
      job = (await client.get(path)).data as AnalysisJob;
    } catch (error) {
      if (isCancelled()) {
        break;
      }
      if (httpStatusOf(error) === 404) {
        return { kind: "lost", message: JOB_LOST_MESSAGE };
      }
      failures += 1;
      if (failures >= MAX_POLL_FAILURES) {
        return { kind: "unreachable", message: SERVER_UNREACHABLE_MESSAGE };
      }
      await sleep(pollDelayMs(attempt++));
      continue;
    }
    if (isCancelled()) {
      break;
    }
    failures = 0;
    onUpdate?.(job);

    if (job.status === "completed") {
      // The result is kept on the server, so a failed request is
      // retried with the same budget as status polling; 404 (expired
      // or restarted) ends at once.
      let resultFailures = 0;
      while (!isCancelled()) {
        try {
          const result = (await client.get(`${path}/result`)).data as Result;
          return isCancelled() ? { kind: "cancelled" } : { kind: "completed", result, job };
        } catch (error) {
          if (isCancelled()) {
            break;
          }
          if (httpStatusOf(error) === 404) {
            return { kind: "lost", message: JOB_LOST_MESSAGE };
          }
          resultFailures += 1;
          if (resultFailures >= MAX_POLL_FAILURES) {
            return { kind: "unreachable", message: SERVER_UNREACHABLE_MESSAGE };
          }
          await sleep(pollDelayMs(attempt++));
        }
      }
      return { kind: "cancelled" };
    }
    if (isFinalStatus(job.status)) {
      return { kind: "failed", message: jobFailureMessage(job), job };
    }
    await sleep(pollDelayMs(attempt++));
  }
  return { kind: "cancelled" };
}
