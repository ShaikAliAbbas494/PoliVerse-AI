"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

/* =============================================================
   DARK NAVIGATION (comparison experience)
   -------------------------------------------------------------
   Primary navigation: Home, Analytics, Insights, Compare, News.
   Also used by /news: pass active="/news" (default "/compare").
   Methodology and About are no longer destinations: the
   methodology lives in expandable panels next to the analytics
   it explains, and project identity is in the footer.
============================================================= */

const NAV_LINKS = [
  { label: "Home", href: "/" },
  { label: "Analytics", href: "/#analytics" },
  { label: "Insights", href: "/#insights" },
  { label: "Compare", href: "/compare" },
  { label: "News", href: "/news" },
];

export default function CompareNav({
  active = "/compare",
}: {
  active?: "/compare" | "/news";
}) {
  const NAV_ITEMS = NAV_LINKS.map((item) => ({
    ...item,
    active: item.href === active,
  }));
  const [open, setOpen] = useState(false);
  const [scrolled, setScrolled] = useState(false);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 8);

    window.addEventListener("scroll", onScroll, { passive: true });

    return () => window.removeEventListener("scroll", onScroll);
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

  return (
    <header
      className={`sticky top-0 z-50 border-b transition-colors duration-300 ${
        scrolled
          ? "border-[#263449] bg-[#080D18]/85 backdrop-blur-xl"
          : "border-transparent bg-[#080D18]/40 backdrop-blur-md"
      }`}
    >
      <div className="mx-auto flex h-16 max-w-[1360px] items-center justify-between px-5 md:h-[72px] md:px-8">
        <Link
          href="/"
          className="group flex items-center gap-3 rounded-xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/60"
        >
          <Logo />

          <div>
            <div className="text-[15px] font-bold tracking-[0.16em] text-[#F8FAFC]">
              POLIVERSE <span className="text-[#10B981]">AI</span>
            </div>

            <div className="mt-0.5 hidden text-[9px] font-medium uppercase tracking-[0.24em] text-[#64748B] sm:block">
              Political Intelligence Platform
            </div>
          </div>
        </Link>

        {/* Desktop */}
        <nav
          aria-label="Main"
          className="hidden items-center gap-1 rounded-full border border-[#263449] bg-[#0B1220]/70 p-1 lg:flex"
        >
          {NAV_ITEMS.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              aria-current={item.active ? "page" : undefined}
              className={`rounded-full px-4 py-2 text-[13px] font-medium transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/60 ${
                item.active
                  ? "bg-[#10B981]/15 text-[#34D399] shadow-[inset_0_0_0_1px_rgba(16,185,129,0.35),0_0_20px_-6px_rgba(16,185,129,0.6)]"
                  : "text-[#94A3B8] hover:bg-white/[0.04] hover:text-[#F8FAFC]"
              }`}
            >
              {item.label}
            </Link>
          ))}
        </nav>

        <div className="hidden items-center lg:flex">
          <span className="rounded-full border border-[#263449] px-3 py-1.5 text-[11px] font-medium text-[#64748B]">
            v1.0
          </span>
        </div>

        {/* Mobile toggle */}
        <button
          type="button"
          onClick={() => setOpen((value) => !value)}
          aria-expanded={open}
          aria-controls="compare-mobile-nav"
          aria-label={open ? "Close menu" : "Open menu"}
          className="flex h-10 w-10 items-center justify-center rounded-xl border border-[#263449] bg-[#111B2B] text-[#CBD5E1] transition hover:border-[#334155] hover:text-white active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/60 lg:hidden"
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

      {/* Mobile panel */}
      <div
        id="compare-mobile-nav"
        className={`grid overflow-hidden border-t border-[#263449] bg-[#080D18]/95 backdrop-blur-xl transition-[grid-template-rows,opacity] duration-300 lg:hidden ${
          open
            ? "grid-rows-[1fr] opacity-100"
            : "pointer-events-none grid-rows-[0fr] border-transparent opacity-0"
        }`}
      >
        <nav aria-label="Main mobile" className="min-h-0">
          <ul className="space-y-1 px-5 py-3">
            {NAV_ITEMS.map((item) => (
              <li key={item.href}>
                <Link
                  href={item.href}
                  tabIndex={open ? undefined : -1}
                  onClick={() => setOpen(false)}
                  aria-current={item.active ? "page" : undefined}
                  className={`flex items-center justify-between rounded-xl px-4 py-3 text-sm font-medium transition ${
                    item.active
                      ? "bg-[#10B981]/12 text-[#34D399]"
                      : "text-[#CBD5E1] hover:bg-white/[0.04]"
                  }`}
                >
                  {item.label}
                  {item.active && (
                    <span className="h-1.5 w-1.5 rounded-full bg-[#10B981]" />
                  )}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
      </div>
    </header>
  );
}

function Logo() {
  return (
    <div className="relative flex h-10 w-10 items-center justify-center rounded-xl border border-[#263449] bg-gradient-to-br from-[#162235] to-[#0B1220] shadow-[0_0_24px_-8px_rgba(16,185,129,0.55)] transition-transform duration-300 group-hover:scale-105">
      <div className="flex h-6 w-6 items-center justify-center rounded-full border-[2.5px] border-[#10B981]">
        <div className="h-2.5 w-2.5 rounded-full border-2 border-[#F97316]" />
      </div>
    </div>
  );
}
