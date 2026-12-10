"use client";

import { useState, type FormEvent } from "react";

import { INTERVALS } from "../../../api/compare";
import {
  TARGET_OPTIONS,
  SIDE_COLORS,
  findTarget,
} from "../../../lib/targets";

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

const fieldClass =
  "h-11 w-full rounded-xl border border-black/10 bg-[#faf9f4] px-3 text-sm font-semibold text-[#17211b] outline-none transition focus:border-[#138a55] focus:ring-2 focus:ring-[#138a55]/15";

const labelClass =
  "mb-1.5 block text-[9px] font-black uppercase tracking-[0.18em] text-[#7a847d]";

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

  const swap = () =>
    update({ targetA: draft.targetB, targetB: draft.targetA });

  const clearDates = () => update({ startDate: "", endDate: "" });

  return (
    <form
      onSubmit={handleSubmit}
      className="rounded-[20px] border border-black/[0.07] bg-white/95 p-5 shadow-[0_10px_30px_rgba(40,55,45,0.055)]"
    >
      <div className="grid gap-4 lg:grid-cols-[1fr_auto_1fr]">
        <TargetSelect
          id="target-a"
          label="Target A"
          color={SIDE_COLORS.target_a}
          value={draft.targetA}
          onChange={(value) => update({ targetA: value })}
        />

        <div className="flex items-end justify-center">
          <button
            type="button"
            onClick={swap}
            className="h-11 rounded-full border border-black/10 bg-white px-4 text-[11px] font-black text-[#536058] transition hover:bg-[#edf7f0] hover:text-[#138a55]"
            aria-label="Swap target A and target B"
          >
            ⇄ Swap
          </button>
        </div>

        <TargetSelect
          id="target-b"
          label="Target B"
          color={SIDE_COLORS.target_b}
          value={draft.targetB}
          onChange={(value) => update({ targetB: value })}
        />
      </div>

      <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-[1fr_1fr_1fr_auto]">
        <div>
          <label htmlFor="start-date" className={labelClass}>
            From (UTC, optional)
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
            To (UTC, inclusive, optional)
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

        <div>
          <label htmlFor="interval" className={labelClass}>
            Timeline interval
          </label>

          <select
            id="interval"
            value={draft.interval}
            onChange={(event) =>
              update({ interval: event.target.value })
            }
            className={fieldClass}
          >
            {INTERVALS.map((interval) => (
              <option key={interval} value={interval}>
                {INTERVAL_LABELS[interval]}
              </option>
            ))}

            {!(INTERVALS as readonly string[]).includes(
              draft.interval
            ) && (
              <option value={draft.interval}>
                {draft.interval || "(none)"} — not supported
              </option>
            )}
          </select>
        </div>

        <div className="flex items-end gap-2 sm:col-span-2 lg:col-span-1">
          {(draft.startDate || draft.endDate) && (
            <button
              type="button"
              onClick={clearDates}
              className="h-11 rounded-full px-4 text-[11px] font-black text-[#536058] transition hover:bg-[#f5f1e8]"
            >
              All dates
            </button>
          )}

          <button
            type="submit"
            disabled={loading}
            className="h-11 flex-1 rounded-full bg-[#138a55] px-6 text-[11px] font-black uppercase tracking-[0.14em] text-white shadow-[0_5px_15px_rgba(19,138,85,0.18)] transition hover:bg-[#0f7748] disabled:cursor-wait disabled:opacity-60 lg:flex-none"
          >
            {loading ? "Comparing…" : "Compare"}
          </button>
        </div>
      </div>

      {error && (
        <p
          role="alert"
          className="mt-3 text-xs font-bold text-[#b3362b]"
        >
          {error}
        </p>
      )}
    </form>
  );
}

/* =============================================================
   TARGET SELECT
   -------------------------------------------------------------
   Offers the five canonical targets. A value that arrived via
   the URL as an alias (e.g. "Revanth" or "TRS") is kept as an
   extra option; the backend resolves or rejects it.
============================================================= */

function TargetSelect({
  id,
  label,
  color,
  value,
  onChange,
}: {
  id: string;
  label: string;
  color: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const known = findTarget(value);

  return (
    <div>
      <label htmlFor={id} className={labelClass}>
        <span className="inline-flex items-center gap-2">
          <span
            className="h-2.5 w-2.5 rounded-full"
            style={{ backgroundColor: color }}
            aria-hidden="true"
          />
          {label}
        </span>
      </label>

      <select
        id={id}
        value={known ? known.name : value}
        onChange={(event) => onChange(event.target.value)}
        className={fieldClass}
      >
        {!known && (
          <option value={value}>
            {value ? `${value} (alias)` : "Choose a target"}
          </option>
        )}

        <optgroup label="Leaders">
          {TARGET_OPTIONS.filter(
            (option) => option.kind === "Leader"
          ).map((option) => (
            <option key={option.name} value={option.name}>
              {option.name}
            </option>
          ))}
        </optgroup>

        <optgroup label="Parties">
          {TARGET_OPTIONS.filter(
            (option) => option.kind === "Party"
          ).map((option) => (
            <option key={option.name} value={option.name}>
              {option.name}
            </option>
          ))}
        </optgroup>
      </select>
    </div>
  );
}
