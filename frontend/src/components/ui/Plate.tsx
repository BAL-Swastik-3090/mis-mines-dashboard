"use client";

import { CHAMFER, CHAMFER_SM } from "./tokens";

/**
 * The frame every surface in this design sits in — a chamfered plate with a
 * 1px machined edge that follows the cut.
 *
 * ── WHY IT IS TWO ELEMENTS AND NOT ONE WITH A BORDER ─────────────────────────
 * A `clip-path` cuts the corner off the element, and it cuts off the element's
 * border with it. Give a single div `border: 1px solid` plus the chamfer and
 * the line survives along the four straight runs and disappears at all eight
 * steps — the plate ends up looking chipped rather than machined, and it is
 * the kind of fault that reads as sloppy without anyone being able to say why.
 *
 * So the edge is not a border. The OUTER element is filled with the edge
 * colour and padded by exactly 1px; the INNER element is filled with the
 * surface colour and clipped to the same shape. What shows through that 1px
 * gap is a line that follows every step of the chamfer, because it is not a
 * line at all — it is the outer plate showing past the inner one.
 *
 * This is also why `tone` changes two fills rather than one, and why a caller
 * cannot usefully put a border on the child.
 *
 * ── THE TONES ───────────────────────────────────────────────────────────────
 *   light   the default. Pale ground, grey edge. Most of the page.
 *   dark    navy ground, steel edge — the detail panels and the footer. Dark
 *           is for a panel that answers a question you asked, never for a
 *           whole screen: the Executive Summary is exported by walking the
 *           live DOM into an email, and a dark page emails as a black page.
 *   lit     pale ground, GOLD edge. This is the signal colour, so it carries
 *           the meaning in `tokens.ts` — it says a person needs to deal with
 *           what is inside. It is not a way to emphasise a nice number.
 */
export default function Plate({
  tone = "light",
  small,
  className = "",
  innerClassName = "",
  as: Tag = "div",
  children,
}: {
  tone?: "light" | "dark" | "lit";
  /** Half-scale chamfer, for anything under about 120px across. */
  small?: boolean;
  /** Classes for the outer plate — layout, width, grid placement. */
  className?: string;
  /** Classes for the inner surface — padding, inner layout. */
  innerClassName?: string;
  /** `section`, `article`, `li` where the document structure calls for it. */
  as?: "div" | "section" | "article" | "li" | "aside";
  children: React.ReactNode;
}) {
  const cut = small ? CHAMFER_SM : CHAMFER;

  // The edge colour and the surface colour, in that order. They move together:
  // a navy surface under a grey edge has no contrast at the 1px that matters.
  const edge =
    tone === "dark" ? "bg-steel" : tone === "lit" ? "bg-gold" : "bg-border";
  const face = tone === "dark" ? "bg-navy" : "bg-bg-light";

  return (
    <Tag className={`${edge} p-px ${className}`} style={{ clipPath: cut }}>
      <div
        className={`${face} block h-full ${innerClassName}`}
        style={{ clipPath: cut }}
      >
        {children}
      </div>
    </Tag>
  );
}
