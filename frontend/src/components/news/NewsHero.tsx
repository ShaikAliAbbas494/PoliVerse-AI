import motion from "../../app/compare/motion.module.css";
import { delay } from "../../app/compare/components/ui";

/* =============================================================
   NEWS HEADER — presentational only, shows no data
============================================================= */

export default function NewsHero() {
  return (
    <section className="pb-8 pt-12 md:pb-10 md:pt-16">
      <div
        className={`${motion.fadeUp} inline-flex items-center gap-2 rounded-full border border-sky-400/25 bg-sky-400/[0.07] px-3 py-1.5 text-[10px] font-semibold uppercase tracking-[0.26em] text-sky-300`}
        style={delay(0)}
      >
        <span className="h-1.5 w-1.5 rounded-full bg-sky-400" />
        News · separate data source
      </div>

      <h1
        className={`${motion.fadeUp} mt-5 max-w-3xl text-[36px] font-semibold leading-[1.06] tracking-[-0.03em] text-[#F8FAFC] sm:text-5xl`}
        style={delay(90)}
      >
        How the news{" "}
        <span className="bg-gradient-to-r from-[#38BDF8] via-[#3B82F6] to-[#10B981] bg-clip-text text-transparent">
          frames a leader.
        </span>
      </h1>

      <p className={`${motion.fadeUp} mt-4 max-w-2xl text-base leading-7 text-[#94A3B8]`} style={delay(170)}>
        Recent news articles about a Telangana leader or party, with the sentiment and keyword stance of each
        headline and summary. Kept apart from YouTube comments: articles are counted as articles, never as opinions.
      </p>
    </section>
  );
}
