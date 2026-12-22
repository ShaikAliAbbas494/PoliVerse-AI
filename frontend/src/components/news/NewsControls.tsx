import { TARGET_OPTIONS } from "../../lib/targets";

/* =============================================================
   NEWS CONTROLS — target selector + Fetch news
   -------------------------------------------------------------
   A native radio group (keyboard and screen-reader friendly)
   over the five canonical targets, plus one action button.
============================================================= */

export default function NewsControls({
  target,
  onTargetChange,
  onFetch,
  busy,
}: {
  target: string;
  onTargetChange: (target: string) => void;
  onFetch: () => void;
  busy: boolean;
}) {
  return (
    <form
      className="flex flex-col gap-4 rounded-[22px] border border-[#263449] bg-[#111B2B]/90 p-5 sm:p-6 lg:flex-row lg:items-end lg:justify-between"
      onSubmit={(event) => {
        event.preventDefault();
        if (!busy) {
          onFetch();
        }
      }}
    >
      <fieldset className="min-w-0">
        <legend className="text-[10px] font-semibold uppercase tracking-[0.22em] text-[#64748B]">
          Leader or party
        </legend>
        <div className="mt-3 flex flex-wrap gap-2">
          {TARGET_OPTIONS.map((option) => {
            const selected = option.name === target;
            return (
              <label
                key={option.name}
                className={`cursor-pointer rounded-full border px-4 py-2 text-[13px] font-medium transition focus-within:ring-2 focus-within:ring-emerald-400/60 ${
                  selected
                    ? "border-emerald-400/40 bg-[#10B981]/15 text-[#34D399]"
                    : "border-[#263449] bg-[#0B1220]/70 text-[#CBD5E1] hover:border-[#334155] hover:text-white"
                }`}
              >
                <input
                  type="radio"
                  name="news-target"
                  value={option.name}
                  checked={selected}
                  onChange={() => onTargetChange(option.name)}
                  className="sr-only"
                />
                {option.name}
                <span className="ml-1.5 text-[10px] uppercase tracking-[0.14em] text-[#64748B]">{option.kind}</span>
              </label>
            );
          })}
        </div>
      </fieldset>

      <button
        type="submit"
        disabled={busy}
        aria-busy={busy}
        className="inline-flex shrink-0 items-center justify-center gap-2 rounded-full bg-[#10B981] px-6 py-3 text-sm font-semibold text-[#04120C] shadow-[0_0_28px_-8px_rgba(16,185,129,0.8)] transition hover:bg-[#34D399] active:scale-[0.98] disabled:cursor-wait disabled:opacity-60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300/70 focus-visible:ring-offset-2 focus-visible:ring-offset-[#111B2B]"
      >
        {busy ? "Fetching…" : "Fetch news"}
      </button>
    </form>
  );
}
