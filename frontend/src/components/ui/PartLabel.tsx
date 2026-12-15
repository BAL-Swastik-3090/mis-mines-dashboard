"use client";

import { LABEL_CLASS, PART_CLASS } from "./tokens";

/**
 * Mono type for the two jobs mono does on these screens — and they are not the
 * same job, which is why one component takes a `kind` rather than two
 * components drifting apart.
 *
 * ── LABEL vs PART ───────────────────────────────────────────────────────────
 * A LABEL is scanned: "ROM DESPATCHED", "B/D HRS", a column head. Nobody reads
 * it twice. Wide letterspacing suits it — the word becomes a shape you
 * recognise at the position you expect it, and at 10.5px that spacing is what
 * keeps uppercase legible at all.
 *
 * A PART NUMBER is read, character by character, and often read ALOUD down a
 * phone: MAN-41, EX-204, mRL-240-A, L260423, WB-104482. Letterspacing that
 * helps a label actively hurts here — it breaks the string into pieces and the
 * eye loses its place in the middle of a code. So a part keeps near-normal
 * spacing and normal case, because `mRL-240-A` means something: the lowercase
 * m is the mine's own convention for a reduced level, and upper-casing it
 * turns a real identifier into a typo.
 *
 * That last point is the reason this component exists rather than a Tailwind
 * class pair. `uppercase` on a part number is a data error wearing a style,
 * and it had already happened twice in the prototypes before the rule was
 * written down.
 */
export default function PartLabel({
  kind = "label",
  className = "",
  title,
  children,
}: {
  /** "label" for anything scanned, "part" for an identifier that is read. */
  kind?: "label" | "part";
  className?: string;
  /** Hover text — worth setting on an abbreviated label. */
  title?: string;
  children: React.ReactNode;
}) {
  return (
    <span
      className={`${kind === "part" ? PART_CLASS : LABEL_CLASS} ${className}`}
      title={title}
    >
      {children}
    </span>
  );
}
