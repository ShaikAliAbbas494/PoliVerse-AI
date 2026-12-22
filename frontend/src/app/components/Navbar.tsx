"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

/* =============================================================
   HOME NAVIGATION — Dark Intelligence theme
   -------------------------------------------------------------
   Primary navigation: Home, Analytics, Insights (sections of
   this page, with scroll tracking) and Compare (its own route).
   The status badge reflects the real GET /status check made by
   the page; it never claims "online" on its own.
============================================================= */

export type ApiStatus = "checking" | "online" | "offline";

const SECTION_ITEMS = [
  { label: "Home", target: "home" },
  { label: "Analytics", target: "analytics" },
  { label: "Insights", target: "insights" },
];

const NAVBAR_OFFSET = 88;

export default function Navbar({
  status = "checking",
}: {
  status?: ApiStatus;
}) {
  const [active, setActive] = useState("home");
  const [scrolled, setScrolled] = useState(false);
  const [open, setOpen] = useState(false);

  /* ---------- scroll tracking ---------- */

  useEffect(() => {
    const handleScroll = () => {
      setScrolled(window.scrollY > 8);

      const sections = SECTION_ITEMS.map((item) => {
        const element = document.getElementById(item.target);

        if (!element) {
          return null;
        }

        return {
          id: item.target,
          top: Math.abs(element.getBoundingClientRect().top - 130),
        };
      }).filter(Boolean) as { id: string; top: number }[];

      if (sections.length === 0) {
        return;
      }

      const closest = sections.reduce((previous, current) =>
        current.top < previous.top ? current : previous
      );

      setActive(closest.id);
    };

    window.addEventListener("scroll", handleScroll, { passive: true });

    handleScroll();

    return () => window.removeEventListener("scroll", handleScroll);
  }, []);

  useEffect(() => {
    if (!open) {
      return;
    }

    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
      }
    };

    window.addEventListener("keydown", onKey);

    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  const handleNavigation = (
    event: React.MouseEvent<HTMLAnchorElement>,
    target: string
  ) => {
    event.preventDefault();
    setOpen(false);

    const element = document.getElementById(target);

    if (!element) {
      return;
    }

    const top =
      element.getBoundingClientRect().top + window.scrollY - NAVBAR_OFFSET;

    const reduced = window.matchMedia(
      "(prefers-reduced-motion: reduce)"
    ).matches;

    window.scrollTo({ top, behavior: reduced ? "auto" : "smooth" });
    setActive(target);
  };

  return (
    <header
      className={`sticky top-0 z-50 border-b transition-colors duration-300 ${
        scrolled || open
          ? "border-[#263449] bg-[#080D18]/85 backdrop-blur-xl"
          : "border-transparent bg-[#080D18]/40 backdrop-blur-md"
      }`}
    >
      <div className="mx-auto flex h-16 max-w-[1360px] items-center justify-between px-5 md:h-[72px] md:px-8">
        {/* Brand */}
        <a
          href="#home"
          onClick={(event) => handleNavigation(event, "home")}
          className="group flex items-center gap-3 rounded-xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/60"
        >
          <div className="relative flex h-10 w-10 items-center justify-center rounded-xl border border-[#263449] bg-gradient-to-br from-[#162235] to-[#0B1220] shadow-[0_0_24px_-8px_rgba(16,185,129,0.55)] transition-transform duration-300 group-hover:scale-105">
            <div className="flex h-6 w-6 items-center justify-center rounded-full border-[2.5px] border-[#10B981]">
              <div className="h-2.5 w-2.5 rounded-full border-2 border-[#F97316]" />
            </div>
          </div>

          <div>
            <div className="text-[15px] font-bold tracking-[0.16em] text-[#F8FAFC]">
              POLIVERSE <span className="text-[#10B981]">AI</span>
            </div>
            <div className="mt-0.5 hidden text-[9px] font-medium uppercase tracking-[0.24em] text-[#64748B] sm:block">
              Political Intelligence Platform
            </div>
          </div>
        </a>

        {/* Desktop navigation */}
        <nav
          aria-label="Main"
          className="hidden items-center gap-1 rounded-full border border-[#263449] bg-[#0B1220]/70 p-1 md:flex"
        >
          {SECTION_ITEMS.map((item) => {
            const isActive = active === item.target;

            return (
              <a
                key={item.target}
                href={`#${item.target}`}
                onClick={(event) => handleNavigation(event, item.target)}
                aria-current={isActive ? "location" : undefined}
                className={`rounded-full px-4 py-2 text-[13px] font-medium transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/60 ${
                  isActive
                    ? "bg-[#10B981]/15 text-[#34D399] shadow-[inset_0_0_0_1px_rgba(16,185,129,0.35),0_0_20px_-6px_rgba(16,185,129,0.6)]"
                    : "text-[#94A3B8] hover:bg-white/[0.04] hover:text-[#F8FAFC]"
                }`}
              >
                {item.label}
              </a>
            );
          })}

          <Link
            href="/compare"
            className="rounded-full px-4 py-2 text-[13px] font-medium text-[#94A3B8] transition-all duration-200 hover:bg-white/[0.04] hover:text-[#F8FAFC] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/60"
          >
            Compare
          </Link>

          <Link
            href="/news"
            className="rounded-full px-4 py-2 text-[13px] font-medium text-[#94A3B8] transition-all duration-200 hover:bg-white/[0.04] hover:text-[#F8FAFC] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/60"
          >
            News
          </Link>
        </nav>

        <div className="flex items-center gap-2">
          <StatusPill status={status} />

          {/* Mobile toggle */}
          <button
            type="button"
            onClick={() => setOpen((value) => !value)}
            aria-expanded={open}
            aria-controls="home-mobile-nav"
            aria-label={open ? "Close menu" : "Open menu"}
            className="flex h-10 w-10 items-center justify-center rounded-xl border border-[#263449] bg-[#111B2B] text-[#CBD5E1] transition hover:border-[#334155] hover:text-white active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/60 md:hidden"
          >
            <span className="relative block h-3 w-4" aria-hidden="true">
              <span
                className={`absolute left-0 top-0 h-0.5 w-4 rounded bg-current transition-transform duration-300 ${
                  open ? "translate-y-[5px] rotate-45" : ""
                }`}
              />
              <span
                className={`absolute left-0 top-[5px] h-0.5 w-4 rounded bg-current transition-opacity duration-200 ${
                  open ? "opacity-0" : ""
                }`}
              />
              <span
                className={`absolute left-0 top-[10px] h-0.5 w-4 rounded bg-current transition-transform duration-300 ${
                  open ? "-translate-y-[5px] -rotate-45" : ""
                }`}
              />
            </span>
          </button>
        </div>
      </div>

      {/* Mobile panel */}
      <div
        id="home-mobile-nav"
        className={`grid overflow-hidden border-t bg-[#080D18]/95 backdrop-blur-xl transition-[grid-template-rows,opacity] duration-300 md:hidden ${
          open
            ? "grid-rows-[1fr] border-[#263449] opacity-100"
            : "pointer-events-none grid-rows-[0fr] border-transparent opacity-0"
        }`}
      >
        <nav aria-label="Main mobile" className="min-h-0">
          <ul className="space-y-1 px-5 py-3">
            {SECTION_ITEMS.map((item) => (
              <li key={item.target}>
                <a
                  href={`#${item.target}`}
                  tabIndex={open ? undefined : -1}
                  onClick={(event) => handleNavigation(event, item.target)}
                  className={`flex items-center justify-between rounded-xl px-4 py-3 text-sm font-medium transition ${
                    active === item.target
                      ? "bg-[#10B981]/12 text-[#34D399]"
                      : "text-[#CBD5E1] hover:bg-white/[0.04]"
                  }`}
                >
                  {item.label}
                  {active === item.target && (
                    <span className="h-1.5 w-1.5 rounded-full bg-[#10B981]" />
                  )}
                </a>
              </li>
            ))}

            <li>
              <Link
                href="/compare"
                tabIndex={open ? undefined : -1}
                onClick={() => setOpen(false)}
                className="flex items-center justify-between rounded-xl px-4 py-3 text-sm font-medium text-[#CBD5E1] transition hover:bg-white/[0.04]"
              >
                Compare
                <span className="text-[#64748B]" aria-hidden="true">
                  →
                </span>
              </Link>
            </li>

            <li>
              <Link
                href="/news"
                tabIndex={open ? undefined : -1}
                onClick={() => setOpen(false)}
                className="flex items-center justify-between rounded-xl px-4 py-3 text-sm font-medium text-[#CBD5E1] transition hover:bg-white/[0.04]"
              >
                News
                <span className="text-[#64748B]" aria-hidden="true">
                  →
                </span>
              </Link>
            </li>
          </ul>
        </nav>
      </div>
    </header>
  );
}

/* Real backend status from GET /status (checked by the page). */
function StatusPill({ status }: { status: ApiStatus }) {
  const styles = {
    checking: {
      label: "Checking API",
      className: "border-[#334155] bg-[#111B2B] text-[#94A3B8]",
      dot: "bg-[#64748B]",
    },
    online: {
      label: "API online",
      className: "border-emerald-400/25 bg-emerald-400/[0.08] text-emerald-300",
      dot: "bg-emerald-400",
    },
    offline: {
      label: "API offline",
      className: "border-rose-400/25 bg-rose-500/[0.08] text-rose-300",
      dot: "bg-rose-400",
    },
  }[status];

  return (
    <span
      role="status"
      className={`hidden items-center gap-2 rounded-full border px-3 py-1.5 text-[11px] font-medium sm:flex ${styles.className}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${styles.dot}`} aria-hidden="true" />
      {styles.label}
    </span>
  );
}
