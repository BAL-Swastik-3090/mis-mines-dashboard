"use client";

import { CHAMFER_SM } from "./tokens";
import type { Signal } from "./tokens";

/**
 * The gold attention mark, in its two strengths.
 *
 * ── WHY THIS IS A COMPONENT AND NOT A COLOUR ────────────────────────────────
 * Gold is the only colour in this system that carries a meaning, and the
 * meaning is "a person needs to deal with this". Left as a Tailwind class it
 * would be used for a heading accent inside a week — that is what happened to
 * the accent blue on the existing screens, which now appears on borders,
 * hovers, active tabs and three different kinds of badge, and consequently
 * means nothing at all.
 *
 * Routing every use through one component does not make misuse impossible. It
 * makes it VISIBLE: a grep for SignalChip is the complete list of places the
 * dashboard claims something needs attention, and that list is short enough to
 * read and argue about.
 *
 * ── THE TWO STRENGTHS ARE A HONESTY DISTINCTION ─────────────────────────────
 * They are not "more urgent" and "less urgent".
 *
 *   full   we hold the event and the reason for it. Solid gold.
 *   edge   flagged only. Something is wrong; we do not have the detail.
 *
 * The Executive Summary has twenty-five open breakdowns and a reason for eight
 * of them. Showing all twenty-five the same way would claim seventeen
 * explanations the mine never gave us. The weaker mark is how the screen says
 * "I know, and I cannot tell you why" instead of inventing a plausible fault.
 */
export default function SignalChip({
  signal,
  className = "",
  children,
}: {
  signal: Signal;
  className?: string;
  children: React.ReactNode;
}) {
  // "none" still renders: a chip that vanishes would reflow the row every time
  // a figure crossed the threshold, and a row that jumps is a row nobody
  // trusts. It renders quiet instead.
  const skin =
    signal === "full"
      ? "bg-gold text-[#5c4606] border-gold-dark"
      : signal === "edge"
        ? "bg-bg-light text-txt-primary border-border shadow-[inset_0_2px_0_theme(colors.gold.DEFAULT)]"
        : "bg-bg-light text-txt-muted border-border";

  return (
    <span
      className={`inline-block border px-2 py-[3px] font-jetbrains text-[10px]
                  font-medium uppercase tracking-[.13em] ${skin} ${className}`}
      style={{ clipPath: CHAMFER_SM }}
    >
      {children}
    </span>
  );
}
