"use client";

import { CHAMFER_SM } from "./tokens";
import type { Signal } from "./tokens";

/**
 * One machine in a rack of them — the fleet grid, and anything else that shows
 * a hundred small identical things of which a few need attention.
 *
 * ── THE RACK IS THE REASON THE SIGNAL HAS TWO STRENGTHS ─────────────────────
 * Seventy-six tiles. Twenty-five of them had something wrong. Filling all
 * twenty-five with gold turned the signal colour into the background of the
 * component and the eye stopped finding anything — which is the exact failure
 * the colour was reserved to prevent.
 *
 * Splitting them fixed it, and the split is honest rather than arbitrary:
 * eight machines whose breakdown AND reason the mine had given us are filled
 * solid; the other seventeen carry a gold top edge only, because we know they
 * are down and we do not know why. The legend says so in those words. No
 * plausible-sounding fault was invented to fill the gap.
 *
 * ── SELECTION IS A THIRD THING, NOT A FOURTH SIGNAL ─────────────────────────
 * `selected` is navy and overrides the surface, because "I am looking at this
 * one" is not a property of the machine. A selected tile that is also down
 * keeps its gold on the code line, so the state is not lost by clicking it.
 */
export default function UnitTile({
  code,
  sub,
  signal = "none",
  selected,
  onPick,
  className = "",
}: {
  /** The machine's identifier — MAN-41, EX-204. Shown as typed. */
  code: string;
  /** The line under it: hours, a status word, a shift. */
  sub?: string;
  signal?: Signal;
  selected?: boolean;
  onPick?: () => void;
  className?: string;
}) {
  const skin = selected
    ? "bg-navy-2 border-navy-2 text-bg-light"
    : signal === "full"
      ? "bg-gold border-gold-dark text-[#5c4606]"
      : signal === "edge"
        ? "bg-bg-light border-border text-txt-primary shadow-[inset_0_3px_0_theme(colors.gold.DEFAULT)]"
        : "bg-bg-light border-border text-txt-primary";

  const subTone = selected
    ? "text-gold"
    : signal === "full"
      ? "text-[#5c4606]"
      : "text-txt-light";

  return (
    <button
      type="button"
      onClick={onPick}
      aria-pressed={selected}
      className={`block w-full border px-[7px] pb-2 pt-[9px] text-left
                  font-jetbrains text-[10.5px] transition-transform
                  duration-150 hover:-translate-y-0.5 hover:border-navy-2
                  ${skin} ${className}`}
      style={{ clipPath: CHAMFER_SM }}
    >
      {code}
      {sub && (
        <i className={`mt-1 block text-[8.5px] uppercase not-italic
                       tracking-[.1em] ${subTone}`}>
          {sub}
        </i>
      )}
    </button>
  );
}
