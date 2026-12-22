import type { Metadata } from "next";
import { Suspense } from "react";

import CompareDashboard, {
  CompareSkeleton,
} from "./CompareDashboard";
import CompareHero from "./components/CompareHero";
import CompareNav from "./components/CompareNav";
import motion from "./motion.module.css";

export const metadata: Metadata = {
  title: "Leader vs Leader Comparison · PoliVerse AI",
  description:
    "Compare target-specific stance, whole-comment sentiment and mention trends for two political leaders or parties.",
};

/* =============================================================
   /compare — DARK INTELLIGENCE EXPERIENCE
   -------------------------------------------------------------
   Server page shell. The dashboard reads its settings from the
   URL with useSearchParams(), so it is wrapped in <Suspense>:
   without a boundary the production build fails (see
   node_modules/next/dist/docs/01-app/03-api-reference/
   04-functions/use-search-params.md).
============================================================= */

export default function ComparePage() {
  return (
    <main className="relative isolate min-h-screen overflow-x-clip bg-[#080D18] font-sans text-[#F8FAFC] antialiased [color-scheme:dark] selection:bg-emerald-500/30">
      {/* Background: soft radial glows + faint grid */}
      <div
        className="pointer-events-none absolute inset-0 -z-10 overflow-hidden"
        aria-hidden="true"
      >
        <div
          className={`${motion.glowA} -left-40 -top-40 h-[560px] w-[560px] bg-[#10B981]/[0.12]`}
        />
        <div
          className={`${motion.glowB} -right-48 top-24 h-[620px] w-[620px] bg-[#3B82F6]/[0.12]`}
        />
        <div
          className={`${motion.glowA} left-1/3 top-[1100px] h-[520px] w-[520px] bg-[#F97316]/[0.05]`}
        />
        <div className="absolute inset-0 bg-[linear-gradient(rgba(148,163,184,0.035)_1px,transparent_1px),linear-gradient(90deg,rgba(148,163,184,0.035)_1px,transparent_1px)] bg-[size:64px_64px] [mask-image:radial-gradient(ellipse_at_top,black_20%,transparent_70%)]" />
        <div className="absolute inset-x-0 bottom-0 h-[40vh] bg-gradient-to-t from-[#080D18] to-transparent" />
      </div>

      <CompareNav />

      <div className="mx-auto max-w-[1360px] px-5 pb-24 md:px-8">
        <CompareHero />

        <Suspense fallback={<CompareSkeleton />}>
          <CompareDashboard />
        </Suspense>

        <footer className="mt-16 flex flex-col justify-between gap-3 border-t border-[#263449] pt-6 text-[11px] text-[#64748B] md:flex-row">
          <div>
            <span className="font-semibold tracking-[0.16em] text-[#94A3B8]">
              POLIVERSE <span className="text-[#10B981]">AI</span>
            </span>
            <span className="ml-3">
              Deep learning based political sentiment analysis
            </span>
          </div>

          <div>Academic research prototype · 2026</div>
        </footer>
      </div>
    </main>
  );
}
