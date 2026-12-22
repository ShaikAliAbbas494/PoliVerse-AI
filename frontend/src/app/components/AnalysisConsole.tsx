"use client";

import { useState } from "react";
import api from "../../api/backend";
import motion from "../compare/motion.module.css";
import { delay } from "../compare/components/ui";

const TARGETS = [
  "Revanth Reddy",
  "KCR",
  "BJP",
  "BRS",
  "Congress",
];

/**
 * The parts of the POST /youtube/fetch-comments response read by
 * this console and the dashboard (backend/app/routers/youtube_router.py).
 * Other fields pass through unchanged.
 */
export type FetchCommentsResponse = {
  video?: {
    id: number;
    youtube_video_id: string;
    title: string;
    channel_name: string;
  } | null;
  total_comments?: number;
  target_relevant_comments?: number;
  [field: string]: unknown;
};

type AnalysisConsoleProps = {
  target: string;
  onTargetChange: (target: string) => void;
  onAnalysisComplete: (
    data: FetchCommentsResponse,
    target: string
  ) => void;
};

export default function AnalysisConsole({
  target,
  onTargetChange,
  onAnalysisComplete,
}: AnalysisConsoleProps) {

  const [youtubeUrl, setYoutubeUrl] = useState("");
  const [loading, setLoading] = useState(false);

  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const handleAnalyze = async () => {

    const cleanTarget = target.trim();
    const cleanUrl = youtubeUrl.trim();

    setMessage("");
    setError("");

    if (!cleanTarget) {
      setError(
        "Please enter a political leader or party."
      );
      return;
    }

    if (!cleanUrl) {
      setError(
        "Please enter a YouTube video URL."
      );
      return;
    }

    setLoading(true);

    try {

      const response = await api.post(
        "/youtube/fetch-comments",
        {
          url: cleanUrl,
          target: cleanTarget,
        }
      );

      onAnalysisComplete(
        response.data,
        cleanTarget
      );

      setMessage(
        `${response.data.total_comments} comments fetched · ${response.data.target_relevant_comments ?? 0} mention ${cleanTarget}`
      );

      setYoutubeUrl("");

    } catch (err: unknown) {

      console.error(
        "YouTube analysis error:",
        err
      );

      // The backend's HTTPException detail is a fixed text; anything
      // else (no response, or a non-text detail) shows the default.
      const detail = (
        err as { response?: { data?: { detail?: unknown } } } | null
      )?.response?.data?.detail;

      setError(
        (typeof detail === "string" && detail) ||
          "Unable to analyze the YouTube video."
      );

    } finally {

      setLoading(false);

    }
  };


  return (
    <section
      id="console"
      className={`${motion.fadeUp} relative z-20 scroll-mt-24`}
      style={delay(380)}
    >
      <div className="overflow-hidden rounded-[24px] border border-[#263449] bg-gradient-to-b from-[#111B2B] to-[#0E1726] shadow-[0_30px_80px_-40px_rgba(0,0,0,0.9)]">

        {/* =========================================
            HEADER
        ========================================== */}

        <div className="flex flex-col justify-between gap-3 border-b border-[#263449] px-5 py-5 sm:px-6 md:flex-row md:items-center">

          <div className="flex items-center gap-3">

            <span className="flex h-10 w-10 items-center justify-center rounded-xl border border-[#263449] bg-[#162235] text-sm text-[#10B981]" aria-hidden="true">
              ⌕
            </span>

            <div>

              <div className="text-[10px] font-semibold uppercase tracking-[0.22em] text-[#10B981]">
                Analysis Console
              </div>

              <div className="mt-1 text-[15px] font-semibold text-[#F8FAFC]">
                Analyze political content and uncover public opinion.
              </div>

            </div>

          </div>


          <span className="inline-flex w-fit items-center gap-2 rounded-full border border-[#334155] bg-[#162235] px-3 py-1.5 text-[11px] font-medium text-[#94A3B8]">
            <span className="text-[#EF4444]" aria-hidden="true">▶</span>
            YouTube source
          </span>

        </div>


        {/* =========================================
            MAIN CONTROLS
        ========================================== */}

        <div className="grid gap-8 p-5 sm:p-6 md:p-7 lg:grid-cols-[1.05fr_0.95fr]">

          {/* =====================================
              POLITICAL TARGET
          ====================================== */}

          <div>

            <label className="mb-3 flex items-center gap-2 text-[10px] font-semibold uppercase tracking-[0.2em] text-[#64748B]">
              <span className="flex h-5 w-5 items-center justify-center rounded-full border border-[#334155] text-[10px] text-[#94A3B8]">1</span>
              Political Target
            </label>


            <div className="flex flex-wrap gap-2">

              {TARGETS.map((item) => (

                <button
                  key={item}
                  type="button"
                  onClick={() =>
                    onTargetChange(item)
                  }
                  aria-pressed={target === item}
                  className={`rounded-xl border px-4 py-2.5 text-[13px] font-medium transition-all duration-200 active:scale-[0.97] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/50 ${
                    target === item
                      ? "border-emerald-400/50 bg-[#10B981]/15 text-[#34D399] shadow-[0_0_20px_-8px_rgba(16,185,129,0.8)]"
                      : "border-[#263449] bg-[#0B1220] text-[#CBD5E1] hover:border-[#334155] hover:bg-[#162235] hover:text-[#F8FAFC]"
                  }`}
                >
                  {item}
                </button>

              ))}

            </div>


            {/* CUSTOM TARGET */}

            <div className="mt-4 flex items-center rounded-xl border border-[#263449] bg-[#0B1220] px-4 transition focus-within:border-emerald-400/60 focus-within:ring-4 focus-within:ring-emerald-400/10 hover:border-[#334155]">

              <span className="mr-3 whitespace-nowrap text-[11px] font-medium text-[#64748B]">
                Custom target:
              </span>

              <input
                value={target}
                onChange={(e) =>
                  onTargetChange(
                    e.target.value
                  )
                }
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    handleAnalyze();
                  }
                }}
                aria-label="Custom political target"
                className="w-full bg-transparent py-3 text-sm font-medium text-[#F8FAFC] outline-none placeholder:text-[#475569]"
                placeholder="Leader or political party..."
              />

            </div>

          </div>


          {/* =====================================
              YOUTUBE
          ====================================== */}

          <div>

            <label className="mb-3 flex items-center gap-2 text-[10px] font-semibold uppercase tracking-[0.2em] text-[#64748B]">
              <span className="flex h-5 w-5 items-center justify-center rounded-full border border-[#334155] text-[10px] text-[#94A3B8]">2</span>
              YouTube Video URL
            </label>


            <div className="flex flex-col gap-3 sm:flex-row">

              <div className="flex flex-1 items-center rounded-xl border border-[#263449] bg-[#0B1220] px-4 transition focus-within:border-emerald-400/60 focus-within:ring-4 focus-within:ring-emerald-400/10 hover:border-[#334155]">

                <span className="mr-3 text-xs text-[#EF4444]" aria-hidden="true">
                  ▶
                </span>

                <input
                  value={youtubeUrl}
                  onChange={(e) =>
                    setYoutubeUrl(
                      e.target.value
                    )
                  }
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      handleAnalyze();
                    }
                  }}
                  aria-label="YouTube video URL"
                  className="w-full bg-transparent py-3.5 text-[13px] text-[#F8FAFC] outline-none placeholder:text-[#475569]"
                  placeholder="Paste YouTube video URL..."
                />

              </div>


              <button
                type="button"
                onClick={handleAnalyze}
                disabled={loading}
                className="h-12 rounded-xl bg-[#10B981] px-6 text-[13px] font-semibold text-[#04120C] shadow-[0_0_0_1px_rgba(16,185,129,0.4),0_10px_30px_-10px_rgba(16,185,129,0.8)] transition duration-200 hover:bg-[#34D399] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-emerald-400/30 disabled:cursor-wait disabled:bg-[#10B981]/50 disabled:shadow-none sm:h-auto"
              >

                {loading ? (
                  <span className="flex items-center justify-center gap-2">

                    <span className="h-4 w-4 animate-spin rounded-full border-2 border-[#04120C]/30 border-t-[#04120C] motion-reduce:animate-none" />

                    Analyzing

                  </span>
                ) : (
                  <span className="flex items-center justify-center gap-2">
                    Analyze Video
                    <span aria-hidden="true">→</span>
                  </span>
                )}

              </button>

            </div>


            {/* ===================================
                MESSAGES
            ==================================== */}

            <div aria-live="polite">

              {message && (

                <div className="mt-3 rounded-xl border border-emerald-400/25 bg-emerald-400/[0.07] px-4 py-3 text-[13px] font-medium text-emerald-300">
                  ✓ {message}
                </div>

              )}

              {error && (

                <div role="alert" className="mt-3 rounded-xl border border-rose-400/25 bg-rose-500/[0.07] px-4 py-3 text-[13px] font-medium text-rose-300">
                  {error}
                </div>

              )}

            </div>

            {loading && (
              <div className="relative mt-3 h-1 overflow-hidden rounded-full bg-[#162235]">
                <span className={motion.progress} />
              </div>
            )}

          </div>

        </div>

      </div>

    </section>
  );
}
