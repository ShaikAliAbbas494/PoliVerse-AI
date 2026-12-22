import Link from "next/link";

import motion from "../compare/motion.module.css";
import ParliamentScene from "./parliament/ParliamentScene";
import { delay } from "../compare/components/ui";

/* =============================================================
   HOME HERO — Dark Intelligence theme
   -------------------------------------------------------------
   Presentational only: no statistics, no live indicators. The
   visual on the right is an architectural illustration of the
   national and state legislatures and represents no data.
============================================================= */

export default function Hero() {
  return (
    <section className="relative pb-10 pt-10 md:pb-14 md:pt-14">
      <div className="grid items-center gap-8 lg:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)] lg:gap-6">
        <div>
          <div
            className={`${motion.fadeUp} inline-flex items-center gap-2.5 rounded-full border border-emerald-400/25 bg-emerald-400/[0.07] px-3 py-1.5 text-[10px] font-semibold uppercase tracking-[0.26em] text-emerald-300`}
            style={delay(0)}
          >
            <span className="flex h-1.5 overflow-hidden rounded-full" aria-hidden="true">
              <span className="w-2 bg-[#F97316]" />
              <span className="w-2 bg-[#F8FAFC]" />
              <span className="w-2 bg-[#10B981]" />
            </span>
            Indian Political Intelligence
          </div>

          <h1
            className={`${motion.fadeUp} mt-6 text-[44px] font-semibold leading-[1.02] tracking-[-0.04em] text-[#F8FAFC] sm:text-6xl lg:text-[64px] xl:text-[72px]`}
            style={delay(90)}
          >
            Decode the{" "}
            <span className="bg-gradient-to-r from-[#34D399] via-[#10B981] to-[#F97316] bg-clip-text text-transparent">
              Public Voice.
            </span>
          </h1>

          <p
            className={`${motion.fadeUp} mt-5 max-w-xl text-base leading-7 text-[#94A3B8] md:text-lg`}
            style={delay(180)}
          >
            From real YouTube political discussions to measurable
            insight — whole-comment sentiment with deep learning
            and stance evaluated against the leader or party you
            choose.
          </p>

          <div
            className={`${motion.fadeUp} mt-8 flex flex-wrap gap-3`}
            style={delay(260)}
          >
            <a
              href="#console"
              className="inline-flex h-12 items-center gap-2 rounded-xl bg-[#10B981] px-6 text-[14px] font-semibold text-[#04120C] shadow-[0_0_0_1px_rgba(16,185,129,0.4),0_10px_30px_-10px_rgba(16,185,129,0.8)] transition duration-200 hover:bg-[#34D399] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-emerald-400/30"
            >
              Analyze a video
              <span aria-hidden="true">→</span>
            </a>

            <Link
              href="/compare"
              className="inline-flex h-12 items-center gap-2 rounded-xl border border-[#263449] bg-[#111B2B]/80 px-6 text-[14px] font-semibold text-[#E2E8F0] transition duration-200 hover:border-[#334155] hover:bg-[#162235] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-emerald-400/20"
            >
              <span className="flex gap-1" aria-hidden="true">
                <span className="h-2 w-2 rounded-full bg-[#3B82F6]" />
                <span className="h-2 w-2 rounded-full bg-[#F97316]" />
              </span>
              Compare leaders
            </Link>
          </div>

          <ul
            className={`${motion.fadeUp} mt-9 flex flex-wrap gap-2`}
            style={delay(340)}
          >
            {[
              "YouTube Data API v3",
              "Twitter-RoBERTa sentiment",
              "Target-aware stance",
              "PostgreSQL storage",
            ].map((item) => (
              <li
                key={item}
                className="rounded-full border border-[#263449] bg-[#0B1220]/60 px-3 py-1.5 text-[12px] font-medium text-[#94A3B8]"
              >
                {item}
              </li>
            ))}
          </ul>
        </div>

        <div
          className={`${motion.fadeIn} relative -mx-2 sm:mx-0 lg:-mr-4`}
          style={delay(150)}
        >
          <ParliamentScene />
        </div>
      </div>
    </section>
  );
}
