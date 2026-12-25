"use client";
/**
 * AMIRA Stage Breakup — the same chain as a card per stage, with the loss in
 * the gap between cards.
 *
 * WHY THIS EXISTS BESIDE THE TABLE. The table is the mine's own sheet and is
 * read ACROSS: follow the Cr2O3 row left to right and watch the grade move.
 * What it cannot show is the three inputs standing together behind one
 * column — quantity, assay and moisture are three rows apart, so the fact
 * that Cr2O3 climbs while moisture climbs with it, and that those two forces
 * between them make the loss, has to be assembled in the reader's head.
 * Here each stage is one card and those three sit on top of each other.
 *
 * IT IS A SECOND VIEW, NOT A SECOND SOURCE. Every figure on this screen is a
 * field of AmiraStage exactly as the endpoint returned it. Nothing is
 * recomputed here — in particular the money, which is deliberate:
 *
 *   The prototype this came from priced a chromium loss as ferro-chrome,
 *   (Cr loss / 0.6) x Rs 30,000/MT FeCr. That method was replaced on
 *   14 December 2026 by migration 186: chromium is sold and assayed as the
 *   oxide, so the loss is converted back by Cr2O3 = Cr x 152/104 and priced
 *   per tonne of oxide. A view that did its own arithmetic would have gone on
 *   printing the old answer next to a table printing the new one, with
 *   nothing on either saying which was which.
 *
 * THE GAP BELONGS TO THE CARD ON ITS RIGHT. chromium_loss is carried ON the
 * stage it was measured at, against the last stage before it that had a
 * figure — which, while the chain is part-sourced, is not always the card
 * immediately to the left. That is what loss_against says, and it is printed
 * whenever it is not the neighbour, because a loss spanning skipped stages
 * contains whatever happened inside them.
 *
 * A SPLIT IS NOT A LOSS. The COB chain's Block Model and ROM are flagged
 * `context`: they are the ore chain's own figures, repeated because the two
 * products do not exist separately until after ROM. No loss gap is drawn
 * across that boundary. Differencing there is precisely the bug that put
 * 4,995.68 Mt and Rs 24.98 crore into one cell in November 2026 — ore that
 * went to the Ore chain and was SOLD, booked as metal the COB plant had lost.
 */
import type { AmiraChain, AmiraStage } from "@/types";
import { formatIndian } from "@/lib/utils";

/* FULL SCALE FOR THE TWO BARS, fixed rather than scaled to the data.
 *
 * A bar that re-scales to whatever is on screen makes a 45% Cr2O3 look
 * identical in April and November and hides the only thing the bar is for —
 * that the grade moved. These two maxima are chosen above anything the mine
 * has ever recorded, so the bar means the same length every month. */
const CR2O3_FULL_SCALE = 50;
const MOISTURE_FULL_SCALE = 35;

/** A loss is a negative-is-good quantity, so the colours run the opposite way
 *  from the rest of the dashboard — exactly as in the table beside it, which
 *  also prints a gain in brackets because accountants read (55.07) faster
 *  than -55.07. */
function lossTone(v: number) {
  return v < 0 ? "text-success" : "text-[#c62828]";
}
function lossText(v: number, dp = 2) {
  return v < 0 ? `(${formatIndian(Math.abs(v), dp)})` : formatIndian(v, dp);
}

function MiniBar({
  label, value, max, fill, muted,
}: {
  label: string;
  value: number | null;
  max: number;
  fill: string;
  /** A figure that was borrowed rather than measured. Drawn faded and in
   *  italic so it cannot be read as a reading. */
  muted?: boolean;
}) {
  const has = value !== null && value !== undefined;
  /* A floor of 2% so a real but tiny figure still draws something. A bar of
     zero width and an absent bar look the same, and they are not. */
  const pct = has ? Math.max(2, Math.min(100, (value / max) * 100)) : 0;
  return (
    <div className="grid grid-cols-[34px_1fr_46px] items-center gap-x-[7px] text-[10.5px]">
      <span className="font-condensed font-semibold uppercase tracking-wide text-txt-light">
        {label}
      </span>
      <span className="h-[5px] rounded-full bg-border-light overflow-hidden">
        {has && (
          <span
            className="block h-full rounded-full"
            style={{ width: `${pct}%`, background: fill, opacity: muted ? 0.55 : 1 }}
          />
        )}
      </span>
      <span
        className={`font-mono text-right tabular-nums ${
          muted ? "italic text-txt-light" : "text-txt-secondary"
        }`}
      >
        {has ? formatIndian(value, 2) : "—"}
      </span>
    </div>
  );
}

/** The space between two cards, carrying the loss charged across it. */
function LossGap({
  stage, previousLabel, rateAvailable,
}: {
  stage: AmiraStage;
  previousLabel: string;
  /** Whether a Cr2O3 value is on file for the period AT ALL. It is the only
   *  way to tell the two blank-money cases apart, and they say opposite
   *  things: no rate filed means nobody can price any loss this month, while
   *  a withheld figure means this particular one is not charged at the
   *  mine's own instruction (COB_CONTRIBUTION_WITHHELD — Production and COB
   *  Stack). Printing "no rate filed" on a withheld cell, with priced cells
   *  either side of it, sends the reader to the rate screen to fix
   *  something that is not broken. */
  rateAvailable: boolean;
}) {
  const loss = stage.chromium_loss;
  const money = stage.contribution_loss;

  /* NO FIGURE, NO CLAIM. An empty gap is drawn as a plain arrow rather than a
     zero: "0.00 lost" and "we cannot say" are different statements, and only
     one of them is true here. */
  if (loss === null || loss === undefined) {
    return (
      <div className="flex-[0_0_104px] flex flex-col items-center justify-center gap-1 px-1">
        <span className="w-full h-px bg-border-light relative">
          <span
            className="absolute right-0 -top-[3px] border-[3.5px] border-transparent"
            style={{ borderLeftColor: "#e2e8f0" }}
          />
        </span>
        <span className="font-condensed text-[9px] uppercase tracking-wider text-txt-light/70">
          not measured
        </span>
      </div>
    );
  }

  /* loss_against names the stage the figure was measured against. It is only
     worth printing when that is NOT the card to the left — otherwise it says
     what the reader can already see. */
  const spans =
    stage.loss_against && stage.loss_against !== previousLabel ? stage.loss_against : null;

  return (
    <div className="flex-[0_0_104px] flex flex-col items-center justify-center gap-[3px] px-1 text-center">
      <span className="font-condensed text-[9.5px] font-semibold uppercase tracking-wider text-txt-light leading-tight">
        Chromium loss
      </span>
      <span className={`font-mono text-[13px] font-semibold tabular-nums ${lossTone(loss)}`}>
        {lossText(loss)}
      </span>
      <span className="w-full h-px bg-border-light relative">
        <span
          className="absolute right-0 -top-[3px] border-[3.5px] border-transparent"
          style={{ borderLeftColor: "#e2e8f0" }}
        />
      </span>
      {money !== null && money !== undefined ? (
        <span className={`font-mono text-[10px] tabular-nums ${lossTone(money)}`}>
          ₹{lossText(money)} L
        </span>
      ) : (
        <span className="font-condensed text-[9px] uppercase tracking-wider text-txt-light/70">
          {rateAvailable ? "not charged" : "no rate filed"}
        </span>
      )}
      {spans && (
        <span className="font-condensed text-[9px] uppercase tracking-wide text-warning leading-tight">
          vs {spans}
        </span>
      )}
    </div>
  );
}

/** Drawn before a column whose loss is its OWN contained chromium — the
 *  residue, where the whole column is the loss. Putting that figure in a gap
 *  would say metal fell out between two stages; it did not. Tailings leaves
 *  the plant beside the concentrate, so it is a branch off the feed, not the
 *  next step along the chain. */
function BranchMark() {
  return (
    <div className="flex-[0_0_104px] flex flex-col items-center justify-center gap-[3px] px-1 text-center">
      <span className="font-condensed text-[9.5px] font-semibold uppercase tracking-wider text-gold leading-tight">
        Branch
      </span>
      <span className="w-full h-px bg-gold/40 relative">
        <span
          className="absolute right-0 -top-[3px] border-[3.5px] border-transparent"
          style={{ borderLeftColor: "rgba(200,150,12,.4)" }}
        />
      </span>
      <span className="font-condensed text-[9px] uppercase tracking-wide text-txt-light leading-tight">
        own metal
      </span>
    </div>
  );
}

/** Drawn where a chain hands over to a different product rather than losing
 *  metal — between the shared columns and the first the chain owns. */
function SplitMark() {
  return (
    <div className="flex-[0_0_104px] flex flex-col items-center justify-center gap-[3px] px-1 text-center">
      <span className="font-condensed text-[9.5px] font-semibold uppercase tracking-wider text-accent leading-tight">
        Split
      </span>
      <span className="w-full h-px bg-accent/30 relative">
        <span
          className="absolute right-0 -top-[3px] border-[3.5px] border-transparent"
          style={{ borderLeftColor: "rgba(21,101,192,.3)" }}
        />
      </span>
      <span className="font-condensed text-[9px] uppercase tracking-wide text-txt-light leading-tight">
        not a loss
      </span>
    </div>
  );
}

function StageCard({ stage }: { stage: AmiraStage }) {
  /* A stage with no source yet still gets a card. The chain running from the
     block model to the furnace IS what this screen is about, and dropping the
     columns that have no data would quietly change the subject — and on the
     day they arrive nobody would recognise it as the same screen. */
  if (!stage.available) {
    return (
      <div className="flex-1 min-w-0 rounded border border-dashed border-border-light bg-transparent px-3 py-3 flex flex-col gap-2">
        <h5 className="font-condensed text-[12px] font-bold uppercase tracking-wide text-txt-light m-0">
          {stage.label}
        </h5>
        <p className="text-[10px] text-txt-light leading-snug m-0">not yet sourced</p>
        {stage.pending_reason && (
          <p className="text-[9.5px] text-warning leading-snug m-0">{stage.pending_reason}</p>
        )}
      </div>
    );
  }

  /* TWO DIFFERENT REASONS A MOISTURE IS NOT A READING, and the card says
     which. `moisture_imputed` counts stacks that inherited the figure from
     the ROM parcel behind them; `moisture_stated` means the column has no
     measurement anywhere and carries the mine's stated figure instead. Both
     are drawn faded and italic; only the wording differs. */
  const borrowed = (stage.moisture_imputed ?? 0) > 0;
  const stated = stage.moisture_stated === true;

  return (
    <div
      className={`flex-1 min-w-0 rounded border px-3 py-3 flex flex-col gap-[9px] ${
        stage.context
          ? "border-dashed border-accent/40 bg-accent/[0.03]"
          : "border-border-light bg-bg-section/50"
      }`}
    >
      <h5 className="font-condensed text-[12px] font-bold uppercase tracking-wide text-navy m-0">
        {stage.label}
      </h5>

      <div className="font-mono text-[19px] font-semibold leading-none tabular-nums text-navy">
        {stage.ore_qty !== null && stage.ore_qty !== undefined
          ? formatIndian(stage.ore_qty, 2)
          : "—"}
        <small className="text-[10px] font-normal text-txt-light ml-1">MT</small>
      </div>

      <div className="flex flex-col gap-[5px]">
        <MiniBar label="Cr2O3" value={stage.cr2o3} max={CR2O3_FULL_SCALE} fill="#1565c0" />
        <MiniBar
          label="Moist"
          value={stage.moisture}
          max={MOISTURE_FULL_SCALE}
          fill="#c8960c"
          muted={borrowed || stated}
        />
      </div>

      <div className="border-t border-dashed border-border-light pt-2 mt-auto">
        <div className="font-condensed text-[10px] font-semibold uppercase tracking-wider text-txt-light">
          Net chromium
        </div>
        <div className="font-mono text-[16px] font-semibold tabular-nums text-accent">
          {stage.net_chromium !== null && stage.net_chromium !== undefined
            ? `${formatIndian(stage.net_chromium, 2)} MT`
            : "—"}
        </div>

        {/* THE BORROWED FIGURES, NAMED. An ore stack inherits its moisture
            from the ROM parcel behind it; a COB stack has no parcel, so the
            moisture is the day's ROM reading standing in. A reader must not
            take either for a measurement of that stack. */}
        {borrowed && (
          <div className="font-condensed text-[9.5px] uppercase tracking-wide text-gold mt-1 leading-tight">
            moisture borrowed on {stage.moisture_imputed} of {stage.stacks ?? "?"} stacks
          </div>
        )}
        {stated && (
          <div className="font-condensed text-[9.5px] uppercase tracking-wide text-gold mt-1 leading-tight">
            moisture stated, not measured
          </div>
        )}
        {stage.loss_is_own_metal && (
          <div className="font-condensed text-[9.5px] uppercase tracking-wide text-[#c62828] mt-1 leading-tight">
            all of this is the loss
          </div>
        )}
        {stage.context && (
          <div className="font-condensed text-[9.5px] uppercase tracking-wide text-accent mt-1 leading-tight">
            shared with the ore chain
          </div>
        )}
      </div>
    </div>
  );
}

export default function AmiraStageBreakup({
  chain, rateAvailable,
}: {
  chain: AmiraChain;
  /** Whether the period has a Cr2O3 value on file. See LossGap: it is what
   *  separates "nothing can be priced this month" from "this one is not
   *  charged", which look identical on the wire and mean opposite things. */
  rateAvailable: boolean;
}) {
  const stages = chain.stages ?? [];
  if (stages.length === 0) return null;

  return (
    <div className="overflow-x-auto">
      <div className="flex items-stretch min-w-[900px] px-3 py-3">
        {stages.map((s, i) => {
          const prev = i > 0 ? stages[i - 1] : null;
          /* The boundary between a shared column and one the chain owns is a
             split, not a step that can lose anything. */
          const isSplit = prev !== null && prev.context === true && s.context !== true;
          return (
            <div key={s.key} className="contents">
              {prev !== null &&
                (isSplit ? (
                  <SplitMark />
                ) : s.loss_is_own_metal ? (
                  <BranchMark />
                ) : (
                  <LossGap
                    stage={s}
                    previousLabel={prev.label}
                    rateAvailable={rateAvailable}
                  />
                ))}
              <StageCard stage={s} />
            </div>
          );
        })}
      </div>
    </div>
  );
}
