/* =============================================================
   METHODOLOGY — Dark Intelligence theme
   -------------------------------------------------------------
   Rendered inside the home page's expandable "How the analysis
   works" panel. Same five stages and technical facts as before.
============================================================= */

const STAGES = [
  {
    number: "01",
    title: "Collect",
    description:
      "Collect public political comments and video information from YouTube.",
    icon: "↓",
  },
  {
    number: "02",
    title: "Preprocess",
    description:
      "Clean text, detect language, and identify emoji-only or unusable comments.",
    icon: "✦",
  },
  {
    number: "03",
    title: "Understand",
    description:
      "Use transformer-based NLP to understand the meaning and emotional signal.",
    icon: "◉",
  },
  {
    number: "04",
    title: "Classify",
    description:
      "Determine sentiment and target-aware political stance for the selected target.",
    icon: "◆",
  },
  {
    number: "05",
    title: "Visualize",
    description:
      "Convert analytical results into an interactive political intelligence dashboard.",
    icon: "▣",
  },
];

const FACTS = [
  { label: "Data Source", value: "YouTube Data API v3", icon: "◎" },
  { label: "Deep Learning Model", value: "Twitter-RoBERTa Sentiment", icon: "✦" },
  { label: "Analysis Output", value: "Sentiment + Political Stance", icon: "◆" },
];

const PIPELINE = ["YouTube", "NLP", "RoBERTa", "Stance", "Dashboard"];

export default function MethodologyFlow() {
  return (
    <section className="mt-8">
      <SectionHeading
        eyebrow="Methodology"
        title="How PoliVerse AI Works"
        description="A five-stage analytical pipeline that transforms public political discussions into structured sentiment and target-aware insights."
      />

      {/* Five-stage pipeline */}
      <ol className="relative mt-6 grid gap-3 md:grid-cols-5">
        <div
          className="absolute left-[10%] right-[10%] top-[34px] hidden h-px bg-gradient-to-r from-transparent via-[#263449] to-transparent md:block"
          aria-hidden="true"
        />

        {STAGES.map((stage) => (
          <li
            key={stage.number}
            className="group relative rounded-2xl border border-[#263449] bg-[#0B1220]/70 p-4 transition duration-300 hover:-translate-y-1 hover:border-emerald-400/30 hover:shadow-[0_18px_40px_-24px_rgba(16,185,129,0.6)]"
          >
            <div className="flex items-center justify-between">
              <span className="rounded-full border border-[#334155] bg-[#111B2B] px-2 py-1 text-[10px] font-semibold tabular-nums text-[#10B981]">
                {stage.number}
              </span>
              <span
                className="flex h-9 w-9 items-center justify-center rounded-xl border border-[#263449] bg-[#162235] text-sm text-[#34D399] transition-transform duration-300 group-hover:scale-110"
                aria-hidden="true"
              >
                {stage.icon}
              </span>
            </div>

            <h4 className="mt-4 text-[16px] font-semibold text-[#F8FAFC]">
              {stage.title}
            </h4>
            <p className="mt-1.5 text-[12.5px] leading-5 text-[#94A3B8]">
              {stage.description}
            </p>

            <div className="mt-4 h-0.5 w-8 rounded-full bg-[#10B981]/70 transition-all duration-300 group-hover:w-14" />
          </li>
        ))}
      </ol>

      {/* Technical facts */}
      <dl className="mt-4 grid gap-3 md:grid-cols-3">
        {FACTS.map((fact) => (
          <div
            key={fact.label}
            className="flex items-center gap-3.5 rounded-2xl border border-[#263449] bg-[#0B1220]/60 px-4 py-3.5"
          >
            <span
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[#10B981]/10 text-sm text-[#34D399]"
              aria-hidden="true"
            >
              {fact.icon}
            </span>
            <div className="min-w-0">
              <dt className="text-[10px] font-semibold uppercase tracking-[0.18em] text-[#64748B]">
                {fact.label}
              </dt>
              <dd className="mt-0.5 truncate text-[14px] font-semibold text-[#F8FAFC]">
                {fact.value}
              </dd>
            </div>
          </div>
        ))}
      </dl>

      {/* Pipeline summary */}
      <div className="mt-4 flex flex-col gap-4 rounded-2xl border border-[#263449] bg-[#162235]/50 px-5 py-4 md:flex-row md:items-center md:justify-between">
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-[0.2em] text-[#10B981]">
            Analytical Pipeline
          </div>
          <div className="mt-1 text-[15px] font-semibold text-[#F8FAFC]">
            From raw public opinion to actionable insights
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {PIPELINE.map((step, index) => (
            <span key={step} className="flex items-center gap-2">
              {index > 0 && (
                <span className="text-[#475569]" aria-hidden="true">
                  →
                </span>
              )}
              <span className="rounded-full border border-[#334155] bg-[#0B1220] px-3 py-1 text-[11px] font-medium text-[#CBD5E1]">
                {step}
              </span>
            </span>
          ))}
        </div>
      </div>
    </section>
  );
}

export function SectionHeading({
  eyebrow,
  title,
  description,
}: {
  eyebrow: string;
  title: string;
  description: string;
}) {
  return (
    <div>
      <div className="text-[10px] font-semibold uppercase tracking-[0.22em] text-[#10B981]">
        {eyebrow}
      </div>
      <h3 className="mt-1.5 text-xl font-semibold tracking-tight text-[#F8FAFC] md:text-2xl">
        {title}
      </h3>
      <p className="mt-1.5 max-w-2xl text-[13px] leading-6 text-[#94A3B8]">
        {description}
      </p>
    </div>
  );
}
