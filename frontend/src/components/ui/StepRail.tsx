"use client";

import { CHAMFER } from "./tokens";

export type Step = { id: string; no: string; label: string };

/**
 * The numbered rail that picks which stage of something you are looking at —
 * a chain term, a shift, a stage of the balance.
 *
 * ── IT IS CLICKED, NOT SCROLLED ─────────────────────────────────────────────
 * The reference design drives this with a 500vh sticky stage: you scroll, and
 * the scroll position chooses which piece is on screen. It is a genuinely good
 * effect on a page somebody is browsing.
 *
 * It is wrong here, and the reason is worth keeping written down. A shift
 * in-charge opening this at 06:40 wants one tonnage. Making them scroll five
 * screen-heights to reach it — and scroll back to check it against the one
 * above — turns a two-second read into a navigation problem. Worse, a scroll
 * stage cannot be exported: the DOM-walking export captures whichever stage
 * happened to be on screen, so the emailed copy loses the other four.
 *
 * So the effect is kept and the mechanism is replaced. Clicking a step is
 * instant, every step is reachable from every other, and the export can be
 * made to walk them.
 *
 * ── IT SCROLLS SIDEWAYS BEFORE IT WRAPS ─────────────────────────────────────
 * At phone width five steps will not fit, and wrapping them onto two lines
 * breaks the thing a rail is for — a single run you read left to right. So it
 * scrolls horizontally inside its own box, which is the one case where
 * sideways scrolling is right. The chamfer is dropped at that width because a
 * clip-path and an overflow scroller fight: the clip cuts the scrolled
 * content, not the frame.
 */
export default function StepRail({
  steps,
  active,
  onPick,
  className = "",
}: {
  steps: Step[];
  /** The `id` of the step currently shown. */
  active: string;
  onPick: (id: string) => void;
  className?: string;
}) {
  return (
    <div
      className={`flex border border-border bg-bg-light
                  max-sm:overflow-x-auto max-sm:[scrollbar-width:none] ${className}`}
      // Only clipped where it is not a scroller — see the note above.
      style={{ clipPath: CHAMFER }}
      role="tablist"
    >
      {steps.map((s) => {
        const on = s.id === active;
        return (
          <button
            key={s.id}
            type="button"
            role="tab"
            aria-selected={on}
            onClick={() => onPick(s.id)}
            className={`min-w-0 flex-1 border-r border-border px-2 pb-2.5 pt-2.5
                        text-left font-jetbrains text-[10px] uppercase
                        tracking-[.13em] transition-colors duration-200
                        last:border-r-0 max-sm:min-w-[112px] max-sm:flex-none
                        ${on
                          ? "bg-navy-2 text-txt-light"
                          : "text-txt-muted hover:bg-bg-section"}`}
          >
            <b
              className={`mb-[3px] block text-[11px] font-bold
                          ${on ? "text-gold" : "text-txt-primary"}`}
            >
              {s.no}
            </b>
            {s.label}
          </button>
        );
      })}
    </div>
  );
}
