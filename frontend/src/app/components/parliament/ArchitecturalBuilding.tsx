import type { CSSProperties } from "react";

import styles from "./scene.module.css";

/* =============================================================
   ARCHITECTURAL BUILDINGS
   -------------------------------------------------------------
   Stylised, hand-built SVG drawings (viewBox 0 0 800 520):

   • ParliamentBuilding — inspired by Sansad Bhavan, New Delhi:
     a circular building with a continuous colonnade, an upper
     storey, a raised central drum and a shallow dome.

   • AssemblyBuilding — inspired by the Telangana Legislative
     Assembly, Hyderabad (Indo-Saracenic): an arcaded facade,
     end towers topped with chhatris and a central onion dome.

   Purely decorative. No party symbols, no partisan imagery and
   no data. Geometry is computed deterministically so the server
   and client render the same markup.
============================================================= */

const r1 = (value: number) => Math.round(value * 10) / 10;

/** CSS variables for animation timing (seconds). */
export function timing(
  d: number,
  extra: Record<string, string | number> = {}
): CSSProperties {
  return { "--d": `${r1(d)}s`, ...extra } as CSSProperties;
}

/** Front face of a cylinder band seen from slightly above. */
function band(cx: number, yb: number, yt: number, rx: number, ry: number) {
  const l = r1(cx - rx);
  const r = r1(cx + rx);
  return `M${l} ${yt}L${l} ${yb}A${rx} ${ry} 0 0 0 ${r} ${yb}L${r} ${yt}A${rx} ${ry} 0 0 1 ${l} ${yt}Z`;
}

/** Near (lower) half of an ellipse, left → right. */
export function frontArc(cx: number, y: number, rx: number, ry: number) {
  return `M${r1(cx - rx)} ${y}A${rx} ${ry} 0 0 0 ${r1(cx + rx)} ${y}`;
}

/** Far (upper) half of an ellipse, left → right. */
export function backArc(cx: number, y: number, rx: number, ry: number) {
  return `M${r1(cx - rx)} ${y}A${rx} ${ry} 0 0 1 ${r1(cx + rx)} ${y}`;
}

/** Points spread along the near half of an ellipse. */
function arcPoints(cx: number, rx: number, count: number) {
  return Array.from({ length: count }, (_, index) => {
    const theta = (Math.PI * (index + 0.5)) / count;
    return {
      index,
      x: r1(cx + rx * Math.cos(theta)),
      /** depth factor: 1 = nearest the viewer, 0 = at the sides */
      s: Math.sin(theta),
      /** 0 at the centre, 1 at the sides */
      c: Math.abs(Math.cos(theta)),
    };
  });
}

const STONE_EDGE = "#3A4D6B";
const COLUMN = "#8EA2C0";

/* =============================================================
   PARLIAMENT
============================================================= */

const P = { cx: 290 };

export function ParliamentBuilding() {
  const { cx } = P;
  const columns = arcPoints(cx, 213, 36);
  const windows = arcPoints(cx, 204, 30);
  const drumColumns = arcPoints(cx, 70, 12);

  return (
    <g>
      <defs>
        <linearGradient id="pv-p-stone" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#17243A" />
          <stop offset="1" stopColor="#0B1322" />
        </linearGradient>
        <linearGradient id="pv-p-veranda" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#10B981" stopOpacity="0" />
          <stop offset="1" stopColor="#10B981" stopOpacity="0.22" />
        </linearGradient>
        <linearGradient id="pv-p-dome" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#22385A" />
          <stop offset="1" stopColor="#0E1829" />
        </linearGradient>
        <linearGradient id="pv-p-roof" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stopColor="#101B2E" />
          <stop offset="0.5" stopColor="#16253D" />
          <stop offset="1" stopColor="#101B2E" />
        </linearGradient>
      </defs>

      {/* ground shadow */}
      <ellipse cx={cx} cy={430} rx={262} ry={58} fill="#000" opacity="0.35" />

      {/* data ring — far half sits behind the building */}
      <path d={backArc(cx, 322, 270, 66)} stroke="#3B82F6" strokeOpacity="0.16" strokeWidth="1" fill="none" />
      <path
        d={backArc(cx, 322, 270, 66)}
        pathLength={1}
        className={styles.flow}
        style={timing(0, { "--dur": "7s" })}
        stroke="#60A5FA"
        strokeOpacity="0.75"
        strokeWidth="1.6"
        strokeLinecap="round"
        fill="none"
      />

      {/* ---------- solid volumes ---------- */}
      <g className={styles.fillIn} style={timing(1.3)}>
        {/* plinth */}
        <path d={band(cx, 414, 400, 236, 50)} fill="#0C1424" />
        {/* colonnade storey: recessed wall + veranda light */}
        <path d={band(cx, 400, 342, 218, 46)} fill="#08101D" />
        <path d={band(cx, 400, 368, 210, 45)} fill="url(#pv-p-veranda)" />
        {/* entablature */}
        <path d={band(cx, 342, 330, 224, 47)} fill="url(#pv-p-stone)" />
        {/* upper storey */}
        <path d={band(cx, 330, 296, 210, 44)} fill="url(#pv-p-stone)" />
        {/* cornice + roof */}
        <path d={band(cx, 296, 288, 216, 45)} fill="#152238" />
        <ellipse cx={cx} cy={288} rx={216} ry={45} fill="url(#pv-p-roof)" />
        {/* drum */}
        <path d={band(cx, 288, 246, 74, 15)} fill="url(#pv-p-stone)" />
        <path d={band(cx, 246, 240, 80, 16)} fill="#17263E" />
        {/* dome */}
        <path
          d={`M210 240C212 213 248 197 ${cx} 196C332 197 368 213 370 240A80 16 0 0 1 210 240Z`}
          fill="url(#pv-p-dome)"
        />
      </g>

      {/* upper-storey windows (dark) */}
      <g className={styles.fillIn} style={timing(1.6)}>
        {windows.map((w) => {
          const top = r1(296 + 44 * w.s + 9);
          const width = r1(1.2 + 4.4 * w.s);
          return (
            <rect
              key={w.index}
              x={r1(w.x - width / 2)}
              y={top}
              width={width}
              height={15}
              rx={0.8}
              fill="#060C17"
            />
          );
        })}
      </g>

      {/* ---------- outlines ---------- */}
      <g fill="none" strokeLinecap="round" strokeLinejoin="round">
        {[
          { d: frontArc(cx, 414, 236, 50), d0: 0.2 },
          { d: frontArc(cx, 400, 236, 50), d0: 0.3 },
          { d: frontArc(cx, 342, 224, 47), d0: 0.45 },
          { d: frontArc(cx, 330, 224, 47), d0: 0.55 },
          { d: frontArc(cx, 296, 216, 45), d0: 0.7 },
          { d: frontArc(cx, 246, 80, 16), d0: 1.2 },
          { d: frontArc(cx, 240, 80, 16), d0: 1.25 },
          { d: frontArc(cx, 288, 74, 15), d0: 1.1 },
        ].map((line) => (
          <path
            key={line.d}
            d={line.d}
            pathLength={1}
            className={styles.draw}
            style={timing(line.d0, { "--dur": "2s" })}
            stroke={STONE_EDGE}
            strokeWidth="1.1"
          />
        ))}

        {/* roof rim — glowing silhouette edge */}
        <ellipse cx={cx} cy={288} rx={216} ry={45} stroke="#60A5FA" strokeOpacity="0.12" strokeWidth="5" />
        <ellipse
          cx={cx}
          cy={288}
          rx={216}
          ry={45}
          pathLength={1}
          className={styles.draw}
          style={timing(0.8, { "--dur": "2.4s" })}
          stroke="#7DB3FF"
          strokeOpacity="0.7"
          strokeWidth="1.2"
        />

        {/* colonnade */}
        {columns.map((col) => (
          <line
            key={col.index}
            x1={col.x}
            y1={r1(400 + 46 * col.s)}
            x2={col.x}
            y2={r1(342 + 46 * col.s)}
            pathLength={1}
            className={styles.column}
            style={timing(0.5 + col.c * 1.1)}
            stroke={COLUMN}
            strokeOpacity={r1(0.3 + 0.5 * col.s)}
            strokeWidth={r1(0.7 + 2.1 * col.s)}
          />
        ))}

        {/* drum columns */}
        {drumColumns.map((col) => (
          <line
            key={col.index}
            x1={col.x}
            y1={r1(288 + 15 * col.s)}
            x2={col.x}
            y2={r1(246 + 15 * col.s)}
            pathLength={1}
            className={styles.draw}
            style={timing(1.3 + col.c * 0.5, { "--dur": "1.2s" })}
            stroke={COLUMN}
            strokeOpacity={r1(0.35 + 0.45 * col.s)}
            strokeWidth={r1(0.6 + 1.4 * col.s)}
          />
        ))}

        {/* dome ribs */}
        {[-0.62, -0.3, 0, 0.3, 0.62].map((k) => (
          <path
            key={k}
            d={`M${r1(cx + 80 * k)} ${r1(240 + 16 * Math.sqrt(1 - k * k))}Q${r1(cx + 72 * k)} 212 ${cx} 197`}
            pathLength={1}
            className={styles.draw}
            style={timing(1.7, { "--dur": "1.4s" })}
            stroke="#5A7DAF"
            strokeOpacity="0.45"
            strokeWidth="0.8"
          />
        ))}

        {/* dome silhouette */}
        <path
          d={`M210 240C212 213 248 197 ${cx} 196C332 197 368 213 370 240`}
          stroke="#60A5FA"
          strokeOpacity="0.14"
          strokeWidth="6"
        />
        <path
          d={`M210 240C212 213 248 197 ${cx} 196C332 197 368 213 370 240`}
          pathLength={1}
          className={styles.draw}
          style={timing(1.4, { "--dur": "1.8s" })}
          stroke="#93C5FD"
          strokeOpacity="0.85"
          strokeWidth="1.3"
        />
        {/* travelling highlight on the dome edge */}
        <path
          d={`M210 240C212 213 248 197 ${cx} 196C332 197 368 213 370 240`}
          pathLength={1}
          className={`${styles.sweep} ${styles.desktopOnly}`}
          style={timing(3.6, { "--dur": "6.5s" })}
          stroke="#E0F2FE"
          strokeWidth="1.8"
        />

        {/* finial */}
        <path d={`M${cx} 196L${cx} 179`} pathLength={1} className={styles.draw} style={timing(2.4, { "--dur": "0.6s" })} stroke="#7DB3FF" strokeWidth="1.2" />
      </g>
      <circle cx={cx} cy={176} r={2.6} fill="#34D399" className={styles.fillIn} style={timing(2.8)} />
      <circle cx={cx} cy={176} r={8} fill="#34D399" className={styles.pulse} style={timing(3)} opacity="0.3" />

      {/* illuminated upper-storey windows */}
      <g>
        {windows
          .filter((w) => w.index % 4 === 1 || w.index % 7 === 3)
          .map((w) => {
            const top = r1(296 + 44 * w.s + 9);
            const width = r1(1.2 + 4.4 * w.s);
            const color = w.index % 13 === 0 ? "#FDBA74" : w.index % 3 === 0 ? "#93C5FD" : "#6EE7B7";
            return (
              <rect
                key={w.index}
                x={r1(w.x - width / 2)}
                y={top}
                width={width}
                height={15}
                rx={0.8}
                fill={color}
                opacity={0.85}
                className={styles.window}
                style={timing(2.4 + ((w.index * 37) % 11) * 0.12, {
                  "--b": `${5 + ((w.index * 17) % 5)}s`,
                })}
              />
            );
          })}
      </g>

      {/* data ring — near half passes in front */}
      <path d={frontArc(cx, 322, 270, 66)} stroke="#3B82F6" strokeOpacity="0.22" strokeWidth="1" fill="none" />
      <path
        d={frontArc(cx, 322, 270, 66)}
        pathLength={1}
        className={styles.flow}
        style={timing(-3.5, { "--dur": "7s" })}
        stroke="#60A5FA"
        strokeOpacity="0.85"
        strokeWidth="1.8"
        strokeLinecap="round"
        fill="none"
      />
    </g>
  );
}

/* =============================================================
   LEGISLATIVE ASSEMBLY
============================================================= */

const A = { cx: 622 };

/** Indo-Saracenic pointed arch, open at the bottom. */
function arch(x: number, bottom: number, top: number, width: number) {
  const shoulder = r1(top + width * 0.55);
  return `M${x} ${bottom}L${x} ${shoulder}Q${x} ${r1(top + width * 0.08)} ${r1(x + width / 2)} ${top}Q${r1(x + width)} ${r1(top + width * 0.08)} ${r1(x + width)} ${shoulder}L${r1(x + width)} ${bottom}`;
}

/** Onion dome / chhatri: base centre, half-width, apex height. */
function onion(cx: number, base: number, half: number, apex: number) {
  const h = base - apex;
  return `M${r1(cx - half)} ${base}C${r1(cx - half * 1.35)} ${r1(base - h * 0.3)} ${r1(cx - half * 0.75)} ${r1(base - h * 0.75)} ${cx} ${apex}C${r1(cx + half * 0.75)} ${r1(base - h * 0.75)} ${r1(cx + half * 1.35)} ${r1(base - h * 0.3)} ${r1(cx + half)} ${base}Z`;
}

const WING_ARCHES = [510, 534, 558, 670, 694, 718];
const TOWERS = [488, 756];

export function AssemblyBuilding() {
  const { cx } = A;

  const windows = [
    ...WING_ARCHES.map((x) => ({ x, b: 456, t: 428, w: 16 })),
    ...WING_ARCHES.map((x) => ({ x, b: 412, t: 392, w: 16 })),
    ...TOWERS.map((tx) => ({ x: tx - 7, b: 452, t: 428, w: 14 })),
    ...TOWERS.map((tx) => ({ x: tx - 7, b: 410, t: 386, w: 14 })),
    { x: 610, b: 392, t: 354, w: 24 },
    ...[605, 618, 631].map((x) => ({ x, b: 332, t: 318, w: 8 })),
  ].map((item, index) => ({ ...item, index }));

  const lit = windows.filter((w) => [1, 4, 6, 8, 11, 13, 15, 16, 18, 19].includes(w.index));
  const merlons = [
    ...Array.from({ length: 10 }, (_, i) => 506 + i * 8),
    ...Array.from({ length: 10 }, (_, i) => 664 + i * 8),
  ];

  return (
    <g>
      <defs>
        <linearGradient id="pv-a-stone" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#192842" />
          <stop offset="1" stopColor="#0C1424" />
        </linearGradient>
        <linearGradient id="pv-a-core" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#1D2F4C" />
          <stop offset="1" stopColor="#0E182A" />
        </linearGradient>
        <linearGradient id="pv-a-dome" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stopColor="#0F1B2D" />
          <stop offset="0.45" stopColor="#21385A" />
          <stop offset="1" stopColor="#0F1B2D" />
        </linearGradient>
        <linearGradient id="pv-a-door" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#10B981" stopOpacity="0.05" />
          <stop offset="1" stopColor="#10B981" stopOpacity="0.4" />
        </linearGradient>
      </defs>

      {/* ground shadow */}
      <ellipse cx={cx} cy={480} rx={184} ry={14} fill="#000" opacity="0.45" />

      {/* data ring around the dome — far half */}
      <path d={backArc(cx, 292, 64, 13)} stroke="#10B981" strokeOpacity="0.2" strokeWidth="1" fill="none" />

      {/* ---------- solid volumes ---------- */}
      <g className={styles.fillIn} style={timing(2)}>
        <rect x={462} y={462} width={320} height={14} fill="#0C1424" />
        <path d="M592 476L652 476L660 488L584 488Z" fill="#0A1220" />
        <rect x={474} y={384} width={296} height={78} fill="url(#pv-a-stone)" />
        {TOWERS.map((tx) => (
          <rect key={tx} x={tx - 14} y={350} width={28} height={112} fill="url(#pv-a-core)" />
        ))}
        <rect x={584} y={336} width={76} height={126} fill="url(#pv-a-core)" />
        <rect x={600} y={312} width={44} height={24} fill="url(#pv-a-stone)" />
        <path d={onion(cx, 312, 26, 246)} fill="url(#pv-a-dome)" />
        {TOWERS.map((tx) => (
          <path key={tx} d={onion(tx, 350, 13, 322)} fill="url(#pv-a-dome)" />
        ))}
        {[590, 654].map((c) => (
          <path key={c} d={onion(c, 336, 8, 317)} fill="url(#pv-a-dome)" />
        ))}
        {merlons.map((x) => (
          <rect key={x} x={x} y={379} width={4} height={5} fill="#1A2A44" />
        ))}
        {/* windows (dark recesses) */}
        {windows.map((w) => (
          <path key={w.index} d={`${arch(w.x, w.b, w.t, w.w)}Z`} fill="#060B16" />
        ))}
        {/* main entrance with warm-green interior light */}
        <path d={`${arch(606, 462, 404, 32)}Z`} fill="url(#pv-a-door)" />
      </g>

      {/* ---------- outlines ---------- */}
      <g fill="none" strokeLinecap="round" strokeLinejoin="round">
        {[
          { d: "M462 476L782 476", d0: 0.9 },
          { d: "M462 462L782 462", d0: 1 },
          { d: "M470 384L774 384", d0: 1.1 },
          { d: "M474 418L770 418", d0: 1.2 },
          { d: "M474 462L474 350L502 350L502 462", d0: 1 },
          { d: "M742 462L742 350L770 350L770 462", d0: 1 },
          { d: "M584 462L584 336L660 336L660 462", d0: 1.05 },
          { d: "M584 398L660 398", d0: 1.3 },
          { d: "M600 336L600 312L644 312L644 336", d0: 1.4 },
        ].map((line) => (
          <path
            key={line.d}
            d={line.d}
            pathLength={1}
            className={styles.draw}
            style={timing(line.d0, { "--dur": "1.9s" })}
            stroke={STONE_EDGE}
            strokeWidth="1.1"
          />
        ))}

        {/* arches */}
        {windows.map((w) => (
          <path
            key={w.index}
            d={arch(w.x, w.b, w.t, w.w)}
            pathLength={1}
            className={styles.draw}
            style={timing(1.5 + (w.index % 6) * 0.08, { "--dur": "1.2s" })}
            stroke="#4D6488"
            strokeOpacity="0.8"
            strokeWidth="0.9"
          />
        ))}
        <path
          d={arch(606, 462, 404, 32)}
          pathLength={1}
          className={styles.draw}
          style={timing(1.6, { "--dur": "1.4s" })}
          stroke="#34D399"
          strokeOpacity="0.7"
          strokeWidth="1.1"
        />

        {/* domes — glowing silhouettes */}
        <path d={onion(cx, 312, 26, 246)} stroke="#10B981" strokeOpacity="0.16" strokeWidth="6" />
        <path
          d={onion(cx, 312, 26, 246)}
          pathLength={1}
          className={styles.draw}
          style={timing(1.9, { "--dur": "1.8s" })}
          stroke="#34D399"
          strokeOpacity="0.9"
          strokeWidth="1.3"
        />
        <path
          d={onion(cx, 312, 26, 246)}
          pathLength={1}
          className={`${styles.sweep} ${styles.desktopOnly}`}
          style={timing(4.2, { "--dur": "5.5s" })}
          stroke="#D1FAE5"
          strokeWidth="1.8"
        />
        {[...TOWERS.map((tx) => onion(tx, 350, 13, 322)), ...[590, 654].map((c) => onion(c, 336, 8, 317))].map(
          (d, index) => (
            <path
              key={d}
              d={d}
              pathLength={1}
              className={styles.draw}
              style={timing(2.1 + index * 0.12, { "--dur": "1.2s" })}
              stroke="#34D399"
              strokeOpacity="0.6"
              strokeWidth="1"
            />
          )
        )}

        {/* finials */}
        {[
          `M${cx} 246L${cx} 231`,
          ...TOWERS.map((tx) => `M${tx} 322L${tx} 314`),
        ].map((d) => (
          <path key={d} d={d} pathLength={1} className={styles.draw} style={timing(3, { "--dur": "0.5s" })} stroke="#6EE7B7" strokeWidth="1" />
        ))}
      </g>
      <circle cx={cx} cy={228} r={2.6} fill="#F97316" className={styles.fillIn} style={timing(3.3)} />
      <circle cx={cx} cy={228} r={8} fill="#F97316" opacity="0.25" className={styles.pulse} style={timing(3.4)} />

      {/* illuminated windows */}
      {lit.map((w, index) => (
        <path
          key={w.index}
          d={`${arch(w.x + 2, w.b - 2, w.t + 3, w.w - 4)}Z`}
          fill={index === 3 ? "#FDBA74" : index % 3 === 0 ? "#93C5FD" : "#6EE7B7"}
          opacity={0.85}
          className={styles.window}
          style={timing(2.8 + ((index * 5) % 7) * 0.14, { "--b": `${5.5 + (index % 4)}s` })}
        />
      ))}

      {/* data ring around the dome — near half */}
      <path d={frontArc(cx, 292, 64, 13)} stroke="#10B981" strokeOpacity="0.3" strokeWidth="1" fill="none" />
      <path
        d={frontArc(cx, 292, 64, 13)}
        pathLength={1}
        className={styles.flow}
        style={timing(0, { "--dur": "4s" })}
        stroke="#6EE7B7"
        strokeWidth="1.6"
        strokeLinecap="round"
        fill="none"
      />
    </g>
  );
}
