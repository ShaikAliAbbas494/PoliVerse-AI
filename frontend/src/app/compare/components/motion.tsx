"use client";

import {
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";

/* =============================================================
   MOTION HELPERS
============================================================= */

const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

function subscribeToReducedMotion(callback: () => void) {
  const media = window.matchMedia(REDUCED_MOTION_QUERY);
  media.addEventListener("change", callback);

  return () => media.removeEventListener("change", callback);
}

/** True when the visitor asked the OS for reduced motion. */
export function usePrefersReducedMotion(): boolean {
  return useSyncExternalStore(
    subscribeToReducedMotion,
    () => window.matchMedia(REDUCED_MOTION_QUERY).matches,
    () => false
  );
}

/**
 * Animates from the previously shown value to `target`.
 * - Runs only when `target` changes (not on every render).
 * - A new target mid-animation continues from where it is.
 * - Reduced motion: jumps straight to the value.
 */
export function useCountUp(target: number, duration = 900): number {
  const reduced = usePrefersReducedMotion();
  const [value, setValue] = useState(0);
  const shown = useRef(0);

  useEffect(() => {
    const from = shown.current;
    const start = performance.now();
    let frame = 0;

    const step = (now: number) => {
      const progress = reduced
        ? 1
        : Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - progress, 3);
      const next = from + (target - from) * eased;

      shown.current = next;
      setValue(next);

      if (progress < 1) {
        frame = requestAnimationFrame(step);
      }
    };

    frame = requestAnimationFrame(step);

    return () => cancelAnimationFrame(frame);
  }, [target, duration, reduced]);

  return value;
}

/**
 * A number that counts up. Only this tiny component re-renders
 * per animation frame, not the card or chart around it.
 * The final frame always shows exactly `format(value)`.
 */
export function AnimatedNumber({
  value,
  format,
  className,
}: {
  value: number;
  format: (value: number) => string;
  className?: string;
}) {
  const animated = useCountUp(value);

  return (
    <span className={className}>
      {/* Screen readers get the real value, not every frame. */}
      <span aria-hidden="true">{format(animated)}</span>
      <span className="sr-only">{format(value)}</span>
    </span>
  );
}
