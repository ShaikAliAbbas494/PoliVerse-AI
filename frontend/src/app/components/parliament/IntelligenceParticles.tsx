import styles from "./scene.module.css";
import { timing } from "./ArchitecturalBuilding";

/* =============================================================
   INTELLIGENCE PARTICLES
   -------------------------------------------------------------
   Data streams linking the national and state legislatures.
   Streams are CSS dash animations; particles ride the same
   paths with SVG <animateMotion> (no JavaScript loop). Purely
   decorative — they represent no data.
============================================================= */

type Stream = {
  id: string;
  d: string;
  color: string;
  glow: string;
  duration: number;
  particles: number;
  /** hidden on small screens to keep mobile light */
  desktopOnly?: boolean;
};

export const STREAMS: Stream[] = [
  {
    id: "national-state",
    d: "M290 178C380 66 540 92 622 226",
    color: "#10B981",
    glow: "#6EE7B7",
    duration: 5.2,
    particles: 3,
  },
  {
    id: "dome-drum",
    d: "M370 236C452 212 540 252 598 304",
    color: "#3B82F6",
    glow: "#93C5FD",
    duration: 3.8,
    particles: 2,
    desktopOnly: true,
  },
  {
    id: "ground",
    d: "M28 494C240 474 520 506 794 486",
    color: "#F97316",
    glow: "#FDBA74",
    duration: 9,
    particles: 2,
    desktopOnly: true,
  },
];

export default function IntelligenceParticles() {
  return (
    <g fill="none" strokeLinecap="round">
      {STREAMS.map((stream) => (
        <g
          key={stream.id}
          className={stream.desktopOnly ? styles.desktopOnly : undefined}
        >
          {/* track */}
          <path
            d={stream.d}
            pathLength={1}
            className={styles.draw}
            style={timing(2.6, { "--dur": "1.6s" })}
            stroke={stream.color}
            strokeOpacity="0.22"
            strokeWidth="1"
          />

          {/* flowing light */}
          <path
            d={stream.d}
            pathLength={1}
            className={styles.flow}
            style={timing(3.2, { "--dur": `${stream.duration}s` })}
            stroke={stream.glow}
            strokeOpacity="0.9"
            strokeWidth="1.6"
          />

          {/* particles */}
          <g className={`${styles.particles} ${styles.fadeLate}`} style={timing(3)}>
            {Array.from({ length: stream.particles }, (_, index) => {
              const begin = -((stream.duration / stream.particles) * index);
              return (
                <g key={index}>
                  <circle r={6} fill={stream.color} opacity="0.22" />
                  <circle r={2.2} fill={stream.glow} />
                  <animateMotion
                    dur={`${stream.duration}s`}
                    begin={`${begin.toFixed(2)}s`}
                    repeatCount="indefinite"
                    path={stream.d}
                    keyPoints="0;1"
                    keyTimes="0;1"
                    calcMode="spline"
                    keySplines="0.45 0 0.55 1"
                  />
                </g>
              );
            })}
          </g>

          {/* end nodes */}
          {(stream.id === "ground" ? [] : endpoints(stream.d)).map(([x, y]) => (
            <g key={`${x}-${y}`} className={styles.fadeLate} style={timing(2.9)}>
              <circle cx={x} cy={y} r={7} fill={stream.color} className={styles.pulse} opacity="0.3" />
              <circle cx={x} cy={y} r={2.4} fill={stream.glow} />
            </g>
          ))}
        </g>
      ))}
    </g>
  );
}

function endpoints(d: string): [number, number][] {
  const numbers = d.match(/-?\d+(\.\d+)?/g)?.map(Number) ?? [];
  if (numbers.length < 4) return [];
  return [
    [numbers[0], numbers[1]],
    [numbers[numbers.length - 2], numbers[numbers.length - 1]],
  ];
}
