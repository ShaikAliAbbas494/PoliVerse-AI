import motion from "../motion.module.css";
import { delay } from "./ui";

/* =============================================================
   HERO
   -------------------------------------------------------------
   Purely presentational. The visual accent on the right is an
   abstract, unlabeled illustration (no axes, no values): it
   does not represent any data and shows no statistics.
============================================================= */

export default function CompareHero() {
  return (
    <section className="relative overflow-hidden pb-10 pt-12 md:pb-14 md:pt-20">
      <div className="grid items-center gap-10 lg:grid-cols-[1.15fr_0.85fr]">
        <div>
          <div
            className={`${motion.fadeUp} inline-flex items-center gap-2 rounded-full border border-emerald-400/25 bg-emerald-400/[0.07] px-3 py-1.5 text-[10px] font-semibold uppercase tracking-[0.26em] text-emerald-300`}
            style={delay(0)}
          >
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
            Political Intelligence
          </div>

          <h1
            className={`${motion.fadeUp} mt-6 max-w-3xl text-[40px] font-semibold leading-[1.04] tracking-[-0.035em] text-[#F8FAFC] sm:text-5xl lg:text-[64px]`}
            style={delay(90)}
          >
            Political Intelligence,{" "}
            <span className="bg-gradient-to-r from-[#34D399] via-[#10B981] to-[#3B82F6] bg-clip-text text-transparent">
              Beyond the Headlines.
            </span>
          </h1>

          <p
            className={`${motion.fadeUp} mt-5 max-w-xl text-base leading-7 text-[#94A3B8] md:text-lg`}
            style={delay(180)}
          >
            Explore public opinion, measure political stance and
            compare leaders through real-world online
            conversations.
          </p>

          <div
            className={`${motion.fadeUp} mt-7 flex flex-wrap gap-x-6 gap-y-2 text-[12px] font-medium text-[#64748B]`}
            style={delay(260)}
          >
            <span className="flex items-center gap-2">
              <span className="h-1 w-4 rounded-full bg-[#3B82F6]" />
              Target-specific stance
            </span>
            <span className="flex items-center gap-2">
              <span className="h-1 w-4 rounded-full bg-[#F97316]" />
              Whole-comment sentiment
            </span>
            <span className="flex items-center gap-2">
              <span className="h-1 w-4 rounded-full bg-[#10B981]" />
              Transparent methodology
            </span>
          </div>
        </div>

        <HeroAccent />
      </div>
    </section>
  );
}

function HeroAccent() {
  return (
    <div
      className={`${motion.fadeUp} relative hidden aspect-[5/4] w-full lg:block`}
      style={delay(220)}
      aria-hidden="true"
    >
      <div className="absolute inset-0 rounded-[28px] border border-[#263449] bg-gradient-to-br from-[#111B2B]/80 to-[#0B1220]/40 shadow-[0_40px_80px_-40px_rgba(0,0,0,0.9)] backdrop-blur-sm" />

      <svg
        viewBox="0 0 500 400"
        className="absolute inset-0 h-full w-full"
        fill="none"
      >
        <defs>
          <linearGradient id="pv-hero-a" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#3B82F6" stopOpacity="0.28" />
            <stop offset="100%" stopColor="#3B82F6" stopOpacity="0" />
          </linearGradient>
          <linearGradient id="pv-hero-b" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#F97316" stopOpacity="0.2" />
            <stop offset="100%" stopColor="#F97316" stopOpacity="0" />
          </linearGradient>
          <radialGradient id="pv-hero-node">
            <stop offset="0%" stopColor="#10B981" stopOpacity="0.9" />
            <stop offset="100%" stopColor="#10B981" stopOpacity="0" />
          </radialGradient>
        </defs>

        {/* faint grid */}
        {[80, 140, 200, 260, 320].map((y) => (
          <line
            key={y}
            x1="40"
            x2="460"
            y1={y}
            y2={y}
            stroke="#263449"
            strokeDasharray="2 6"
          />
        ))}

        {/* abstract series A */}
        <path
          d="M40 280 C 110 250, 150 190, 210 200 S 310 120, 360 140 S 430 90, 460 96 L460 340 L40 340 Z"
          fill="url(#pv-hero-a)"
        />
        <path
          className={motion.drawLine}
          style={delay(500)}
          d="M40 280 C 110 250, 150 190, 210 200 S 310 120, 360 140 S 430 90, 460 96"
          stroke="#3B82F6"
          strokeWidth="2.5"
          strokeLinecap="round"
        />

        {/* abstract series B */}
        <path
          d="M40 300 C 100 296, 160 262, 220 270 S 320 220, 370 236 S 430 200, 460 206 L460 340 L40 340 Z"
          fill="url(#pv-hero-b)"
        />
        <path
          className={motion.drawLine}
          style={delay(750)}
          d="M40 300 C 100 296, 160 262, 220 270 S 320 220, 370 236 S 430 200, 460 206"
          stroke="#F97316"
          strokeWidth="2.5"
          strokeLinecap="round"
        />

        {/* network nodes */}
        {[
          [120, 110],
          [200, 70],
          [290, 96],
          [400, 60],
        ].map(([x, y], index, all) => (
          <g key={`${x}-${y}`}>
            {index > 0 && (
              <line
                x1={all[index - 1][0]}
                y1={all[index - 1][1]}
                x2={x}
                y2={y}
                stroke="#10B981"
                strokeOpacity="0.35"
              />
            )}
            <circle cx={x} cy={y} r="14" fill="url(#pv-hero-node)" opacity="0.35" />
            <circle cx={x} cy={y} r="3.5" fill="#10B981" />
          </g>
        ))}
      </svg>
    </div>
  );
}
