import type { Metadata } from "next";
import { Suspense } from "react";

import NewsDashboard, { NewsSkeleton } from "../../components/news/NewsDashboard";
import NewsHero from "../../components/news/NewsHero";
import CompareNav from "../compare/components/CompareNav";
import motion from "../compare/motion.module.css";

export const metadata: Metadata = {
  title: "News Framing · PoliVerse AI",
  description:
    "How recent news articles frame a Telangana leader or party: headline and summary sentiment and keyword stance. Article framing, not public opinion.",
};

/* =============================================================
   /news — SEPARATE NEWS DATA SOURCE
   -------------------------------------------------------------
   Server page shell (same theme as /compare). The dashboard
   reads ?target= and ?demo= with useSearchParams(), so it is
   wrapped in <Suspense> (node_modules/next/dist/docs/01-app/
   03-api-reference/04-functions/use-search-params.md).
   News is never mixed into YouTube or comparison counts.
============================================================= */

export default function NewsPage() {
  return (
    <main className="relative isolate min-h-screen overflow-x-clip bg-[#080D18] font-sans text-[#F8FAFC] antialiased [color-scheme:dark] selection:bg-sky-500/30">
      <div className="pointer-events-none absolute inset-0 -z-10 overflow-hidden" aria-hidden="true">
        <div className={`${motion.glowA} -left-40 -top-40 h-[520px] w-[520px] bg-[#38BDF8]/[0.10]`} />
        <div className={`${motion.glowB} -right-48 top-24 h-[560px] w-[560px] bg-[#10B981]/[0.09]`} />
        <div className="absolute inset-0 bg-[linear-gradient(rgba(148,163,184,0.035)_1px,transparent_1px),linear-gradient(90deg,rgba(148,163,184,0.035)_1px,transparent_1px)] bg-[size:64px_64px] [mask-image:radial-gradient(ellipse_at_top,black_20%,transparent_70%)]" />
      </div>

      <CompareNav active="/news" />

      <div className="mx-auto max-w-[1360px] px-5 pb-24 md:px-8">
        <NewsHero />

        <Suspense fallback={<NewsSkeleton />}>
          <NewsDashboard />
        </Suspense>

        <footer className="mt-16 flex flex-col justify-between gap-3 border-t border-[#263449] pt-6 text-[11px] text-[#64748B] md:flex-row">
          <div>
            <span className="font-semibold tracking-[0.16em] text-[#94A3B8]">
              POLIVERSE <span className="text-[#10B981]">AI</span>
            </span>
            <span className="ml-3">News is a separate data source from YouTube comments</span>
          </div>
          <div>Academic research prototype · 2026</div>
        </footer>
      </div>
    </main>
  );
}
