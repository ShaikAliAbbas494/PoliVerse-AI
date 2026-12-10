import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import CompareDashboard, {
  CompareSkeleton,
} from "./CompareDashboard";

export const metadata: Metadata = {
  title: "Leader vs Leader Comparison · PoliVerse AI",
  description:
    "Compare target-specific stance, whole-comment sentiment and mention trends for two political leaders or parties.",
};

/* =============================================================
   /compare
   -------------------------------------------------------------
   Server page shell. The dashboard reads its settings from the
   URL with useSearchParams(), so it is wrapped in <Suspense>:
   without a boundary the production build fails (see
   node_modules/next/dist/docs/01-app/03-api-reference/
   04-functions/use-search-params.md).
============================================================= */

export default function ComparePage() {
  return (
    <main className="min-h-screen bg-[#f5f1e8] text-[#17211b]">
      <header className="sticky top-0 z-50 border-b border-black/[0.07] bg-white/95 backdrop-blur-xl">
        <div className="mx-auto flex h-[72px] max-w-[1380px] items-center justify-between px-5 md:px-8">
          <Link
            href="/"
            className="group flex items-center gap-3"
          >
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-black/10 bg-white shadow-sm transition-transform duration-300 group-hover:scale-105">
              <div className="relative flex h-6 w-6 items-center justify-center rounded-full border-[3px] border-[#138a55]">
                <div className="h-2.5 w-2.5 rounded-full border-2 border-orange-500" />
              </div>
            </div>

            <div>
              <div className="text-[17px] font-black tracking-[0.12em] text-[#17211b]">
                POLIVERSE{" "}
                <span className="text-[#138a55]">AI</span>
              </div>

              <div className="mt-0.5 text-[7px] font-black uppercase tracking-[0.22em] text-[#89918b]">
                Political Intelligence Platform
              </div>
            </div>
          </Link>

          <Link
            href="/"
            className="rounded-full px-4 py-2.5 text-[11px] font-black text-[#536058] transition-all duration-300 hover:bg-[#edf7f0] hover:text-[#138a55]"
          >
            ← Back to dashboard
          </Link>
        </div>
      </header>

      <section className="mx-auto max-w-[1180px] px-5 pb-20 pt-10 md:px-8">
        <div className="text-[10px] font-black uppercase tracking-[0.22em] text-[#138a55]">
          Leader vs Leader
        </div>

        <h1 className="mt-1 font-serif text-3xl font-black text-[#18231c] md:text-4xl">
          Comparison Dashboard
        </h1>

        <p className="mt-2 max-w-2xl text-sm leading-6 text-[#5f6a63]">
          Compares two leaders or parties across every stored
          YouTube comment. Stance is measured separately for
          each target; sentiment describes the whole comment.
        </p>

        <Suspense fallback={<CompareSkeleton />}>
          <CompareDashboard />
        </Suspense>
      </section>
    </main>
  );
}
