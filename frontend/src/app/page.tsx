"use client";

import Image from "next/image";
import { useEffect, useState } from "react";
import {
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
} from "recharts";

import api from "../api/backend";
import { findTarget } from "../lib/targets";
import {
  EMPTY_DASHBOARD,
  VIDEO_SCOPE_LABEL,
  dashboardFromAnalysis,
  type DashboardState,
} from "../lib/dashboardSummary";

import motion from "./compare/motion.module.css";
import {
  AnimatedNumber,
  usePrefersReducedMotion,
} from "./compare/components/motion";
import {
  Badge,
  ChartTooltip,
  Panel,
  delay,
} from "./compare/components/ui";

import Navbar, { type ApiStatus } from "./components/Navbar";
import Hero from "./components/Hero";
import AnalysisConsole, {
  type FetchCommentsResponse,
} from "./components/AnalysisConsole";
import CivicPanels from "./components/CivicPanels";
import MethodologyFlow from "./components/MethodologyFlow";
import SystemArchitecture from "./components/SystemArchitecture";
import ReportButton from "./components/ReportButton";

type SentimentData = {
  target: string;
  total_analyzed: number;
  positive: number;
  neutral: number;
  negative: number;
};

type StanceData = {
  target: string;
  total_analyzed: number;
  support: number;
  oppose: number;
  neutral: number;
  uncertain: number;
  no_political_stance: number;
  not_analyzed?: number;
};

type VideoData = {
  id: number;
  youtube_video_id: string;
  title: string;
  channel_name: string;
};

export default function Home() {
  const [target, setTarget] = useState("Revanth Reddy");

  const [video, setVideo] =
    useState<VideoData | null>(null);

  const [apiOnline, setApiOnline] =
    useState(false);

  const [loading, setLoading] =
    useState(true);

  // Metrics of the video analysed in THIS session only.
  // Starts empty: previously stored videos are never shown.
  const [dashboard, setDashboard] =
    useState<DashboardState>(EMPTY_DASHBOARD);

  const metrics =
    dashboard.kind === "video" ? dashboard : null;

  const sentiment: SentimentData | null = metrics
    ? {
        target: metrics.target,
        total_analyzed: metrics.mentions,
        positive: metrics.sentiment.positive,
        neutral: metrics.sentiment.neutral,
        negative: metrics.sentiment.negative,
      }
    : null;

  const stance: StanceData | null = metrics
    ? {
        target: metrics.target,
        total_analyzed: metrics.mentions,
        support: metrics.stance.support,
        oppose: metrics.stance.oppose,
        neutral: metrics.stance.neutral,
        uncertain: metrics.stance.uncertain,
        no_political_stance: metrics.stance.noPoliticalStance,
        not_analyzed: metrics.stance.notAnalyzed,
      }
    : null;

  const commentsAnalyzed =
    metrics?.commentsAnalyzed ?? 0;

  /* =====================================================
     LOAD DASHBOARD (API status only)
  ===================================================== */
  // No metrics are loaded here: the dashboard stays empty
  // until a video is analysed in this session.

  /* =====================================================
     INITIAL LOAD
  ===================================================== */
  // `loading` starts as true; state is set only when the
  // status request settles (never synchronously in the effect).

  useEffect(() => {
    api
      .get("/status")
      .then((statusResponse) => {
        setApiOnline(
          statusResponse.data?.status === "Running"
        );
      })
      .catch((error) => {
        console.error(
          "API status error:",
          error
        );

        setApiOnline(false);
      })
      .finally(() => {
        setLoading(false);
      });
  }, []);

  /* =====================================================
     TARGET CHANGE
  ===================================================== */

  const handleTargetChange = (
    newTarget: string
  ) => {
    setTarget(newTarget);

    // The previous video's metrics belong to the previous
    // target: clear them until the video is analysed again.
    setVideo(null);
    setDashboard(EMPTY_DASHBOARD);
  };

  /* =====================================================
     ANALYSIS COMPLETE
  ===================================================== */

  const handleAnalysisComplete = async (
    data: FetchCommentsResponse,
    analyzedTarget: string
  ) => {
    // -----------------------------------------------------
    // Set selected target
    // -----------------------------------------------------

    setTarget(analyzedTarget);

    // -----------------------------------------------------
    // Set analyzed video
    // -----------------------------------------------------

    setVideo(
      data?.video || null
    );

    // =====================================================
    // METRICS FOR THIS VIDEO ONLY
    // =====================================================
    // Uses the backend "target_summary" (comments analyzed,
    // comments mentioning the target, and sentiment / stance
    // over the mentions). See src/lib/dashboardSummary.ts.

    setDashboard(
      dashboardFromAnalysis(data, analyzedTarget)
    );
  };

  /* =====================================================
     SENTIMENT VALUES
  ===================================================== */

  const total =
    sentiment?.total_analyzed || 0;

  const positive =
    sentiment?.positive || 0;

  const neutral =
    sentiment?.neutral || 0;

  const negative =
    sentiment?.negative || 0;

  const positivePercentage =
    total > 0
      ? Math.round(
          (positive / total) * 1000
        ) / 10
      : 0;

  const neutralPercentage =
    total > 0
      ? Math.round(
          (neutral / total) * 1000
        ) / 10
      : 0;

  const negativePercentage =
    total > 0
      ? Math.round(
          (negative / total) * 1000
        ) / 10
      : 0;

  /* =====================================================
     STANCE VALUES
  ===================================================== */

  const stanceTotal =
    stance?.total_analyzed || 0;

  const support =
    stance?.support || 0;

  const oppose =
    stance?.oppose || 0;

  const stanceNeutral =
    stance?.neutral || 0;

  const uncertain =
    stance?.uncertain || 0;

  const noPoliticalStance =
    stance?.no_political_stance || 0;

  // Mentioning comments without a stored stance label.
  const stanceNotAnalyzed =
    stance?.not_analyzed || 0;

  const supportPercentage =
    stanceTotal > 0
      ? Math.round(
          (support / stanceTotal) * 100
        )
      : 0;

  const opposePercentage =
    stanceTotal > 0
      ? Math.round(
          (oppose / stanceTotal) * 100
        )
      : 0;

  const stanceNeutralPercentage =
    stanceTotal > 0
      ? Math.round(
          (stanceNeutral / stanceTotal) * 100
        )
      : 0;

  const uncertainPercentage =
    stanceTotal > 0
      ? Math.round(
          (uncertain / stanceTotal) * 100
        )
      : 0;

  const noPoliticalPercentage =
    stanceTotal > 0
      ? Math.round(
          (noPoliticalStance / stanceTotal) * 100
        )
      : 0;

  /* =====================================================
     PRESENTATION HELPERS (display only — no new metrics)
  ===================================================== */

  const apiStatus: ApiStatus = loading
    ? "checking"
    : apiOnline
    ? "online"
    : "offline";

  const interpretation =
    total === 0
      ? "Awaiting Analysis"
      : positive > neutral &&
        positive > negative
      ? "Predominantly Positive"
      : neutral >= positive &&
        neutral >= negative
      ? "Predominantly Neutral"
      : "Predominantly Negative";

  const targetOption = findTarget(target);

  return (
    <main
      id="home"
      className="relative isolate min-h-screen overflow-x-clip bg-[#080D18] font-sans text-[#F8FAFC] antialiased [color-scheme:dark] selection:bg-emerald-500/30"
    >
      {/* =================================================
          BACKGROUND
      ================================================== */}

      <div
        className="pointer-events-none absolute inset-0 -z-10 overflow-hidden"
        aria-hidden="true"
      >
        <div className={`${motion.glowA} -left-40 -top-40 h-[560px] w-[560px] bg-[#10B981]/[0.12]`} />
        <div className={`${motion.glowB} -right-48 top-32 h-[620px] w-[620px] bg-[#3B82F6]/[0.10]`} />
        <div className={`${motion.glowA} left-1/3 top-[1400px] h-[520px] w-[520px] bg-[#F97316]/[0.05]`} />
        <div className="absolute inset-0 bg-[linear-gradient(rgba(148,163,184,0.035)_1px,transparent_1px),linear-gradient(90deg,rgba(148,163,184,0.035)_1px,transparent_1px)] bg-[size:64px_64px] [mask-image:radial-gradient(ellipse_at_top,black_20%,transparent_70%)]" />
      </div>

      {/* =================================================
          NAVBAR
      ================================================== */}

      <Navbar status={apiStatus} />

      <div className="mx-auto max-w-[1360px] px-5 pb-24 md:px-8">

        {/* =================================================
            HERO
        ================================================== */}

        <Hero />

        {/* =================================================
            ANALYSIS CONSOLE
        ================================================== */}

        <AnalysisConsole
          target={target}
          onTargetChange={
            handleTargetChange
          }
          onAnalysisComplete={
            handleAnalysisComplete
          }
        />

        {/* =================================================
            CIVIC / CONSTITUTIONAL CONTEXT
        ================================================== */}

        <CivicPanels />

        {/* =================================================
            ANALYTICS
        ================================================== */}

        <section
          id="analytics"
          className="scroll-mt-24 pt-16"
        >
          <div className="flex flex-col justify-between gap-4 md:flex-row md:items-end">
            <div>
              <div className="text-[10px] font-semibold uppercase tracking-[0.22em] text-[#10B981]">
                Intelligence Overview
              </div>

              <h2 className="mt-1.5 text-3xl font-semibold tracking-tight text-[#F8FAFC] md:text-4xl">
                Political Signal Dashboard
              </h2>

              {metrics && (
                <p className="mt-2 flex flex-wrap items-center gap-2 text-[12px] text-[#94A3B8]">
                  <Badge tone="emerald">{VIDEO_SCOPE_LABEL}</Badge>
                  Metrics for the analyzed video only.
                </p>
              )}
            </div>

            <ActiveTarget
              target={target}
              image={targetOption?.image}
              kind={targetOption?.kind}
            />
          </div>

          {/* =================================================
              VIDEO SOURCE
          ================================================= */}

          {video && (
            <div
              className={`${motion.fadeUp} mt-6 flex flex-col gap-4 rounded-[22px] border border-[#263449] bg-[#111B2B]/90 p-5 sm:flex-row sm:items-center sm:justify-between`}
            >
              <div className="flex min-w-0 items-center gap-4">
                <span
                  className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-rose-400/25 bg-rose-500/10 text-sm text-[#EF4444]"
                  aria-hidden="true"
                >
                  ▶
                </span>

                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone="slate">YouTube source</Badge>
                    <Badge tone="emerald" dot>Analyzed</Badge>
                  </div>

                  <h3 className="mt-2 truncate text-[15px] font-semibold text-[#F8FAFC]">
                    {video.title}
                  </h3>

                  <p className="mt-0.5 truncate text-[12px] text-[#94A3B8]">
                    {video.channel_name}
                  </p>
                </div>
              </div>

              <a
                href={`https://www.youtube.com/watch?v=${video.youtube_video_id}`}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex h-10 shrink-0 items-center gap-2 rounded-xl border border-[#263449] bg-[#0B1220] px-4 text-[12px] font-medium text-[#CBD5E1] transition hover:border-[#334155] hover:text-white"
              >
                Open on YouTube
                <span aria-hidden="true">↗</span>
              </a>
            </div>
          )}

          {/* =================================================
              KPI CARDS
          ================================================== */}

          {!metrics ? (
            <EmptyDashboard
              state={dashboard}
              target={target}
            />
          ) : (
          <div className="mt-6 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <KpiCard
              label="Target Mentions"
              value={total}
              format={(value) => Math.round(value).toLocaleString("en-IN")}
              description={
                commentsAnalyzed > 0
                  ? `Mention ${target} · of ${commentsAnalyzed.toLocaleString("en-IN")} comments analyzed`
                  : `Comments mentioning ${target}`
              }
              icon="●"
              color="#10B981"
              loading={loading}
              revealDelay={0}
            />

            <KpiCard
              label="Positive Signal"
              value={positivePercentage}
              format={(value) => `${value.toFixed(1)}%`}
              description={`${positive} comments`}
              icon="↗"
              color="#10B981"
              loading={loading}
              revealDelay={70}
            />

            <KpiCard
              label="Neutral Signal"
              value={neutralPercentage}
              format={(value) => `${value.toFixed(1)}%`}
              description={`${neutral} comments`}
              icon="—"
              color="#94A3B8"
              loading={loading}
              revealDelay={140}
            />

            <KpiCard
              label="Negative Signal"
              value={negativePercentage}
              format={(value) => `${value.toFixed(1)}%`}
              description={`${negative} comments`}
              icon="↓"
              color="#EF4444"
              loading={loading}
              revealDelay={210}
            />
          </div>
          )}
        </section>

        {/* =================================================
            INSIGHTS
        ================================================== */}

        <section
          id="insights"
          className="scroll-mt-24 pt-12"
        >
          <div className="mb-6">
            <div className="text-[10px] font-semibold uppercase tracking-[0.22em] text-[#10B981]">
              Insights
            </div>

            <h2 className="mt-1.5 text-2xl font-semibold tracking-tight text-[#F8FAFC] md:text-3xl">
              Sentiment &amp; political stance
            </h2>
          </div>

          {!metrics ? (
            <div className="rounded-[22px] border border-dashed border-[#263449] bg-[#0B1220]/60 px-5 py-8 text-center text-[13px] text-[#64748B]">
              {dashboard.kind === "unavailable"
                ? `No sentiment or stance metrics for ${target} in this video.`
                : `Sentiment and stance for ${target} appear here after a video is analyzed.`}
            </div>
          ) : (
          <div className="grid gap-6 lg:grid-cols-2">
            {/* =================================================
                SENTIMENT
            ================================================= */}

            <Panel
              eyebrow="NLP classification"
              title="Sentiment Distribution"
              badge={<Badge tone="emerald">RoBERTa</Badge>}
              revealDelay={80}
            >
              <div className="flex flex-col items-center gap-8 sm:flex-row sm:justify-center">
                <SentimentDonut
                  total={total}
                  slices={[
                    { name: "Positive", value: positive, percentage: positivePercentage, color: SENTIMENT_COLORS.positive },
                    { name: "Neutral", value: neutral, percentage: neutralPercentage, color: SENTIMENT_COLORS.neutral },
                    { name: "Negative", value: negative, percentage: negativePercentage, color: SENTIMENT_COLORS.negative },
                  ]}
                />

                <div className="w-full max-w-[260px] space-y-2.5">
                  <LegendRow
                    label="Positive"
                    value={positive}
                    percentage={positivePercentage}
                    color={SENTIMENT_COLORS.positive}
                  />

                  <LegendRow
                    label="Neutral"
                    value={neutral}
                    percentage={neutralPercentage}
                    color={SENTIMENT_COLORS.neutral}
                  />

                  <LegendRow
                    label="Negative"
                    value={negative}
                    percentage={negativePercentage}
                    color={SENTIMENT_COLORS.negative}
                  />
                </div>
              </div>

              <div className="mt-7 rounded-2xl border border-[#263449] bg-[#0B1220]/70 p-4">
                <div className="text-[10px] font-semibold uppercase tracking-[0.18em] text-[#64748B]">
                  Overall Interpretation
                </div>

                <div className="mt-1 text-[17px] font-semibold text-[#F8FAFC]">
                  {interpretation}
                </div>

                <p className="mt-2 text-[12px] leading-5 text-[#94A3B8]">
                  Overall tone of each comment that mentions
                  the target — not sentiment toward the target.
                  See Political Stance for target-specific
                  opinion.
                </p>
              </div>
            </Panel>

            {/* =================================================
                POLITICAL STANCE
            ================================================== */}

            <Panel
              eyebrow="Target-aware analysis"
              title="Political Stance"
              badge={<Badge tone="emerald" dot>Per target</Badge>}
              revealDelay={160}
            >
              <div className="space-y-4">
                <StanceRow
                  label="Support"
                  value={support}
                  percentage={supportPercentage}
                  color={STANCE_COLORS.support}
                />

                <StanceRow
                  label="Oppose"
                  value={oppose}
                  percentage={opposePercentage}
                  color={STANCE_COLORS.oppose}
                />

                <StanceRow
                  label="Neutral"
                  value={stanceNeutral}
                  percentage={stanceNeutralPercentage}
                  color={STANCE_COLORS.neutral}
                />

                <StanceRow
                  label="Uncertain"
                  value={uncertain}
                  percentage={uncertainPercentage}
                  color={STANCE_COLORS.uncertain}
                />

                <StanceRow
                  label="No Political Stance"
                  value={noPoliticalStance}
                  percentage={noPoliticalPercentage}
                  color={STANCE_COLORS.noStance}
                />
              </div>

              <p className="mt-4 text-[12px] leading-5 text-[#64748B]">
                Shares of the {total.toLocaleString("en-IN")} comments
                that mention {target}.
                {stanceNotAnalyzed > 0 &&
                  ` ${stanceNotAnalyzed} of them have no stored stance label.`}
              </p>

              <div className="mt-7 rounded-2xl border border-emerald-400/20 bg-emerald-400/[0.05] p-4">
                <div className="text-[10px] font-semibold uppercase tracking-[0.18em] text-[#10B981]">
                  Active Target
                </div>

                <div className="mt-1 text-[17px] font-semibold text-[#F8FAFC]">
                  {target}
                </div>

                <p className="mt-1 text-[12px] leading-5 text-[#94A3B8]">
                  Stance classification is evaluated
                  specifically against the selected political
                  target.
                </p>
              </div>
            </Panel>
          </div>
          )}

          {/* =================================================
              SYSTEM STATUS + REPORT
          ================================================== */}

          <div
            className={`${motion.fadeUp} mt-6 rounded-[22px] border border-[#263449] bg-[#111B2B]/90 p-5 sm:p-6`}
            style={delay(240)}
          >
            <div className="flex flex-col gap-5 lg:flex-row lg:items-center lg:justify-between">
              <div>
                <div className="flex items-center gap-2">
                  <span
                    className={`h-2 w-2 rounded-full ${
                      apiStatus === "online"
                        ? "bg-emerald-400 shadow-[0_0_10px_rgba(52,211,153,0.9)]"
                        : apiStatus === "offline"
                        ? "bg-rose-400"
                        : "bg-[#64748B]"
                    }`}
                    aria-hidden="true"
                  />

                  <span className="text-[10px] font-semibold uppercase tracking-[0.2em] text-[#94A3B8]">
                    {apiStatus === "online"
                      ? "System Operational"
                      : apiStatus === "offline"
                      ? "System Offline"
                      : "Checking System"}
                  </span>
                </div>

                <h3 className="mt-2 text-lg font-semibold text-[#F8FAFC]">
                  PoliVerse Intelligence Engine
                </h3>

                <p className="mt-1 text-[12px] text-[#64748B]">
                  Live check: API (GET /status). The other
                  boxes describe the configured stack.
                </p>
              </div>

              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                <StatusBox
                  label="API"
                  value={
                    apiStatus === "online"
                      ? "Running"
                      : apiStatus === "offline"
                      ? "Offline"
                      : "Checking…"
                  }
                  live
                  tone={apiStatus}
                />

                <StatusBox label="Database" value="PostgreSQL" />

                <StatusBox label="NLP" value="RoBERTa + rules" />

                <StatusBox label="Source" value="YouTube" />
              </div>
            </div>

            <div className="mt-5 flex flex-col gap-3 border-t border-[#263449] pt-5 sm:flex-row sm:items-center sm:justify-between">
              <p className="text-[12px] text-[#64748B]">
                {video
                  ? "Export this analysis as a PDF report."
                  : "Analyze a video to enable the PDF report."}
              </p>

              <ReportButton
                target={target}
                videoTitle={
                  video?.title ||
                  "PoliVerse AI Analysis"
                }
                channelName={
                  video?.channel_name ||
                  "YouTube"
                }
                videoUrl={
                  video
                    ? `https://www.youtube.com/watch?v=${video.youtube_video_id}`
                    : ""
                }
                totalComments={total}
                commentsAnalyzed={commentsAnalyzed}
                scopeLabel={VIDEO_SCOPE_LABEL}
                positive={positive}
                neutral={neutral}
                negative={negative}
                support={support}
                oppose={oppose}
                stanceNeutral={
                  stanceNeutral
                }
                uncertain={uncertain}
                noPoliticalStance={
                  noPoliticalStance
                }
                modelName="Twitter-RoBERTa Sentiment"
                disabled={
                  !video || !metrics || total === 0
                }
              />
            </div>
          </div>

          {/* =================================================
              HOW THE ANALYSIS WORKS (expandable)
              Methodology and architecture are kept inside the
              insights section instead of separate navigation
              destinations. Key limitations stay visible.
          ================================================== */}

          <details
            className={`${motion.fadeUp} group mt-6 rounded-[22px] border border-[#263449] bg-[#111B2B]/90 transition-colors open:border-[#2f3f57] [&_summary::-webkit-details-marker]:hidden`}
            style={delay(300)}
          >
            <summary className="flex cursor-pointer list-none items-center justify-between gap-4 rounded-[22px] p-5 transition hover:bg-white/[0.02] focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-emerald-400/20 sm:p-6">
              <div>
                <div className="text-[10px] font-semibold uppercase tracking-[0.22em] text-[#10B981]">
                  How the analysis works
                </div>

                <div className="mt-1.5 text-lg font-semibold text-[#F8FAFC]">
                  Methodology, data sources &amp; limitations
                </div>

                <p className="mt-1 text-[12px] text-[#64748B]">
                  The analysis pipeline, system architecture and
                  what the numbers can and cannot tell you.
                </p>
              </div>

              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-[#263449] bg-[#162235] text-sm text-[#10B981] transition-transform duration-300 group-open:rotate-180">
                ▾
              </span>
            </summary>

            <div className="border-t border-[#263449] px-5 pb-8 pt-5 sm:px-6">
              <div className="rounded-2xl border border-amber-400/20 bg-amber-400/[0.05] p-4">
                <div className="text-[10px] font-semibold uppercase tracking-[0.18em] text-amber-300">
                  Key limitations
                </div>

                <ul className="mt-2.5 space-y-2">
                  {[
                    "Data source: only YouTube comments are collected. Reddit and news are not integrated.",
                    "Sentiment (RoBERTa) is the overall tone of each comment, not sentiment toward the selected target.",
                    "Political stance is rule-based and evaluated against the selected target; its confidence values are heuristic scores, not probabilities.",
                  ].map((item) => (
                    <li key={item} className="flex gap-2.5 text-[13px] leading-5 text-[#E2E8F0]">
                      <span className="mt-[7px] h-1.5 w-1.5 shrink-0 rounded-full bg-amber-300" aria-hidden="true" />
                      {item}
                    </li>
                  ))}
                </ul>
              </div>

              <MethodologyFlow />

              <SystemArchitecture />
            </div>
          </details>
        </section>

        {/* =================================================
            FOOTER — project identity
        ================================================== */}

        <footer className="mt-16 flex flex-col justify-between gap-3 border-t border-[#263449] pt-6 text-[11px] text-[#64748B] md:flex-row">
          <div>
            <span className="font-semibold tracking-[0.16em] text-[#94A3B8]">
              POLIVERSE <span className="text-[#10B981]">AI</span>
            </span>
            <span className="ml-3">
              Deep Learning Based Political Sentiment Analysis
            </span>
          </div>

          <div>Academic Research Prototype · 2026</div>
        </footer>
      </div>
    </main>
  );
}

/* =============================================================
   COLOURS
   Sentiment is a diverging scale (positive / neutral midpoint /
   negative). Emerald + red were validated as colour-blind
   separable on #111B2B; every value is also shown as text.
============================================================= */

const SENTIMENT_COLORS = {
  positive: "#10B981",
  neutral: "#94A3B8",
  negative: "#EF4444",
};

const STANCE_COLORS = {
  support: "#10B981",
  oppose: "#EF4444",
  neutral: "#94A3B8",
  uncertain: "#F59E0B",
  noStance: "#38BDF8",
};

/* =============================================================
   ACTIVE TARGET
============================================================= */

function ActiveTarget({
  target,
  image,
  kind,
}: {
  target: string;
  image?: string;
  kind?: string;
}) {
  return (
    <div className="flex items-center gap-3 rounded-2xl border border-[#263449] bg-[#111B2B]/80 px-3 py-2.5">
      {image ? (
        <Image
          src={image}
          alt=""
          width={40}
          height={40}
          className="h-10 w-10 rounded-xl border border-emerald-400/30 object-cover"
        />
      ) : (
        <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#162235] text-sm font-semibold text-[#94A3B8]">
          {target.trim().slice(0, 1).toUpperCase() || "?"}
        </span>
      )}

      <div>
        <div className="text-[10px] font-semibold uppercase tracking-[0.18em] text-[#64748B]">
          Active Target{kind ? ` · ${kind}` : ""}
        </div>
        <div className="text-[15px] font-semibold text-[#34D399]">
          {target || "—"}
        </div>
      </div>
    </div>
  );
}

/* =============================================================
   KPI CARD
============================================================= */

function KpiCard({
  label,
  value,
  format,
  description,
  icon,
  color,
  loading,
  revealDelay,
}: {
  label: string;
  value: number;
  format: (value: number) => string;
  description: string;
  icon: string;
  color: string;
  loading: boolean;
  revealDelay: number;
}) {
  return (
    <div
      className={`${motion.fadeUp} group relative overflow-hidden rounded-[20px] border border-[#263449] bg-[#111B2B]/90 p-5 transition duration-300 hover:-translate-y-1 hover:border-[#334155]`}
      style={{
        ...delay(revealDelay),
        backgroundImage: `radial-gradient(120% 100% at 0% 0%, ${color}14, transparent 55%)`,
      }}
    >
      <div
        className="absolute inset-x-0 top-0 h-[2px] opacity-70"
        style={{ background: `linear-gradient(90deg, transparent, ${color}, transparent)` }}
        aria-hidden="true"
      />

      <div className="flex items-center gap-3">
        <div
          className="flex h-11 w-11 items-center justify-center rounded-xl text-lg"
          style={{
            color,
            backgroundColor: `${color}1A`,
            boxShadow: `inset 0 0 0 1px ${color}40`,
          }}
          aria-hidden="true"
        >
          {icon}
        </div>

        <div className="min-w-0">
          <div className="text-[10px] font-semibold uppercase tracking-[0.16em] text-[#64748B]">
            {label}
          </div>

          {loading ? (
            <div className={`${motion.shimmer} mt-1.5 h-8 w-24 rounded-lg bg-[#162235]`} />
          ) : (
            <div className="mt-0.5 text-[30px] font-semibold leading-tight tracking-tight tabular-nums text-[#F8FAFC]">
              <AnimatedNumber value={value} format={format} />
            </div>
          )}
        </div>
      </div>

      <div className="mt-3 text-[12px] text-[#94A3B8]">
        {description}
      </div>
    </div>
  );
}

/* =============================================================
   SENTIMENT DONUT
============================================================= */

type Slice = {
  name: string;
  value: number;
  percentage: number;
  color: string;
};

function SentimentDonut({
  total,
  slices,
}: {
  total: number;
  slices: Slice[];
}) {
  const reducedMotion = usePrefersReducedMotion();
  const data = slices.filter((slice) => slice.value > 0);

  return (
    <div className="relative h-52 w-52 shrink-0">
      <ResponsiveContainer width="100%" height="100%">
        <PieChart>
          {/* empty track */}
          <Pie
            data={[{ value: 1 }]}
            dataKey="value"
            innerRadius="72%"
            outerRadius="100%"
            fill="#162235"
            stroke="none"
            isAnimationActive={false}
          />

          {data.length > 0 && (
            <Pie
              data={data}
              dataKey="value"
              nameKey="name"
              innerRadius="72%"
              outerRadius="100%"
              paddingAngle={data.length > 1 ? 2 : 0}
              cornerRadius={4}
              stroke="#111B2B"
              strokeWidth={2}
              startAngle={90}
              endAngle={-270}
              isAnimationActive={!reducedMotion}
              animationDuration={900}
              animationEasing="ease-out"
            >
              {data.map((slice) => (
                <Cell key={slice.name} fill={slice.color} />
              ))}
            </Pie>
          )}

          {data.length > 0 && (
            <Tooltip
              animationDuration={150}
              content={({ active, payload }) => {
                const slice = payload?.[0]?.payload as Slice | undefined;

                if (!active || !slice || !slice.name) {
                  return null;
                }

                return (
                  <ChartTooltip
                    title={slice.name}
                    lines={[
                      {
                        color: slice.color,
                        name: "Comments",
                        value: `${slice.value} · ${slice.percentage}%`,
                      },
                    ]}
                  />
                );
              }}
            />
          )}
        </PieChart>
      </ResponsiveContainer>

      <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
        <div className="text-[34px] font-semibold leading-none tabular-nums text-[#F8FAFC]">
          <AnimatedNumber
            value={total}
            format={(value) => Math.round(value).toLocaleString("en-IN")}
          />
        </div>
        <div className="mt-1.5 text-[10px] font-semibold uppercase tracking-[0.2em] text-[#64748B]">
          {total === 0 ? "Awaiting data" : "Mentions"}
        </div>
      </div>
    </div>
  );
}

/* =============================================================
   SENTIMENT LEGEND
============================================================= */

function LegendRow({
  label,
  value,
  percentage,
  color,
}: {
  label: string;
  value: number;
  percentage: number;
  color: string;
}) {
  return (
    <div className="flex items-center justify-between rounded-xl border border-[#1C2738] bg-[#0B1220]/60 px-3 py-2.5">
      <div className="flex items-center gap-2.5">
        <span
          className="h-2.5 w-2.5 rounded-full"
          style={{ backgroundColor: color, boxShadow: `0 0 10px ${color}88` }}
          aria-hidden="true"
        />

        <span className="text-[13px] font-medium text-[#CBD5E1]">
          {label}
        </span>
      </div>

      <div className="text-[13px] font-semibold tabular-nums text-[#F8FAFC]">
        {value}

        <span className="ml-1 font-normal text-[#64748B]">
          ({percentage}%)
        </span>
      </div>
    </div>
  );
}

/* =============================================================
   STANCE ROW
============================================================= */

function StanceRow({
  label,
  value,
  percentage,
  color,
}: {
  label: string;
  value: number;
  percentage: number;
  color: string;
}) {
  return (
    <div>
      <div className="mb-2 flex items-center justify-between">
        <span className="flex items-center gap-2 text-[13px] font-medium text-[#CBD5E1]">
          <span
            className="h-2 w-2 rounded-full"
            style={{ backgroundColor: color }}
            aria-hidden="true"
          />
          {label}
        </span>

        <span className="text-[13px] font-semibold tabular-nums text-[#F8FAFC]">
          {value}

          <span className="ml-1 font-normal text-[#64748B]">
            ({percentage}%)
          </span>
        </span>
      </div>

      <div className="h-2.5 overflow-hidden rounded-full bg-[#1E293B]">
        <div
          className={`${motion.growX} h-full rounded-full transition-[width] duration-700 ease-out motion-reduce:transition-none`}
          style={{
            width: `${Math.min(percentage, 100)}%`,
            backgroundColor: color,
            boxShadow: `0 0 14px -2px ${color}`,
          }}
        />
      </div>
    </div>
  );
}

/* =============================================================
   STATUS BOX
============================================================= */

function StatusBox({
  label,
  value,
  live = false,
  tone,
}: {
  label: string;
  value: string;
  live?: boolean;
  tone?: ApiStatus;
}) {
  const valueColor = !live
    ? "text-[#E2E8F0]"
    : tone === "online"
    ? "text-emerald-300"
    : tone === "offline"
    ? "text-rose-300"
    : "text-[#94A3B8]";

  return (
    <div className="rounded-xl border border-[#263449] bg-[#0B1220]/70 px-4 py-3">
      <div className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-[0.16em] text-[#64748B]">
        {label}
        {live && (
          <span className="rounded bg-[#162235] px-1 py-px text-[8px] tracking-[0.12em] text-[#94A3B8]">
            Live
          </span>
        )}
      </div>

      <div className={`mt-1 text-[13px] font-semibold ${valueColor}`}>
        {value}
      </div>
    </div>
  );
}

/* =============================================================
   EMPTY DASHBOARD
   Shown until a video is analyzed in this session (or when the
   analyzed target has no detailed metrics). Previously stored
   videos are never aggregated here.
============================================================= */

function EmptyDashboard({
  state,
  target,
}: {
  state: DashboardState;
  target: string;
}) {
  const unavailable = state.kind === "unavailable";

  return (
    <div
      role="status"
      className={`${motion.fadeUp} mt-6 flex flex-col items-start gap-4 rounded-[22px] border border-dashed p-6 sm:flex-row sm:items-center sm:justify-between ${
        unavailable
          ? "border-amber-400/30 bg-amber-400/[0.05]"
          : "border-[#263449] bg-[#0B1220]/60"
      }`}
    >
      <div className="flex items-start gap-4">
        <span
          className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border text-lg ${
            unavailable
              ? "border-amber-400/30 text-amber-300"
              : "border-[#263449] text-[#64748B]"
          }`}
          aria-hidden="true"
        >
          {unavailable ? "!" : "○"}
        </span>

        <div>
          <h3 className="text-[15px] font-semibold text-[#F8FAFC]">
            {unavailable
              ? `No target metrics for ${state.target}`
              : "No video analyzed yet"}
          </h3>

          <p className="mt-1 max-w-2xl text-[13px] leading-6 text-[#94A3B8]">
            {unavailable
              ? state.reason
              : `Analyze a YouTube video in the Analysis Console to see its metrics for ${target}: comments analyzed, comments mentioning the target, and their sentiment and stance. The dashboard shows the current video only.`}
          </p>
        </div>
      </div>

      <a
        href="#console"
        className="inline-flex h-10 shrink-0 items-center gap-2 rounded-xl border border-emerald-400/30 bg-emerald-400/10 px-4 text-[12px] font-semibold text-emerald-200 transition hover:bg-emerald-400/15"
      >
        Go to Analysis Console
        <span aria-hidden="true">↑</span>
      </a>
    </div>
  );
}
