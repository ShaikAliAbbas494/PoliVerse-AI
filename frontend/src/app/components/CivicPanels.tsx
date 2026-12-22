import motion from "../compare/motion.module.css";
import { delay } from "../compare/components/ui";

/* =============================================================
   CIVIC / CONSTITUTIONAL CONTEXT — Dark Intelligence theme
   -------------------------------------------------------------
   The same civic values, constitutional values and Dr. B. R.
   Ambedkar quotes as before, now as a responsive band instead
   of floating side panels (which overlapped the wider layout).
============================================================= */

const CIVIC_ITEMS = [
  { icon: "⚖", label: "Democracy" },
  { icon: "♟", label: "Development" },
  { icon: "⚖", label: "Justice" },
  { icon: "◆", label: "Rights" },
  { icon: "✣", label: "Unity" },
  { icon: "◉", label: "Opportunity" },
];

const VALUES = [
  {
    icon: "⚖",
    title: "Justice",
    description: "Social, Economic and Political",
    color: "#F97316",
  },
  {
    icon: "◆",
    title: "Liberty",
    description: "Thought, Expression, Belief",
    color: "#10B981",
  },
  {
    icon: "♟",
    title: "Equality",
    description: "Status and Opportunity",
    color: "#A78BFA",
  },
  {
    icon: "♥",
    title: "Fraternity",
    description: "Dignity of the Individual",
    color: "#F43F5E",
  },
];

export default function CivicPanels() {
  return (
    <section
      aria-label="Constitutional context"
      className="mt-6 grid gap-4 lg:grid-cols-[0.9fr_1.3fr_0.9fr]"
    >
      {/* INDIA */}
      <div
        className={`${motion.fadeUp} rounded-[22px] border border-[#263449] bg-[#111B2B]/80 p-5`}
        style={delay(440)}
      >
        <div className="flex items-baseline justify-between gap-3">
          <div className="text-2xl font-semibold tracking-tight text-[#F8FAFC]">
            INDIA
          </div>
          <div className="text-[10px] font-semibold uppercase tracking-[0.22em] text-[#64748B]">
            A Nation of Ideas
          </div>
        </div>

        <div className="mt-4 flex h-0.5 overflow-hidden rounded-full" aria-hidden="true">
          <span className="flex-1 bg-[#F97316]/80" />
          <span className="flex-1 bg-[#F8FAFC]/70" />
          <span className="flex-1 bg-[#10B981]/80" />
        </div>

        <ul className="mt-4 grid grid-cols-2 gap-1.5">
          {CIVIC_ITEMS.map((item, index) => (
            <li
              key={`${item.label}-${index}`}
              className={`flex items-center gap-2.5 rounded-xl px-2.5 py-2 text-[12px] font-medium ${
                index === 0
                  ? "bg-[#10B981]/12 text-[#34D399] shadow-[inset_0_0_0_1px_rgba(16,185,129,0.3)]"
                  : "text-[#CBD5E1]"
              }`}
            >
              <span className="w-4 text-center text-[11px] text-[#64748B]" aria-hidden="true">
                {item.icon}
              </span>
              {item.label}
            </li>
          ))}
        </ul>
      </div>

      {/* CONSTITUTIONAL VALUES */}
      <div
        className={`${motion.fadeUp} rounded-[22px] border border-[#263449] bg-[#111B2B]/80 p-5`}
        style={delay(500)}
      >
        <div className="text-[10px] font-semibold uppercase tracking-[0.22em] text-[#64748B]">
          Constitutional Values
        </div>

        <ul className="mt-4 grid gap-3 sm:grid-cols-2">
          {VALUES.map((value) => (
            <li
              key={value.title}
              className="flex items-center gap-3 rounded-2xl border border-[#1C2738] bg-[#0B1220]/60 p-3 transition duration-300 hover:-translate-y-0.5 hover:border-[#334155]"
            >
              <span
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-sm"
                style={{
                  color: value.color,
                  backgroundColor: `${value.color}1A`,
                  boxShadow: `inset 0 0 0 1px ${value.color}40`,
                }}
                aria-hidden="true"
              >
                {value.icon}
              </span>

              <div className="min-w-0">
                <div className="text-[13px] font-semibold text-[#F8FAFC]">
                  {value.title}
                </div>
                <div className="mt-0.5 text-[11px] leading-4 text-[#64748B]">
                  {value.description}
                </div>
              </div>
            </li>
          ))}
        </ul>
      </div>

      {/* QUOTES */}
      <div
        className={`${motion.fadeUp} flex flex-col gap-4 rounded-[22px] border border-[#263449] bg-gradient-to-br from-[#111B2B]/90 to-[#0B1220]/80 p-5`}
        style={delay(560)}
      >
        <figure>
          <blockquote className="text-[14px] italic leading-6 text-[#CBD5E1]">
            “Justice, liberty, equality and fraternity are not just
            words, but the soul of our democracy.”
          </blockquote>
          <figcaption className="mt-2 text-[11px] font-medium text-[#64748B]">
            — Dr. B. R. Ambedkar
          </figcaption>
        </figure>

        <div className="h-px bg-[#263449]" />

        <figure>
          <blockquote className="text-[14px] italic leading-6 text-[#CBD5E1]">
            “Democracy is not just a form of government, but a way
            of life.”
          </blockquote>
          <figcaption className="mt-2 text-[11px] font-medium text-[#64748B]">
            — Dr. B. R. Ambedkar
          </figcaption>
        </figure>
      </div>
    </section>
  );
}
