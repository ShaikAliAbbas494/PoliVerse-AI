import { SectionHeading } from "./MethodologyFlow";

/* =============================================================
   SYSTEM ARCHITECTURE — Dark Intelligence theme
   -------------------------------------------------------------
   Rendered inside the home page's expandable "How the analysis
   works" panel. Same layers and technology stack as before.
============================================================= */

type Layer = {
  icon: string;
  title: string;
  description: string;
  badge: string;
  highlighted?: boolean;
};

const BEFORE_AI: Layer[] = [
  {
    icon: "▶",
    title: "YouTube Data API v3",
    description: "Public political videos and comments",
    badge: "Data source",
  },
  {
    icon: "↓",
    title: "Data Collection Layer",
    description: "Fetch video metadata and public comments",
    badge: "Collection",
  },
  {
    icon: "✦",
    title: "Text Preprocessing",
    description: "Cleaning • Language Detection • Emoji Filtering",
    badge: "Preprocessing",
  },
];

const AI_LAYER: Layer[] = [
  {
    icon: "◉",
    title: "RoBERTa Sentiment Model",
    description: "Positive • Neutral • Negative",
    badge: "Deep learning",
    highlighted: true,
  },
  {
    icon: "◆",
    title: "Target-Aware Stance",
    description: "Support • Oppose • Neutral • Uncertain",
    badge: "Stance analysis",
  },
];

const AFTER_AI: Layer[] = [
  {
    icon: "▣",
    title: "PostgreSQL Database",
    description: "Videos • Comments • Sentiments • Stance Results",
    badge: "Storage",
  },
  {
    icon: "⚙",
    title: "FastAPI Backend",
    description: "REST APIs • Business Logic • Analytical Services",
    badge: "Backend",
  },
  {
    icon: "▤",
    title: "Next.js Dashboard",
    description: "Interactive analytics • Charts • Political insights",
    badge: "Presentation",
    highlighted: true,
  },
];

const STACK = [
  { title: "Frontend", value: "Next.js + Tailwind CSS", icon: "▤" },
  { title: "Backend", value: "Python + FastAPI", icon: "⚙" },
  { title: "Database", value: "PostgreSQL + SQLAlchemy", icon: "▣" },
  { title: "AI / NLP", value: "Transformers + RoBERTa", icon: "◉" },
];

export default function SystemArchitecture() {
  return (
    <section className="mt-10">
      <SectionHeading
        eyebrow="System Architecture"
        title="PoliVerse AI Architecture"
        description="A modular architecture connecting data collection, natural language processing, deep learning, database storage, and visualization."
      />

      <div className="mt-6 rounded-[22px] border border-[#263449] bg-[#0B1220]/60 p-4 sm:p-6">
        {BEFORE_AI.map((layer) => (
          <div key={layer.title}>
            <LayerBox layer={layer} />
            <Arrow />
          </div>
        ))}

        <div className="grid gap-3 md:grid-cols-2">
          {AI_LAYER.map((layer) => (
            <LayerBox key={layer.title} layer={layer} />
          ))}
        </div>

        {AFTER_AI.map((layer) => (
          <div key={layer.title}>
            <Arrow />
            <LayerBox layer={layer} />
          </div>
        ))}
      </div>

      <dl className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {STACK.map((item) => (
          <div
            key={item.title}
            className="flex items-center gap-3 rounded-2xl border border-[#263449] bg-[#0B1220]/60 p-4 transition duration-300 hover:-translate-y-0.5 hover:border-[#334155]"
          >
            <span
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[#10B981]/10 text-sm text-[#34D399]"
              aria-hidden="true"
            >
              {item.icon}
            </span>
            <div className="min-w-0">
              <dt className="text-[10px] font-semibold uppercase tracking-[0.18em] text-[#64748B]">
                {item.title}
              </dt>
              <dd className="mt-0.5 text-[13px] font-semibold text-[#F8FAFC]">
                {item.value}
              </dd>
            </div>
          </div>
        ))}
      </dl>

      <div className="mt-4 flex flex-col gap-3 rounded-2xl border border-emerald-400/20 bg-emerald-400/[0.05] p-5 md:flex-row md:items-center md:justify-between">
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-[0.2em] text-[#10B981]">
            End-to-End Flow
          </div>
          <div className="mt-1 text-[15px] font-semibold text-[#F8FAFC]">
            Collect → Process → Analyze → Store → Visualize
          </div>
        </div>

        <span className="w-fit rounded-full border border-[#334155] bg-[#0B1220] px-3.5 py-1.5 text-[11px] font-medium text-[#CBD5E1]">
          Modular Architecture
        </span>
      </div>
    </section>
  );
}

function LayerBox({ layer }: { layer: Layer }) {
  return (
    <div
      className={`group flex items-center gap-4 rounded-2xl border p-4 transition duration-300 hover:-translate-y-0.5 ${
        layer.highlighted
          ? "border-emerald-400/30 bg-emerald-400/[0.06] shadow-[0_0_30px_-16px_rgba(16,185,129,0.7)]"
          : "border-[#263449] bg-[#111B2B]/80 hover:border-[#334155]"
      }`}
    >
      <span
        className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-[#263449] bg-[#162235] text-sm text-[#34D399] transition-transform duration-300 group-hover:scale-105"
        aria-hidden="true"
      >
        {layer.icon}
      </span>

      <div className="min-w-0 flex-1">
        <div className="text-[10px] font-semibold uppercase tracking-[0.18em] text-[#64748B]">
          {layer.badge}
        </div>
        <div className="mt-0.5 text-[14px] font-semibold text-[#F8FAFC] md:text-[15px]">
          {layer.title}
        </div>
        <div className="mt-0.5 text-[12px] leading-5 text-[#94A3B8]">
          {layer.description}
        </div>
      </div>
    </div>
  );
}

function Arrow() {
  return (
    <div className="flex h-8 items-center justify-center" aria-hidden="true">
      <div className="flex flex-col items-center">
        <div className="h-3.5 w-px bg-[#334155]" />
        <div className="text-[11px] leading-none text-[#10B981]">↓</div>
      </div>
    </div>
  );
}
