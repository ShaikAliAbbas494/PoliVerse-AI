"use client";

import Image from "next/image";
import {
  useEffect,
  useId,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";

import { INTERVALS } from "../../../api/compare";
import {
  SIDE_COLORS,
  TARGET_OPTIONS,
  findTarget,
  type TargetOption,
} from "../../../lib/targets";
import motion from "../motion.module.css";
import { delay } from "./ui";

export type CompareSettings = {
  targetA: string;
  targetB: string;
  startDate: string;
  endDate: string;
  interval: string;
};

type CompareControlsProps = {
  initial: CompareSettings;
  loading: boolean;
  onApply: (settings: CompareSettings) => void;
  validate: (settings: CompareSettings) => string | null;
};

const INTERVAL_LABELS: Record<string, string> = {
  day: "Daily",
  week: "Weekly",
  month: "Monthly",
};

const labelClass =
  "mb-2 block text-[10px] font-semibold uppercase tracking-[0.2em] text-[#64748B]";

const fieldClass =
  "h-12 w-full rounded-xl border border-[#263449] bg-[#0B1220] px-3.5 text-sm font-medium text-[#F8FAFC] outline-none transition duration-200 hover:border-[#334155] focus:border-emerald-400/60 focus:ring-4 focus:ring-emerald-400/10";

/* =============================================================
   COMPARISON CONTROLS
   -------------------------------------------------------------
   Edits a local draft; nothing is fetched until "Compare" is
   pressed, which writes the settings to the URL.
============================================================= */

export default function CompareControls({
  initial,
  loading,
  onApply,
  validate,
}: CompareControlsProps) {
  const [draft, setDraft] = useState<CompareSettings>(initial);
  const [error, setError] = useState<string | null>(null);
  const [swapTurns, setSwapTurns] = useState(0);

  const update = (patch: Partial<CompareSettings>) => {
    setDraft((previous) => ({ ...previous, ...patch }));
    setError(null);
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();

    const next: CompareSettings = {
      ...draft,
      targetA: draft.targetA.trim(),
      targetB: draft.targetB.trim(),
    };

    const problem = validate(next);

    if (problem) {
      setError(problem);
      return;
    }

    onApply(next);
  };

  const swap = () => {
    update({ targetA: draft.targetB, targetB: draft.targetA });
    setSwapTurns((turns) => turns + 1);
  };

  const clearDates = () => update({ startDate: "", endDate: "" });

  const changed =
    JSON.stringify(draft) !== JSON.stringify(initial);

  return (
    <form
      onSubmit={handleSubmit}
      style={delay(320)}
      className={`${motion.fadeUp} relative z-30 rounded-[24px] border border-[#263449] bg-gradient-to-b from-[#111B2B] to-[#0E1726] p-5 shadow-[0_30px_80px_-40px_rgba(0,0,0,0.9)] sm:p-6`}
      aria-label="Comparison settings"
    >
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-[0.22em] text-[#10B981]">
            Leader vs Leader
          </div>
          <h2 className="mt-1 text-lg font-semibold tracking-tight text-[#F8FAFC]">
            Configure comparison
          </h2>
        </div>

        <p className="text-xs text-[#64748B]">
          All stored YouTube comments · dates in UTC
        </p>
      </div>

      {/* Targets */}
      <div className="grid items-end gap-3 lg:grid-cols-[1fr_auto_1fr] lg:gap-4">
        <TargetPicker
          label="Target A"
          side="target_a"
          value={draft.targetA}
          other={draft.targetB}
          onChange={(value) => update({ targetA: value })}
        />

        <div className="flex justify-center lg:pb-1">
          <button
            type="button"
            onClick={swap}
            className="group flex h-11 items-center gap-2 rounded-full border border-[#263449] bg-[#162235] px-4 text-[12px] font-semibold text-[#94A3B8] transition duration-200 hover:border-emerald-400/40 hover:text-[#F8FAFC] hover:shadow-[0_0_24px_-8px_rgba(16,185,129,0.7)] active:scale-95 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-emerald-400/20"
            aria-label="Swap target A and target B"
          >
            <span
              key={swapTurns}
              className={`inline-block text-base leading-none ${
                swapTurns > 0 ? motion.spin : ""
              }`}
              aria-hidden="true"
            >
              ⇄
            </span>
            Swap
          </button>
        </div>

        <TargetPicker
          label="Target B"
          side="target_b"
          value={draft.targetB}
          other={draft.targetA}
          onChange={(value) => update({ targetB: value })}
        />
      </div>

      <div className="my-5 h-px bg-gradient-to-r from-transparent via-[#263449] to-transparent" />

      {/* Dates, interval, submit */}
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-[1fr_1fr_auto_auto]">
        <div>
          <label htmlFor="start-date" className={labelClass}>
            From <span className="normal-case tracking-normal">(optional)</span>
          </label>

          <input
            id="start-date"
            type="date"
            value={draft.startDate}
            max={draft.endDate || undefined}
            onChange={(event) =>
              update({ startDate: event.target.value })
            }
            className={fieldClass}
          />
        </div>

        <div>
          <label htmlFor="end-date" className={labelClass}>
            To <span className="normal-case tracking-normal">(inclusive, optional)</span>
          </label>

          <input
            id="end-date"
            type="date"
            value={draft.endDate}
            min={draft.startDate || undefined}
            onChange={(event) =>
              update({ endDate: event.target.value })
            }
            className={fieldClass}
          />
        </div>

        <IntervalSelector
          value={draft.interval}
          onChange={(interval) => update({ interval })}
        />

        <div className="flex items-end gap-2">
          {(draft.startDate || draft.endDate) && (
            <button
              type="button"
              onClick={clearDates}
              className="h-12 rounded-xl px-4 text-[13px] font-medium text-[#94A3B8] transition hover:bg-white/[0.04] hover:text-[#F8FAFC] active:scale-[0.98]"
            >
              All dates
            </button>
          )}

          <button
            type="submit"
            disabled={loading}
            className={`relative h-12 flex-1 overflow-hidden rounded-xl bg-[#10B981] px-7 text-[13px] font-semibold text-[#04120C] shadow-[0_0_0_1px_rgba(16,185,129,0.4),0_10px_30px_-10px_rgba(16,185,129,0.8)] transition duration-200 hover:bg-[#34D399] hover:shadow-[0_0_0_1px_rgba(52,211,153,0.6),0_12px_36px_-8px_rgba(16,185,129,0.9)] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-emerald-400/30 disabled:cursor-wait disabled:bg-[#10B981]/50 disabled:shadow-none xl:flex-none ${
              changed && !loading ? "ring-2 ring-emerald-300/40 ring-offset-2 ring-offset-[#111B2B]" : ""
            }`}
          >
            {loading ? (
              <span className="flex items-center justify-center gap-2">
                <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-[#04120C]/30 border-t-[#04120C] motion-reduce:animate-none" />
                Comparing…
              </span>
            ) : (
              "Compare"
            )}
          </button>
        </div>
      </div>

      {error && (
        <p
          role="alert"
          className={`${motion.fadeIn} mt-4 rounded-xl border border-rose-400/25 bg-rose-500/[0.07] px-3.5 py-2.5 text-[13px] font-medium text-rose-300`}
        >
          {error}
        </p>
      )}
    </form>
  );
}

/* =============================================================
   INTERVAL — segmented control with a sliding indicator
============================================================= */

function IntervalSelector({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const index = (INTERVALS as readonly string[]).indexOf(value);

  return (
    <div>
      <span id="interval-label" className={labelClass}>
        Timeline interval
      </span>

      <div
        role="radiogroup"
        aria-labelledby="interval-label"
        className="relative grid h-12 grid-cols-3 rounded-xl border border-[#263449] bg-[#0B1220] p-1"
      >
        {index >= 0 && (
          <span
            className="absolute bottom-1 top-1 rounded-lg bg-[#162235] shadow-[inset_0_0_0_1px_rgba(16,185,129,0.35),0_0_18px_-6px_rgba(16,185,129,0.6)] transition-transform duration-300 ease-out motion-reduce:transition-none"
            style={{
              left: 4,
              width: "calc((100% - 8px) / 3)",
              transform: `translateX(${index * 100}%)`,
            }}
            aria-hidden="true"
          />
        )}

        {INTERVALS.map((interval) => {
          const active = interval === value;

          return (
            <button
              key={interval}
              type="button"
              role="radio"
              aria-checked={active}
              onClick={() => onChange(interval)}
              className={`relative z-10 rounded-lg px-3 text-[13px] font-medium transition-colors duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/50 sm:px-4 ${
                active
                  ? "text-[#F8FAFC]"
                  : "text-[#64748B] hover:text-[#CBD5E1]"
              }`}
            >
              {INTERVAL_LABELS[interval]}
            </button>
          );
        })}
      </div>

      {index < 0 && (
        <p className="mt-1.5 text-[11px] text-amber-300">
          “{value || "none"}” is not a supported interval.
        </p>
      )}
    </div>
  );
}

/* =============================================================
   TARGET PICKER — accessible listbox with leader photos
   -------------------------------------------------------------
   Offers the five canonical targets. A value that arrived via
   the URL as an alias (e.g. "Revanth" or "TRS") is kept as an
   extra option; the backend resolves or rejects it.
============================================================= */

type PickerOption = {
  value: string;
  label: string;
  detail: string;
  option?: TargetOption;
};

function TargetPicker({
  label,
  side,
  value,
  other,
  onChange,
}: {
  label: string;
  side: "target_a" | "target_b";
  value: string;
  other: string;
  onChange: (value: string) => void;
}) {
  const id = useId();
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);

  const color = SIDE_COLORS[side];
  const known = findTarget(value);

  const options: PickerOption[] = [
    ...(known || !value
      ? []
      : [{ value, label: value, detail: "Alias · resolved by the server" }]),
    ...TARGET_OPTIONS.map((option) => ({
      value: option.name,
      label: option.name,
      detail: option.kind,
      option,
    })),
  ];

  const selectedIndex = Math.max(
    0,
    options.findIndex(
      (item) => item.value.toLowerCase() === value.toLowerCase()
    )
  );
  const selected = options[selectedIndex];

  // Close on outside click.
  useEffect(() => {
    if (!open) {
      return;
    }

    const onPointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) {
        setOpen(false);
      }
    };

    document.addEventListener("pointerdown", onPointerDown);

    return () =>
      document.removeEventListener("pointerdown", onPointerDown);
  }, [open]);

  const openList = () => {
    setActiveIndex(selectedIndex);
    setOpen(true);
  };

  const choose = (index: number) => {
    onChange(options[index].value);
    setOpen(false);
    buttonRef.current?.focus();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (!open) {
      if (["ArrowDown", "ArrowUp", "Enter", " "].includes(event.key)) {
        event.preventDefault();
        openList();
      }
      return;
    }

    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActiveIndex((index) => (index + 1) % options.length);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActiveIndex(
        (index) => (index - 1 + options.length) % options.length
      );
    } else if (event.key === "Home") {
      event.preventDefault();
      setActiveIndex(0);
    } else if (event.key === "End") {
      event.preventDefault();
      setActiveIndex(options.length - 1);
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      choose(activeIndex);
    } else if (event.key === "Escape" || event.key === "Tab") {
      setOpen(false);
    }
  };

  const listId = `${id}-list`;

  return (
    <div ref={rootRef} className="relative">
      <span id={`${id}-label`} className={labelClass}>
        <span className="inline-flex items-center gap-2">
          <span
            className="h-2 w-2 rounded-full"
            style={{ backgroundColor: color, boxShadow: `0 0 10px ${color}` }}
            aria-hidden="true"
          />
          {label}
        </span>
      </span>

      <button
        ref={buttonRef}
        type="button"
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={listId}
        aria-labelledby={`${id}-label ${id}-value`}
        aria-activedescendant={
          open ? `${id}-option-${activeIndex}` : undefined
        }
        onClick={() => (open ? setOpen(false) : openList())}
        onKeyDown={onKeyDown}
        className="group flex h-[60px] w-full items-center gap-3 rounded-2xl border bg-[#0B1220] px-3 text-left transition duration-200 hover:bg-[#0E1828] focus-visible:outline-none"
        style={{
          borderColor: open ? color : "#263449",
          boxShadow: open
            ? `0 0 0 4px ${color}22, 0 0 30px -10px ${color}`
            : undefined,
        }}
      >
        <Avatar option={selected?.option} label={selected?.label ?? "?"} color={color} />

        <span id={`${id}-value`} className="min-w-0 flex-1">
          <span className="block truncate text-[15px] font-semibold text-[#F8FAFC]">
            {selected?.label || "Choose a target"}
          </span>
          <span className="block truncate text-[11px] text-[#64748B]">
            {selected?.detail}
          </span>
        </span>

        <span
          className={`text-[#64748B] transition-transform duration-300 group-hover:text-[#94A3B8] ${
            open ? "rotate-180" : ""
          }`}
          aria-hidden="true"
        >
          ▾
        </span>
      </button>

      {open && (
        <ul
          id={listId}
          role="listbox"
          aria-labelledby={`${id}-label`}
          className={`${motion.popIn} absolute left-0 right-0 top-[calc(100%+8px)] z-40 max-h-80 overflow-auto rounded-2xl border border-[#334155] bg-[#0B1220]/98 p-1.5 shadow-[0_30px_60px_-20px_rgba(0,0,0,0.95)] backdrop-blur-xl`}
        >
          {options.map((item, index) => {
            const isSelected = index === selectedIndex;
            const isActive = index === activeIndex;
            const isOther =
              item.value.toLowerCase() === other.toLowerCase();

            return (
              <li
                key={item.value}
                id={`${id}-option-${index}`}
                role="option"
                aria-selected={isSelected}
                onPointerEnter={() => setActiveIndex(index)}
                onClick={() => choose(index)}
                className={`flex cursor-pointer items-center gap-3 rounded-xl px-2.5 py-2 transition-colors duration-150 ${
                  isActive ? "bg-[#162235]" : ""
                }`}
              >
                <Avatar option={item.option} label={item.label} color={color} small />

                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium text-[#F8FAFC]">
                    {item.label}
                  </span>
                  <span className="block text-[11px] text-[#64748B]">
                    {isOther ? "Selected as the other target" : item.detail}
                  </span>
                </span>

                {isSelected && (
                  <span className="text-sm" style={{ color }} aria-hidden="true">
                    ✓
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function Avatar({
  option,
  label,
  color,
  small = false,
}: {
  option?: TargetOption;
  label: string;
  color: string;
  small?: boolean;
}) {
  const size = small ? 32 : 40;

  return (
    <span
      className="relative shrink-0 overflow-hidden rounded-xl border bg-[#162235]"
      style={{
        width: size,
        height: size,
        borderColor: `${color}66`,
      }}
    >
      {option ? (
        <Image
          src={option.image}
          alt=""
          width={size}
          height={size}
          className="h-full w-full object-cover"
        />
      ) : (
        <span className="flex h-full w-full items-center justify-center text-xs font-semibold text-[#94A3B8]">
          {label.slice(0, 1).toUpperCase()}
        </span>
      )}
    </span>
  );
}
