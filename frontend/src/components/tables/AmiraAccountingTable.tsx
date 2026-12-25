"use client";
/**
 * AMIRA Accounting — contained chromium followed along the chain.
 *
 * WHY THE TABLE IS TRANSPOSED. The mine's own workbook puts the stages across
 * the top and the six measures down the side, and it is read across: one row,
 * say Cr2O3, is followed left to right to watch the grade move between the
 * block model and the furnace. Laying it out the usual way — a row per stage —
 * would make that comparison vertical and break every reader's muscle memory
 * for a sheet they already use. The shape here matches the sheet exactly.
 *
 * TWO CHAINS, NOT ONE. The workbook keeps two balances side by side and so does
 * this screen: ore (HG, MG and LG together) and COB concentrate. They are different
 * products with their own tonnage, assay and losses, and they must never be
 * summed — which is what this screen did until 27 Nov 2026, because the quality
 * service reads inspection plants 1200 AND 1210 and AMIRA took the combined
 * total. On April 2026 that put 3,928.40 Mt of contained chromium against Mines
 * Despatch where the mine's own sheet says 3,604.46; the 323.94 difference was
 * that month's COB despatch sitting inside the ore chain.
 *
 * THE TWO TABLES HAVE DIFFERENT ROWS, and that is the mine's doing, not a
 * drift. Ore is a five-stage chain from the block model to the furnace, read
 * across. COB is a two-column balance -- fed, and produced -- with a Cr2O3 net
 * and two loss rows instead of a chromium net and one. Each follows its own
 * sheet. See ORE_MEASURES and COB_MEASURES.
 *
 * THE EMPTY COLUMNS ARE DELIBERATE on the ore side. It draws every stage it
 * has, greyed where there is no source yet, because the chain starting at the
 * block model IS the point of that table; dropping the columns until they have
 * data would quietly change what the screen is about, and the day they arrive
 * nobody would recognise it as the same table.
 *
 * UoM NOTE. The source sheet labels Cr2O3 and Moisture "Mt". They are
 * percentages — Net Chromium only reproduces the sheet's own figures when they
 * are treated as such. Shown here as "%", since printing Mt against a number
 * like 44.97 would carry a typo into a system of record.
 */
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Calculator, Eye, EyeOff, Table2, Columns3 } from "lucide-react";
import api from "@/lib/api";
import { formatIndian } from "@/lib/utils";
import { useDateFilter } from "@/contexts/useDateFilter";
import type { AmiraResponse, AmiraChain, AmiraStage } from "@/types";
import AmiraStageBreakup from "./AmiraStageBreakup";

/**
 * WHETHER THE COB TABLE IS DRAWN -- the READER'S choice, not a deploy's.
 * Hidden 28 Nov 2026, shown again 2 Dec 2026, and from 3 Dec 2026 there is a
 * Hide button on the COB card itself. It was a build-time constant before, so
 * taking COB off the screen for a week meant shipping a code change and
 * shipping another one to bring it back.
 *
 * REMEMBERED PER BROWSER, not per user and not on the server. It is a view
 * preference, so it has no business in the database; and it is read in an
 * effect rather than during render because this is a server-rendered page and
 * reading localStorage while rendering gives a hydration mismatch.
 *
 * WHAT THE COB TABLE IS NOW (4 Dec 2026). Two columns, Feed and Production,
 * matching the mine's own COB sheet. It ran as a seven-stage chain until that
 * date -- Block Model, ROM, ROM Stack, COB Feed, COB Production, Mines
 * Despatch, Plant Receipt -- and the three stages before the plant were the
 * problem: the step out of ROM into the COB stream is a SPLIT, not a loss, so
 * differencing ROM against ROM Stack booked ore that went to the Ore chain and
 * was SOLD as metal the COB plant had lost. November 2026 read 4,995.68 Mt in
 * that one cell, Rs 24.98 crore, with a -132.52 Mt "gain" on COB Feed partly
 * cancelling it. Neither cell exists now.
 *
 * WHAT IS NO LONGER ON THIS SCREEN, so nobody concludes it stopped being
 * measured: the concentrate's own Mines Despatch and Plant Receipt (November,
 * 1,849.94 Mt at 36.54%, losing 23.26 then 5.53 Mt of chromium). The
 * End-to-End Quality section still carries both. The COB stack tonnage is
 * still in minehub and still read by the service; it simply has no column
 * here any more.
 */
const COB_HIDDEN_KEY = "amira.cobChainHidden";

/** WHICH VIEW OF THE SAME FIGURES IS DRAWN -- the sheet, or a card per stage.
 *
 *  A READER'S CHOICE, remembered per browser, for the same reasons as the COB
 *  switch above: it is a view preference, so it has no business in the
 *  database, and it is read in an effect rather than during render because
 *  this page is server-rendered and reading localStorage while rendering
 *  gives a hydration mismatch.
 *
 *  THE TABLE IS THE DEFAULT and should stay the default. It is the mine's own
 *  sheet, column for column, and it is the thing people already know how to
 *  read. The breakup is the drill-down. */
const VIEW_KEY = "amira.view";
type AmiraView = "table" | "stages";

/** THE SECTION BAR, in the dashboard's own language -- the same condensed
 *  uppercase, gold active text and 2px gold underline as the MIS bar at the
 *  top of the page. It is NOT that component: SectionTabBar is fixed to the
 *  viewport and scroll-spies anchors down a long page. These three are views
 *  of one set of figures, and only one is on screen at a time, so a shared
 *  component would have had to grow a mode for each behaviour. The look is
 *  deliberately shared; the mechanism is not.
 *
 *  THE SHEET IS FIRST AND STAYS THE DEFAULT. It is the mine's own workbook,
 *  column for column, and the thing people already know how to read. */
const VIEWS = [
  { id: "table"      as const, label: "Sheet",          icon: Table2,
    hint: "The mine's own sheet: stages across the top, the six measures "
        + "down the side, read across." },
  { id: "stages"     as const, label: "Stage Breakup",  icon: Columns3,
    hint: "One card per stage: quantity, assay and moisture together, with "
        + "the loss carried in the gap between cards. Same figures." },
];

/** THE TWO TABLES DO NOT SHARE A ROW SET, and since 4 Dec 2026 they do not
 *  pretend to. One list drove both until the mine replaced the COB chain with
 *  the two-column balance its own COB sheet keeps, which carries a Cr2O3 net
 *  and TWO loss rows where ore carries a chromium net and one.
 *
 *  Each list is its own sheet's order, so a row is where its reader expects
 *  it rather than where the other product's reader expects it. */
const ORE_MEASURES = [
  { key: "ore_qty",           label: "Ore Quantity",       uom: "Mt",        dp: 2 },
  { key: "cr2o3",             label: "Cr2O3",              uom: "%",         dp: 2 },
  { key: "moisture",          label: "Moisture",           uom: "%",         dp: 2 },
  { key: "net_chromium",      label: "Net Chromium Qty",   uom: "Mt",        dp: 2 },
  { key: "chromium_loss",     label: "Chromium Loss",      uom: "Mt",        dp: 2 },
  { key: "contribution_loss", label: "Monetary Chromium Loss", uom: "Rs. Lacs", dp: 2 },
] as const;

/** The mine's COB sheet, transposed: one feed and its two outputs.
 *
 *  THE SAME SIX ROWS AS ORE, and only the first label differs — "Quantity",
 *  not "Ore Quantity", because tailings is residue rather than ore. Net
 *  Chromium Qty is the ore table's figure by the ore table's formula, the
 *  104/152 included (the mine, 5 Dec 2026).
 *
 *  A SEVENTH ROW, Chrome Loss, was built and removed on 5 Dec 2026. The
 *  mine's sheet carries it as "Production Cr Net minus Feed Cr Net" — the
 *  same gap in the opposite order — and once Cr Net was settled as contained
 *  chromium it was Chromium Loss negated: two identical rows under different
 *  names, which the mine said was causing confusion on the screen. */
const COB_MEASURES = [
  { key: "ore_qty",           label: "Quantity",           uom: "Mt",        dp: 2 },
  { key: "cr2o3",             label: "Cr2O3",              uom: "%",         dp: 2 },
  { key: "moisture",          label: "Moisture",           uom: "%",         dp: 2 },
  { key: "net_chromium",      label: "Net Chromium Qty",   uom: "Mt",        dp: 2 },
  { key: "chromium_loss",     label: "Chromium Loss",      uom: "Mt",        dp: 2 },
  { key: "contribution_loss", label: "Monetary Chromium Loss", uom: "Rs. Lacs", dp: 2 },
] as const;

type MeasureKey =
  | (typeof ORE_MEASURES)[number]["key"]
  | (typeof COB_MEASURES)[number]["key"];

/** A number, or an em dash where there is nothing to show.
 *
 *  A loss is a negative-is-good quantity, so the colours are the opposite way
 *  round from the rest of the dashboard: metal lost between two stages is red,
 *  and a stage that gained reads green. The sheet shows a gain in brackets,
 *  which is kept — accountants read (55.07) faster than -55.07. */
function Cell({ v, dp, loss }: { v: number | null; dp: number; loss?: boolean }) {
  if (v === null || v === undefined) {
    return <span className="text-txt-light/50">—</span>;
  }
  if (loss) {
    const gain = v < 0;
    return (
      <span className={`font-mono font-semibold ${gain ? "text-success" : "text-[#c62828]"}`}>
        {v < 0 ? `(${formatIndian(Math.abs(v), dp)})` : formatIndian(v, dp)}
      </span>
    );
  }
  return <span className="font-mono text-navy">{formatIndian(v, dp)}</span>;
}

function niceDate(iso: string) {
  const d = new Date(iso + "T00:00:00");
  return d.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
}

/** One chain's table, with the notes that belong to that chain and no others. */
function ChainCard({
  chain, toDate, isLoading, isError, onHide, view, rateAvailable,
}: {
  chain: AmiraChain;
  toDate: string | undefined;
  isLoading: boolean;
  isError: boolean;
  /** Which presentation of the same figures to draw. Chosen once for the
   *  whole section, not per chain -- two balances of the same month shown in
   *  two different shapes is harder to read than either. */
  view: AmiraView;
  /** Passed through to the breakup — see LossGap there. */
  rateAvailable: boolean;
  /** Given only for a chain the reader is allowed to take off the screen. */
  onHide?: () => void;
}) {
  const stages = chain.stages ?? [];
  const live = stages.filter((s) => s.available).length;
  const measures = chain.key === "cob" ? COB_MEASURES : ORE_MEASURES;

  /* No heading is dressed any more. Mines Closing Stock and Production +
     Closing Stock carried an "as on" date until 28 Nov 2026, when the mine
     took both columns out of the table -- stock holds a tonnage and no assay,
     so neither could ever have shown a contained chromium. If they come back,
     so does the date. */

  return (
    <div className="bg-white rounded-lg border border-border-light shadow-card overflow-hidden">
      <div className="px-3 py-2 border-b border-border-light bg-bg-section/60 flex flex-wrap
                      items-baseline gap-x-2">
        <span className="font-condensed font-bold text-[11px] text-navy uppercase tracking-wide">
          {chain.label}
        </span>
        <span className="text-[10px] text-txt-light">{chain.note}</span>
        <span className="ml-auto text-[10px] font-mono text-txt-light">
          {live} of {stages.length} stages
        </span>
        {onHide && (
          <button
            type="button"
            onClick={onHide}
            title={"Take the COB chain off this screen. It stays hidden on "
                 + "this browser until you show it again; nothing is deleted "
                 + "and no figure changes."}
            className="self-center flex items-center gap-1 rounded px-1.5 py-0.5
                       text-[10px] font-medium text-txt-light hover:text-navy
                       hover:bg-bg-section transition-colors
                       focus:outline-none focus-visible:ring-1 focus-visible:ring-navy"
          >
            <EyeOff size={11} />
            Hide
          </button>
        )}
      </div>

      {view === "stages" ? (
        <AmiraStageBreakup chain={chain} rateAvailable={rateAvailable} />
      ) : (
      <div className="overflow-x-auto">
        <table className="w-full text-[11px] border-collapse">
          <thead>
            <tr className="bg-bg-section">
              {/* Sticky on the CELLS, not the row — under border-collapse a
                  position:sticky on <th>'s parent does nothing. */}
              <th className="sticky left-0 z-10 bg-bg-section px-3 py-2.5 text-left font-condensed
                             font-bold text-[10px] text-navy uppercase tracking-wide
                             border-r border-border-light min-w-[150px]">
                Particulars
              </th>
              <th className="px-2 py-2.5 text-center font-condensed font-bold text-[10px]
                             text-navy uppercase tracking-wide border-r border-border-light">
                UoM
              </th>
              {stages.map((s) => (
                <th
                  key={s.key}
                  className={`px-3 py-2.5 text-right font-condensed font-bold text-[10px]
                              uppercase tracking-wide border-r border-border-light
                              last:border-r-0 min-w-[120px] align-bottom
                              ${s.available ? "text-navy" : "text-txt-light/60"}`}
                >
                  {s.label}
                  {!s.available && (
                    <div className="text-[8px] font-normal normal-case tracking-normal
                                    text-txt-light/50 mt-0.5">
                      not yet sourced
                      {/* AND WHY, when the source could say. A column the mine
                          has been filling in reads as a broken entry screen
                          without it -- which is exactly how 10 Dec 2026 was
                          spent. The sentence is counted on the server from the
                          same rows the column is decided on; nothing about it
                          is written in here. */}
                      {s.pending_reason && (
                        <div className="mt-1 max-w-[190px] ml-auto text-right leading-snug
                                        text-txt-light/70 whitespace-normal">
                          {s.pending_reason}
                        </div>
                      )}
                    </div>
                  )}
                  {/* Block Model and ROM are ONE measurement feeding both
                      chains -- the mine is measured once, not twice, and
                      without this label a reader adding the two Totals would
                      double-count it. Since 2 Dec 2026 a shared column is
                      still differenced like any other (the mine asked for
                      every COB cell filled), so this says where the figure
                      comes from, not that it sits out of the sum. The ROM
                      Stack loss beside it is therefore mostly the SPLIT --
                      ore that went to the Ore chain, where it is counted as
                      despatched. The plant's own performance starts at COB
                      Feed. */}
                  {s.context && s.available && (
                    <div className="text-[8px] font-normal normal-case tracking-normal
                                    text-txt-light/60 mt-0.5">
                      shared with Ore
                    </div>
                  )}
                </th>
              ))}
            </tr>
          </thead>

          <tbody className="divide-y divide-border-light/60">
            {isLoading ? (
              <tr>
                <td colSpan={stages.length + 2} className="px-4 py-8 text-center text-txt-muted">
                  Loading…
                </td>
              </tr>
            ) : isError ? (
              <tr>
                <td colSpan={stages.length + 2} className="px-4 py-8 text-center text-[#c62828]">
                  Could not load AMIRA accounting
                </td>
              </tr>
            ) : (
              measures.map((m) => {
                const isLoss = m.key === "chromium_loss"
                            || m.key === "contribution_loss";
                return (
                  <tr key={m.key} className="hover:bg-bg-section/40 transition-colors">
                    <td className="sticky left-0 z-10 bg-white px-3 py-2.5 font-condensed
                                   font-bold text-[11px] text-navy border-r border-border-light">
                      {m.label}
                    </td>
                    <td className="px-2 py-2.5 text-center text-[10px] text-txt-light
                                   border-r border-border-light whitespace-nowrap">
                      {m.uom}
                    </td>
                    {/* The stage a loss was measured against is NOT printed in
                        the cell -- at the mine's instruction, 24 Nov 2026. The
                        API still sends `loss_against` and the footnote still
                        says which stages Mines Despatch spans, so the
                        provenance is on the screen in prose rather than as a
                        label under every figure. */}
                    {stages.map((s) => (
                      <td
                        key={s.key}
                        className={`px-3 py-2.5 text-right border-r border-border-light
                                    last:border-r-0 ${
                                      !s.available ? "bg-bg-section/30"
                                        : s.context ? "bg-bg-section/15" : ""}`}
                      >
                        <Cell
                          v={(s[m.key as MeasureKey] ?? null) as number | null}
                          dp={m.dp}
                          loss={isLoss}
                        />
                        {/* A BORROWED FIGURE MUST NOT READ AS A MEASURED ONE.
                            Every number in this table is measured except this
                            one, and it feeds Net Chromium, the loss and the
                            rupees beneath it -- so the cell says where it
                            came from rather than leaving the reader to find
                            out from the service. */}
                        {m.key === "moisture" && (s.moisture_imputed ?? 0) > 0 && (
                          <span
                            className="block text-[9px] font-semibold text-amber-700 leading-tight"
                            title={`${s.moisture_imputed} of ${s.stacks ?? "?"} `
                                 + `stacks carry no moisture of their own; the `
                                 + `ROM sampled on the day each was built is `
                                 + `used instead. Not stored against the stack.`}
                          >
                            from ROM
                            {(s.stacks ?? 0) > (s.moisture_imputed ?? 0)
                              ? ` (${s.moisture_imputed}/${s.stacks})` : ""}
                          </span>
                        )}
                      </td>
                    ))}
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
      )}

      {/* THE NOTES BLOCK WAS REMOVED ON 29 NOVEMBER 2026, at the mine's
         instruction: the table carries the formula bar beneath it and
         nothing else.

         WHAT IT SAID IS NOT LOST, and must not be rediscovered the hard
         way. Every caveat it carried is written where the figure is made,
         in services/amira.py -- that a negative Chromium Loss is stock
         movement and not metal found, that Block Model borrows ROM's
         tonnage because Surpac was never loaded, that ROM's loss is a
         grade variance with tonnage and moisture cancelling on both
         sides, that plant tonnage mirrors despatch until the plant-side
         gate record is identified, and that a loss spans whatever stages
         are unsourced between it and the column it measures against.

         If the notes come back, take them from those docstrings rather
         than rewriting them; they are the same sentences. */}
    </div>
  );
}

/** "Nov 2026" from "2026-11-01".
 *
 *  Split by hand rather than through `new Date(iso)`, which reads a bare date
 *  as UTC midnight and renders the month BEFORE in any zone behind it -- a
 *  period that starts in November would read October on half the estate. */
function monthLabel(iso: string | null): string {
  if (!iso) return "\u2014";
  const [y, m] = iso.split("-");
  const names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                 "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return names[Number(m) - 1] ? `${names[Number(m) - 1]} ${y}` : iso;
}

export default function AmiraAccountingTable() {
  const from = useDateFilter((x) => x.apiFrom);
  const to = useDateFilter((x) => x.apiTo);

  const q = useQuery<AmiraResponse>({
    queryKey: ["amira", from, to],
    queryFn: async () =>
      (await api.get("/amira", { params: { from_date: from, to_date: to } })).data,
    staleTime: 5 * 60 * 1000,
  });

  /* `chains` is the shape; `stages` is the ore chain repeated at the top level
     for callers written against the single-chain response. Falling back to it
     keeps the screen working against a backend that has not been restarted. */
  const chains: AmiraChain[] = q.data?.chains?.length
    ? q.data.chains
    : q.data
      ? [{
          key: "ore", label: "Ore",
          note: "HG, MG and LG together. Excludes COB concentrate.",
          stages: q.data.stages ?? [], total: q.data.total,
          pending_stages: q.data.pending_stages ?? [],
        }]
      : [];
  /* FALSE UNTIL THE EFFECT RUNS, deliberately. The server renders this page
     and has no localStorage, so reading the stored choice during render would
     have the server draw COB and the browser draw it hidden, which React
     reports as a hydration mismatch. Starting shown and hiding in an effect
     costs one frame and is correct in both places. */
  const [cobHidden, setCobHidden] = useState(false);
  useEffect(() => {
    try {
      setCobHidden(window.localStorage.getItem(COB_HIDDEN_KEY) === "1");
    } catch {
      /* Private window, or site data blocked. The chain simply shows. */
    }
  }, []);

  /* Same reasoning, same shape: the table until the effect says otherwise. */
  const [view, setView] = useState<AmiraView>("table");
  useEffect(() => {
    try {
      const v = window.localStorage.getItem(VIEW_KEY);
      /* Checked against the list rather than trusted. A value left behind
         by an older build -- or by a hand-edited key -- would otherwise
         put the section into a view that no longer renders anything. */
      if (VIEWS.some((x) => x.id === v)) setView(v as AmiraView);
    } catch {
      /* Private window, or site data blocked. The sheet simply shows. */
    }
  }, []);

  function setViewPersisted(v: AmiraView) {
    setView(v);
    try {
      window.localStorage.setItem(VIEW_KEY, v);
    } catch {
      /* The screen obeys for this visit; it just will not be remembered. */
    }
  }

  function setCobHiddenPersisted(hidden: boolean) {
    setCobHidden(hidden);
    try {
      window.localStorage.setItem(COB_HIDDEN_KEY, hidden ? "1" : "0");
    } catch {
      /* The screen still obeys for this visit; it just will not be remembered. */
    }
  }

  const hasCob = chains.some((c) => c.key === "cob");
  const shown = cobHidden ? chains.filter((c) => c.key !== "cob") : chains;
  const liveAll = shown.reduce(
    (n, c) => n + (c.stages ?? []).filter((s) => s.available).length, 0);
  const allStages = shown.reduce((n, c) => n + (c.stages ?? []).length, 0);

  return (
    <section className="space-y-2">
      <div className="section-title">
        <Calculator size={13} />
        AMIRA Accounting
        <span className="text-[10px] text-txt-light font-medium normal-case tracking-normal ml-1">
          contained chromium, mine to plant
        </span>
        <span className="ml-auto text-[10px] font-mono text-txt-light normal-case tracking-normal">
          Phase 1 · {liveAll} of {allStages} stages
        </span>

      </div>

      {/* BOTH VIEWS OF ONE SET OF FIGURES, and the bar shows both at once
          rather than toggling. A reader who lands on the breakup must be able
          to see that the sheet is still there, or the section looks like it
          was replaced. */}
      <div className="bg-white rounded-lg border border-border-light shadow-card
                      flex items-stretch overflow-x-auto scrollbar-thin h-[38px]">
        {VIEWS.map(({ id, label, icon: Icon, hint }) => {
          const active = view === id;
          return (
            <button
              key={id}
              type="button"
              onClick={() => setViewPersisted(id)}
              title={hint}
              aria-pressed={active}
              className={`relative flex items-center gap-[6px] px-4 h-full shrink-0
                          font-condensed text-[11px] font-bold tracking-[.1em]
                          uppercase transition-colors duration-150
                          focus:outline-none focus-visible:ring-1
                          focus-visible:ring-inset focus-visible:ring-navy ${
                            active
                              ? "text-[#c8960c]"
                              : "text-[#8899bb] hover:text-[#3a4a6b] hover:bg-[#f8fafd]"
                          }`}
            >
              {active && (
                <span className="absolute bottom-0 left-0 right-0 h-[2px] bg-[#c8960c]" />
              )}
              <Icon size={13} className="shrink-0" />
              <span>{label}</span>
            </button>
          );
        })}
      </div>

      {q.isLoading && shown.length === 0 && (
        <div className="bg-white rounded-lg border border-border-light shadow-card px-4 py-8
                        text-center text-txt-muted text-[11px]">
          Loading…
        </div>
      )}
      {q.isError && shown.length === 0 && (
        <div className="bg-white rounded-lg border border-border-light shadow-card px-4 py-8
                        text-center text-[#c62828] text-[11px]">
          Could not load AMIRA accounting
        </div>
      )}

      {shown.map((c) => (
        <ChainCard
          key={c.key}
          chain={c}
          toDate={q.data?.to_date}
          isLoading={q.isLoading}
          isError={q.isError}
          onHide={c.key === "cob" ? () => setCobHiddenPersisted(true) : undefined}
          view={view}
          rateAvailable={Boolean(q.data?.rate_available)}
        />
      ))}

      {/* THE WAY BACK IS ON THE SCREEN, not in a settings page. A control that
          hides a whole balance and leaves no trace of itself is how a reader
          ends up believing the mine keeps one chain. This line says COB exists
          and is being withheld, which is a different statement from silence. */}
      {hasCob && cobHidden && (
        <div className="bg-white rounded-lg border border-border-light border-dashed
                        shadow-card px-3 py-2 flex flex-wrap items-center gap-x-2">
          <span className="font-condensed font-bold text-[11px] text-txt-light
                           uppercase tracking-wide">
            COB
          </span>
          <span className="text-[10px] text-txt-light">
            hidden on this browser — the figures are unchanged
          </span>
          <button
            type="button"
            onClick={() => setCobHiddenPersisted(false)}
            className="ml-auto flex items-center gap-1 rounded px-1.5 py-0.5
                       text-[10px] font-medium text-navy hover:bg-bg-section
                       transition-colors focus:outline-none
                       focus-visible:ring-1 focus-visible:ring-navy"
          >
            <Eye size={11} />
            Show
          </button>
        </div>
      )}

      {/* The arithmetic, once for both chains — they share every constant. */}
      <div className="bg-white rounded-lg border border-border-light shadow-card
                      px-3 py-1.5 flex flex-wrap gap-x-4 gap-y-1">
        <p className="text-[9px] font-mono text-success/70 leading-tight">
          <span className="font-semibold text-success/60">NET Cr · </span>
          ORE × (1 − MOIST%) × Cr2O3% × {q.data?.cr2o3_to_cr ?? "0.68421"}
        </p>
        {/* The three terms, not the 0.75 they reduce to. When NSR moves, the
            number that changed has to be visible on the screen that used it.

            NO FALLBACKS ANY MORE, and that is the point of the change behind
            them. These used to read `?? 115000`, which was honest while they
            were constants in the service and became a lie the moment they
            came from a table: with nothing filed the screen would print
            ₹1,15,000 beside a column of blank cells, and the one person who
            could tell it was wrong is the person it was hiding it from. */}
        {q.data?.rate_available ? (
          <>
            <p className="text-[9px] font-mono text-success/70 leading-tight">
              <span className="font-semibold text-success/60">MONETARY Cr LOSS · </span>
              (Cr LOSS × 152/104) × ₹
              {q.data.cr2o3_value_per_t?.toLocaleString("en-IN")}/t Cr₂O₃ ÷ 10⁵
            </p>
            <p className="text-[9px] font-mono text-success/70 leading-tight">
              {/* THE RATIO SPELT OUT, because 152/104 above is the only term
                  a reader cannot check against a figure on this screen. The
                  FeCr terms are deliberately gone: they no longer price
                  anything, and leaving them here would have them read as the
                  working behind a number they take no part in. */}
              <span className="font-semibold text-success/60">i.e. </span>
              Cr LOSS × 1.4615 × ₹
              {q.data.cr2o3_value_per_t?.toLocaleString("en-IN")}
              {" · "}
              {/* WHICH PERIOD, not just which numbers. Two people running
                  November either side of a rate being filed get different
                  money figures, and this is the only thing on the screen that
                  explains it. */}
              <span className={q.data.rate_stale ? "text-amber-600 font-semibold" : ""}>
                {q.data.rate_stale ? "LAST KNOWN · " : ""}
                from {monthLabel(q.data.rate_effective_from)}
              </span>
            </p>
          </>
        ) : (
          <p className="text-[9px] font-mono text-amber-700 leading-tight">
            <span className="font-semibold">MONETARY Cr LOSS · </span>
            no rate filed — the chromium losses stand, the rupee figures are
            blank until a Cr₂O₃ value is set
          </p>
        )}
        <p className="text-[9px] font-mono text-success/70 leading-tight">
          <span className="font-semibold text-success/60">DESPATCH &amp; RECEIPT · </span>SAP
        </p>
      </div>
    </section>
  );
}
