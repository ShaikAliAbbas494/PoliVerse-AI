"use client";

import {
  useEffect,
  useRef,
  useState,
  type CSSProperties,
} from "react";

import { usePrefersReducedMotion } from "../../compare/components/motion";
import {
  AssemblyBuilding,
  ParliamentBuilding,
} from "./ArchitecturalBuilding";
import IntelligenceParticles from "./IntelligenceParticles";
import styles from "./scene.module.css";

/* =============================================================
   PARLIAMENT SCENE
   -------------------------------------------------------------
   A layered, cinematic illustration of India's national and
   state legislatures. Layers (back → front):

     atmosphere → Parliament → data streams → Assembly

   Each layer is offset by pointer parallax at a different depth.
   JS here only (1) writes --px/--py on pointer move, batched to
   one write per frame, (2) pauses every animation while the
   scene is off screen, and (3) shows the hover / tap labels.
   With reduced motion there is no parallax and no movement.
============================================================= */

type Structure = "parliament" | "assembly";

const STRUCTURES: Record<
  Structure,
  {
    title: string;
    detail: string;
    accent: string;
    hit: CSSProperties;
    tip: CSSProperties;
  }
> = {
  parliament: {
    title: "National Legislature",
    detail: "Inspired by Sansad Bhavan, New Delhi",
    accent: "#60A5FA",
    hit: { left: "6.75%", top: "18.6%", width: "59%", height: "68.8%" },
    tip: { left: "36.25%", top: "17.2%", "--shift": "-50%" } as CSSProperties,
  },
  assembly: {
    title: "State Legislature",
    detail: "Inspired by the Telangana Legislative Assembly",
    accent: "#34D399",
    hit: { left: "57.75%", top: "30.7%", width: "40%", height: "61.9%" },
    tip: { left: "77.75%", top: "29.3%", "--shift": "-74%" } as CSSProperties,
  },
};

/** The drawing lives in an 800×520 space; the top 90 units are empty
 *  sky, so the visible frame starts lower to let the architecture
 *  fill the hero. Hit areas / labels below are % of this frame. */
const VIEWBOX = "0 90 800 430";

const depth = (value: number) => ({ "--depth": value }) as CSSProperties;

export default function ParliamentScene() {
  const sceneRef = useRef<HTMLDivElement>(null);
  const visibleRef = useRef(true);
  const pointerTypeRef = useRef<string>("mouse");
  const reducedMotion = usePrefersReducedMotion();
  const [active, setActive] = useState<Structure | null>(null);

  /* ---------- pause everything while off screen ---------- */
  useEffect(() => {
    const scene = sceneRef.current;
    if (!scene) return;

    const svgs = Array.from(scene.querySelectorAll("svg"));
    const apply = () => {
      const running = visibleRef.current && !reducedMotion;
      scene.dataset.paused = running ? "false" : "true";
      svgs.forEach((svg) =>
        running ? svg.unpauseAnimations() : svg.pauseAnimations()
      );
    };

    apply();

    if (typeof IntersectionObserver === "undefined") return;

    const observer = new IntersectionObserver(([entry]) => {
      visibleRef.current = entry.isIntersecting;
      apply();
    });
    observer.observe(scene);

    return () => observer.disconnect();
  }, [reducedMotion]);

  /* ---------- pointer parallax (fine pointers only) ---------- */
  useEffect(() => {
    const scene = sceneRef.current;
    if (!scene || reducedMotion) return;
    if (!window.matchMedia("(pointer: fine)").matches) return;

    let frame = 0;
    let lastX = 0;
    let lastY = 0;

    const write = () => {
      frame = 0;
      const rect = scene.getBoundingClientRect();
      const clamp = (n: number) => Math.max(-1, Math.min(1, n));
      const x = clamp((lastX - (rect.left + rect.width / 2)) / (rect.width / 2));
      const y = clamp((lastY - (rect.top + rect.height / 2)) / (rect.height / 2));
      scene.style.setProperty("--px", x.toFixed(3));
      scene.style.setProperty("--py", y.toFixed(3));
    };

    const onMove = (event: PointerEvent) => {
      if (!visibleRef.current || event.pointerType !== "mouse") return;
      lastX = event.clientX;
      lastY = event.clientY;
      if (!frame) frame = requestAnimationFrame(write);
    };

    const reset = () => {
      scene.style.setProperty("--px", "0");
      scene.style.setProperty("--py", "0");
    };

    window.addEventListener("pointermove", onMove, { passive: true });
    document.documentElement.addEventListener("pointerleave", reset);

    return () => {
      window.removeEventListener("pointermove", onMove);
      document.documentElement.removeEventListener("pointerleave", reset);
      if (frame) cancelAnimationFrame(frame);
      reset();
    };
  }, [reducedMotion]);

  /* ---------- dismiss a tapped label ---------- */
  useEffect(() => {
    if (!active) return;

    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as HTMLElement | null;
      if (!target?.closest("[data-structure]")) setActive(null);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setActive(null);
    };

    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [active]);

  const hitArea = (id: Structure) => {
    const info = STRUCTURES[id];
    return (
      <button
        type="button"
        data-structure={id}
        className={styles.hit}
        style={info.hit}
        aria-label={`${info.title} — ${info.detail}`}
        aria-describedby={`pv-scene-tip-${id}`}
        onPointerDown={(event) => {
          pointerTypeRef.current = event.pointerType;
        }}
        onPointerEnter={(event) => {
          if (event.pointerType === "mouse") setActive(id);
        }}
        onPointerLeave={(event) => {
          if (event.pointerType === "mouse")
            setActive((current) => (current === id ? null : current));
        }}
        onFocus={(event) => {
          // Keyboard focus only — a tap also focuses the button,
          // and the click handler decides what a tap does.
          if (event.currentTarget.matches(":focus-visible")) setActive(id);
        }}
        onBlur={() =>
          setActive((current) => (current === id ? null : current))
        }
        onClick={() => {
          if (pointerTypeRef.current === "mouse") setActive(id);
          else setActive((current) => (current === id ? null : id));
          pointerTypeRef.current = "mouse";
        }}
      />
    );
  };

  const tip = (id: Structure) => {
    const info = STRUCTURES[id];
    return (
      <div
        id={`pv-scene-tip-${id}`}
        role="tooltip"
        className={styles.tip}
        style={info.tip}
        data-show={active === id}
      >
        <div className="rounded-xl border border-[#263449] bg-[#0B1220]/95 px-3 py-2 shadow-[0_18px_40px_-18px_rgba(0,0,0,0.9)] backdrop-blur">
          <div className="flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.18em] text-[#F8FAFC]">
            <span
              className="h-1.5 w-1.5 rounded-full"
              style={{ backgroundColor: info.accent, boxShadow: `0 0 8px ${info.accent}` }}
              aria-hidden="true"
            />
            {info.title}
          </div>
          <div className="mt-0.5 text-[10px] text-[#94A3B8]">{info.detail}</div>
        </div>
      </div>
    );
  };

  return (
    <figure className="relative m-0">
      <div
        ref={sceneRef}
        className={styles.scene}
        data-active={active ?? undefined}
        data-paused="false"
      >
        {/* ---------- atmosphere ---------- */}
        <div className={styles.layer} style={depth(-6)}>
          <div className={`${styles.layerInner} ${styles.rise}`}>
            <svg viewBox={VIEWBOX} className={`${styles.svg} ${styles.bgMask}`} aria-hidden="true">
              <Atmosphere />
            </svg>
          </div>
        </div>

        {/* ---------- national legislature ---------- */}
        <div className={`${styles.layer} ${styles.parliamentLayer}`} style={depth(9)}>
          <div className={`${styles.layerInner} ${styles.rise}`} style={{ "--d": "0.1s" } as CSSProperties}>
            <svg viewBox={VIEWBOX} className={styles.svg} aria-hidden="true">
              <ParliamentBuilding />
            </svg>
            {hitArea("parliament")}
          </div>
        </div>

        {/* ---------- data streams ---------- */}
        <div className={styles.layer} style={depth(14)}>
          <svg viewBox={VIEWBOX} className={styles.svg} aria-hidden="true">
            <IntelligenceParticles />
          </svg>
        </div>

        {/* ---------- state legislature ---------- */}
        <div className={`${styles.layer} ${styles.assemblyLayer}`} style={depth(20)}>
          <div className={`${styles.layerInner} ${styles.rise}`} style={{ "--d": "0.5s" } as CSSProperties}>
            <svg viewBox={VIEWBOX} className={styles.svg} aria-hidden="true">
              <AssemblyBuilding />
            </svg>
            {hitArea("assembly")}
          </div>
        </div>

        {/* ---------- labels (above every layer, same depth as their building) ---------- */}
        <div className={styles.layer} style={depth(9)}>
          {tip("parliament")}
        </div>
        <div className={styles.layer} style={depth(20)}>
          {tip("assembly")}
        </div>
      </div>

      <figcaption className="mt-1 text-right text-[10px] uppercase tracking-[0.18em] text-[#64748B]">
        Illustration · Sansad Bhavan &amp; Telangana Legislative Assembly
      </figcaption>
    </figure>
  );
}

/* =============================================================
   ATMOSPHERE — halos, light shafts, perspective ground grid
============================================================= */

function Atmosphere() {
  const fanEnds = Array.from({ length: 17 }, (_, i) => -400 + i * 100);

  return (
    <g>
      <defs>
        <radialGradient id="pv-halo-p" cx="290" cy="300" r="300" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#10B981" stopOpacity="0.16" />
          <stop offset="1" stopColor="#10B981" stopOpacity="0" />
        </radialGradient>
        <radialGradient id="pv-halo-a" cx="622" cy="320" r="240" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#3B82F6" stopOpacity="0.16" />
          <stop offset="1" stopColor="#3B82F6" stopOpacity="0" />
        </radialGradient>
        <linearGradient id="pv-shaft" x1="0" y1="1" x2="0" y2="0">
          <stop offset="0" stopColor="#A7F3D0" stopOpacity="0.14" />
          <stop offset="1" stopColor="#A7F3D0" stopOpacity="0" />
        </linearGradient>
        <linearGradient id="pv-grid-fade" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#fff" stopOpacity="0" />
          <stop offset="0.4" stopColor="#fff" stopOpacity="1" />
          <stop offset="1" stopColor="#fff" stopOpacity="0.2" />
        </linearGradient>
        <mask id="pv-grid-mask">
          <rect x="0" y="456" width="800" height="64" fill="url(#pv-grid-fade)" />
        </mask>
      </defs>

      <rect width="800" height="520" fill="url(#pv-halo-p)" />
      <rect width="800" height="520" fill="url(#pv-halo-a)" />

      {/* light shafts above the domes */}
      <path d="M270 0L310 0L298 188L282 188Z" fill="url(#pv-shaft)" />
      <path d="M606 0L638 0L628 236L616 236Z" fill="url(#pv-shaft)" opacity="0.8" />

      {/* horizon glow */}
      <ellipse cx="400" cy="470" rx="420" ry="26" fill="#10B981" opacity="0.06" />

      {/* perspective ground grid */}
      <g mask="url(#pv-grid-mask)" stroke="#22324B" strokeWidth="0.8" className={styles.desktopOnly}>
        {fanEnds.map((xb) => (
          <line key={xb} x1={400 + (xb - 400) * 0.5} y1={466} x2={xb} y2={520} />
        ))}
        {[470, 478, 490, 506].map((y) => (
          <line key={y} x1={0} y1={y} x2={800} y2={y} />
        ))}
      </g>
    </g>
  );
}
