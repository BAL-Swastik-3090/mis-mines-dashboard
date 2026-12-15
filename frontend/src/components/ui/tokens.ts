/**
 * The design system's constants — the geometry, the type and the one rule
 * about colour that the whole language rests on.
 *
 * ── WHY A FILE AND NOT A STYLESHEET ──────────────────────────────────────────
 * The chamfer is a twenty-point `clip-path` polygon. Written into a component
 * it is unreadable; written into globals.css it joins the eighteen `.lt-*`
 * rules nobody can safely delete because nobody can tell what still uses them.
 * Here it is one named export, imported by the components that need it and by
 * nothing else — so a grep for CHAMFER returns the complete list of things
 * that would change shape if it changed.
 *
 * ── THE COLOURS ARE NOT REPEATED HERE ────────────────────────────────────────
 * The palette already exists, in `tailwind.config.ts`, and has for a year.
 * Copying the hexes into a second file is how two sources of truth start. The
 * components below use the Tailwind names — `bg-navy`, `text-gold-dark`,
 * `border-border` — and this file only records what the names MEAN in this
 * language, which the config cannot say.
 */

/* ── THE CHAMFER ─────────────────────────────────────────────────────────────
 *
 * Two steps cut out of each corner, 14px then 7px. Not a rounded corner and
 * not a single diagonal: the double step is what makes a frame read as a
 * machined plate rather than a card, and it is the one shape that appears on
 * every surface in the system without exception.
 *
 * It cuts the corner off the ELEMENT, which means it also cuts off any border
 * the element has — a `border: 1px` under a clip-path survives along the
 * straight edges and vanishes at every step. That is why `Plate` is built the
 * way it is: see the note there. */
export const CHAMFER =
  "polygon(0 14px,7px 14px,7px 7px,14px 7px,14px 0," +
  "calc(100% - 14px) 0,calc(100% - 14px) 7px,calc(100% - 7px) 7px," +
  "calc(100% - 7px) 14px,100% 14px," +
  "100% calc(100% - 14px),calc(100% - 7px) calc(100% - 14px)," +
  "calc(100% - 7px) calc(100% - 7px),calc(100% - 14px) calc(100% - 7px)," +
  "calc(100% - 14px) 100%," +
  "14px 100%,14px calc(100% - 7px),7px calc(100% - 7px)," +
  "7px calc(100% - 14px),0 calc(100% - 14px))";

/** The same cut at half scale, for anything under about 120px across — a unit
 *  tile, a chip. At full scale the steps eat a small object's corners. */
export const CHAMFER_SM =
  "polygon(0 8px,4px 8px,4px 4px,8px 4px,8px 0," +
  "calc(100% - 8px) 0,calc(100% - 8px) 4px,calc(100% - 4px) 4px," +
  "calc(100% - 4px) 8px,100% 8px," +
  "100% calc(100% - 8px),calc(100% - 4px) calc(100% - 8px)," +
  "calc(100% - 4px) calc(100% - 4px),calc(100% - 8px) calc(100% - 4px)," +
  "calc(100% - 8px) 100%," +
  "8px 100%,8px calc(100% - 4px),4px calc(100% - 4px)," +
  "4px calc(100% - 8px),0 calc(100% - 8px))";

/** Everything that moves uses this curve. A fast start and a long settle reads
 *  as mechanical rather than bouncy, which is the point. */
export const EASE = "cubic-bezier(.2,.7,.3,1)";

/* ── TYPE ────────────────────────────────────────────────────────────────────
 *
 * Three roles, and a component should never set a font directly — it picks one
 * of these. Archivo carries a width axis, and the design uses it narrowed: 76
 * for headings, 72 for figures. That compression is most of why the screens
 * read as a spec sheet, and it is not something a weight can substitute for.
 *
 * Narrowing is applied through `fontVariationSettings` rather than a Tailwind
 * class because there is no utility for a variable-font axis. */
export const HEADING_STYLE = { fontVariationSettings: "'wdth' 76" } as const;
export const FIGURE_STYLE = { fontVariationSettings: "'wdth' 72" } as const;

/** Uppercase mono, widely letterspaced — every label, column head and caption
 *  in the system. */
export const LABEL_CLASS =
  "font-jetbrains text-[10.5px] font-medium tracking-[.17em] uppercase text-txt-muted";

/** Mono at reading size, not letterspaced — asset codes, part numbers,
 *  document numbers. These are READ, not scanned, so they keep normal spacing. */
export const PART_CLASS =
  "font-jetbrains text-[11px] tracking-[.07em] text-txt-muted";

/** Condensed, heavy, tight — section headings. */
export const HEADING_CLASS =
  "font-archivo font-extrabold uppercase tracking-[-.012em] leading-[.88]";

/** Condensed, bold, tabular — any figure a person compares against another
 *  figure. Tabular numerals are not optional: a column of tonnages whose
 *  digits do not line up cannot be scanned down. */
export const FIGURE_CLASS =
  "font-archivo font-bold tabular-nums tracking-[-.02em] leading-[.84]";

/* ── THE SIGNAL RULE ─────────────────────────────────────────────────────────
 *
 * Gold means "this needs you". It means nothing else, anywhere, ever — not a
 * heading accent, not a hover, not a decorative rule under a title. The moment
 * it appears for ornament, a flagged figure stops standing out, and the colour
 * has cost the system the only job it was kept for.
 *
 * It also has two strengths, and the difference is not cosmetic. The fleet
 * rack taught this: twenty-five of seventy-six tiles filled gold turned the
 * signal into wallpaper and the eye stopped finding anything. So:
 *
 *   FULL    we hold the event AND its reason. Solid fill. Rare by design.
 *   EDGE    flagged only — something is wrong, the detail is not in hand.
 *
 * A screen that would show more than roughly a fifth of its objects at FULL is
 * telling you the threshold is wrong, not that the screen needs more gold. */
export type Signal = "none" | "edge" | "full";
