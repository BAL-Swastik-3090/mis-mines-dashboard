"use client";

import Plate from "./Plate";
import PartLabel from "./PartLabel";
import { HEADING_CLASS, HEADING_STYLE } from "./tokens";

export type HudRow = { term: string; value: React.ReactNode };

/**
 * The dark panel that answers whatever the person just clicked — a unit, a
 * stage of the chain, a row of the ledger.
 *
 * ── WHY IT IS DARK WHEN THE PAGE IS LIGHT ───────────────────────────────────
 * It is the only dark object on the screen, and that is the whole mechanism.
 * The page is a light studio ground; the panel that responds to a selection is
 * navy. The eye goes to it without being told to, and nothing else has to
 * glow, pulse or slide to attract attention — the earlier prototype tried a
 * glow and it read as a muddy stain on white.
 *
 * It follows that a screen may have ONE of these. Two dark panels and neither
 * is the answer to anything.
 *
 * ── IT ALWAYS SAYS WHERE THE FIGURES CAME FROM ──────────────────────────────
 * `source` is required, and it is required because this dashboard reads from
 * six places that disagree in known ways — minehub, SAP, IMOS, Technoton,
 * the weighbridge and the mine's own book. "474 of 528" is a different claim
 * depending on which of them said so, and the person reading it at 07:00 has
 * no other way to tell.
 *
 * Where a figure is representative rather than sourced, say so IN the source
 * string. A panel that cannot name its origin is a panel that should not be
 * showing a number.
 */
export default function HudCard({
  partNo,
  title,
  source,
  rows,
  note,
  className = "",
}: {
  /** The identifier this panel is about: MAN-41, mRL-240-A, WB-104482. */
  partNo?: string;
  title: string;
  /** Where the figures come from. Required — see the note above. */
  source: string;
  rows?: HudRow[];
  /** Prose under the rows, for the thing a definition list cannot say. */
  note?: React.ReactNode;
  className?: string;
}) {
  return (
    <Plate tone="dark" className={className} innerClassName="p-5">
      <div className="flex items-baseline justify-between gap-3">
        <PartLabel kind="part" className="!text-txt-light">
          {partNo ?? "—"}
        </PartLabel>
        <PartLabel className="!text-gold-light">{source}</PartLabel>
      </div>

      <h3
        className={`${HEADING_CLASS} mt-3 text-[21px] text-white`}
        style={HEADING_STYLE}
      >
        {title}
      </h3>

      {rows && rows.length > 0 && (
        <dl className="mt-4 grid grid-cols-[auto_1fr] gap-x-3.5 gap-y-2
                       border-t border-steel/50 pt-3.5">
          {rows.map((r) => (
            <div key={r.term} className="contents">
              <dt className="font-jetbrains text-[10.5px] uppercase
                             tracking-[.14em] text-txt-light">
                {r.term}
              </dt>
              {/* Tabular numerals and right alignment: these rows are read as
                  a column of figures even though they are a definition list. */}
              <dd className="text-right font-jetbrains text-[13px]
                             tabular-nums text-white">
                {r.value}
              </dd>
            </div>
          ))}
        </dl>
      )}

      {note && (
        <p className="mt-3.5 text-[12.5px] leading-[1.55] text-txt-light">
          {note}
        </p>
      )}
    </Plate>
  );
}
