/* Equipment Availability — what the fleet can do this shift, and what is
 * stopping the rest.
 *
 * The same declarations the Pre-deployment tab collects, read as a management
 * question rather than a filling-in question. Nothing here is counted in the
 * browser: every figure arrives from /minehub/equipment-availability, which
 * builds on the sheet itself, so this screen, that tab and the mine's Excel
 * cannot disagree.
 *
 * BUILT AGAINST THE MINE'S OWN REFERENCE DASHBOARD, with three deliberate
 * departures from it:
 *
 *   1. The reference totals availability as "owned ready + every hired
 *      machine", with the hired ones hard-coded as running. Two of the ten
 *      hired machines are down today, so that formula publishes a figure
 *      several points high and never says so. Here hired breakdowns count.
 *
 *   2. Long B/D gets its own tile. A machine waiting on a fitter and a
 *      machine out for a month are different problems; one is this morning's,
 *      the other is next week's plan.
 *
 *   3. The reference throws the breakdown reasons away. They are the richest
 *      thing on the sheet -- six tippers down on Low RPM is one fault
 *      repeated six times, not six breakdowns -- so they are ranked here,
 *      both as written and rolled up to the system at fault.
 */

"use client";

import React, { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle, CalendarDays, CheckCircle2, Clock, Download, Loader2,
  Forklift, Layers, Search, Tags, Timer, Tractor, TrendingDown, Truck,
  Wrench, X, Zap,
} from "lucide-react";

import api from "@/lib/api";
import { useDateFilter } from "@/contexts/useDateFilter";
import {
  atStatus, BANDS, countOf, inBand, inScope, isDown, LABEL_TOTAL, UNLABELLED,
  type Only,
} from "./equipmentAvailabilityFilter";
import {
  Alert, Button, Card, CardHeader, Chip, EmptyRow, filterSelectClass,
  inputClass, Td, Th, type Tone,
} from "@/components/minehub/ui";

/* ── what the server sends ────────────────────────────────────────────── */
interface Label { code: string; label: string; tone: Tone }

interface Machine {
  asset_id: number;
  fleet_code: string;
  nickname?: string | null;
  asset_ref: string | null;
  type_name: string | null;
  is_tipper: boolean;
  hired: boolean;
  declaration: string;
  reason: string;
  down_days: number | null;
  carried_over: boolean;
  labels: Label[];
  ev: boolean;
  vendor: string | null;
}

interface Kpis {
  total: number; owned: number; hired: number;
  ready: number; availability: number | null;
  down: number; down_share: number | null;
  owned_down: number; owned_availability: number | null;
  hired_down: number; hired_availability: number | null;
  long_down: number; maintenance: number;
  carried_over: number; confirmed_today: number;
  ev: number; disagreements: number;
}

interface Group {
  key: string; owner: string; kind: string;
  total: number; running: number; down: number; long_down: number;
  availability: number | null;
}

interface ClassBox {
  name: string; is_tipper: boolean;
  total: number; running: number; down: number; long_down: number; hired: number;
}

interface Cause { fault: string; count: number; machines: string[]; long_down: number }
interface SystemRow { system: string; count: number; machines: string[]; long_down: number }
interface LabelRow {
  code: string; label: string; tone: Tone;
  total: number; running: number; down: number; long_down: number;
}

interface Board {
  day: string; shift: string | null;
  machines: Machine[];
  kpis: Kpis;
  groups: Group[];
  classes: ClassBox[];
  causes: Cause[];
  systems: SystemRow[];
  labels: LabelRow[];
  history: { days: number; first: string | null; last: string | null };
  /* Machines in the register that this board does not count, grouped by the
     stage that keeps them off it. For information only: nothing above uses it. */
  excluded?: {
    total: number;
    stages: { code: string; label: string; machines: number;
              items: { fleet_code: string; nickname: string | null;
                       type_name: string | null }[] }[];
  };
}

const SHIFTS = ["A", "B", "C", "GENERAL"];

/** How each declaration is said, and what colour it wears. One place, because
 *  the tiles, the pills and the filter chips all have to say the same word. */
const SAYS: Record<string, { label: string; tone: Tone }> = {
  READY:       { label: "Ready",       tone: "emerald" },
  RESTRICTED:  { label: "Restricted",  tone: "amber" },
  RUNNING_BD:  { label: "Breakdown",   tone: "rose" },
  LONG_BD:     { label: "Long B/D",    tone: "rose" },
  MAINTENANCE: { label: "Maintenance", tone: "amber" },
  LOCKED:      { label: "In handover", tone: "slate" },
};
const said = (d: string) => SAYS[d] ?? { label: d, tone: "slate" as Tone };

/** The four blocks the mine's own sheet is laid out in. */
/* The six lists, paired owned-beside-hired, matching the six rings above.
   The membership rule lives in the filter module beside the server's mirror
   of it, not here, so there is one answer to "is this an excavator". */
/* The three fleets, each with its own ground.
 *
 * THE HUES ARE PICKED FROM WHAT STATUS DOES NOT USE. Green, gold and red are
 * spoken for by the rings -- a panel in any of them would read as a verdict on
 * the fleet standing on it, so a struggling tipper pair on a green ground
 * would be saying two opposite things at once. Indigo, violet and slate say
 * nothing about how a fleet is doing, which is exactly what is wanted from a
 * background: tell the reader which two cards belong together, and nothing
 * else.
 *
 * Slate falls to Equipment on purpose. It is the band that means "everything
 * that is not a tipper or an excavator", and a neutral grey is the honest
 * colour for a remainder -- the two named fleets get the two named hues. */
const FLEETS = [
  { kind: "Tipper",    label: "Tippers",
    wash: "bg-indigo-bg", border: "border-indigo-ring", text: "text-indigo" },
  { kind: "Excavator", label: "Excavators",
    wash: "bg-violet-bg", border: "border-violet-ring", text: "text-violet" },
  { kind: "Equipment", label: "Equipment",
    wash: "bg-slate-bg",  border: "border-slate-ring",  text: "text-slate" },
] as const;

const BLOCKS = BANDS.map((b) => ({
  ...b,
  icon: b.band === "Tipper" ? Truck : b.band === "Excavator" ? Tractor : Wrench,
}));

export default function EquipmentAvailabilitySection() {
  /* THE DAY IS THE HEADER'S, NOT THIS SCREEN'S.
     This page had a date box of its own sitting directly under the range in
     the header -- two dates on one screen, and only one of them doing
     anything. The codebase already decided that question for Equipment 360
     and wrote down why: an inert control is how people learn to distrust the
     filter on every other screen too.
     The header carries a RANGE and this board is one day, so it reads the
     END of the range -- the latest day asked for, which is what a range
     ending today means. The card says so, rather than leaving somebody to
     wonder whether they are looking at a month. */
  const { apiTo, label: rangeLabel } = useDateFilter();
  const day = apiTo;
  const [shift, setShift] = useState("");
  const [board, setBoard] = useState<Board | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // Which stage's list of left-out machines is open, if any.
  const [outStage, setOutStage] = useState<string | null>(null);

  const [only, setOnly] = useState<Only>("all");
  const [find, setFind] = useState("");
  const [system, setSystem] = useState<string | null>(null);
  // Which equipment class, and which label. Independent of each other and of
  // everything else: "the old drills that are down" is four narrowings of one
  // list, and each has to survive the other three.
  const [cls, setCls] = useState<string | null>(null);
  const [lbl, setLbl] = useState<string | null>(null);
  /* Which ring's list is open. Holds the GROUP KEY ("Owned Tipper"), not the
     rows, so the modal re-reads the board after a refetch instead of showing
     a frozen copy of a shift that has since been re-declared. */
  const [openBand, setOpenBand] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    (async () => {
      setBusy(true); setError(null);
      try {
        const r = await api.get("/minehub/equipment-availability",
          { params: { day, shift } });
        if (!alive) return;
        setBoard(r.data);
        if (!shift && r.data?.shift) setShift(r.data.shift);
      } catch {
        if (alive) setError("The board could not be loaded. It may just need another go.");
      } finally {
        if (alive) setBusy(false);
      }
    })();
    return () => { alive = false; };
  }, [day, shift]);

  const k = board?.kpis;

  /* Machines a system filter selects. Held as a set of fleet codes because
     the server already decided which machine belongs to which system, and
     re-deciding it here is how the chart and the table start disagreeing. */
  const inSystem = useMemo(() => {
    if (!system) return null;
    const row = (board?.systems ?? []).find((x) => x.system === system);
    return row ? new Set(row.machines) : new Set<string>();
  }, [board, system]);

  /* EVERYTHING EXCEPT THE STATUS CHIPS. The chips have to count within this
     pool, not within the whole fleet -- choose Drill and "Not working · 23"
     above three rows is a number that was never true of anything on screen. */
  const scoped = useMemo(
    () => (board?.machines ?? []).filter(
      (m) => inScope(m, { cls, lbl, inSystem, find })),
    [board, find, cls, lbl, inSystem]);

  const shown = useMemo(
    () => scoped.filter((m) => atStatus(m, only)), [scoped, only]);

  const narrowed = only !== "all" || find.trim() !== ""
                || Boolean(system) || Boolean(cls) || Boolean(lbl);

  return (
    <div className="space-y-4">
      {/* ── which shift ──────────────────────────────────────────────── */}
      <Card>
        <CardHeader
          title="Equipment Availability"
          subtitle="How much of the fleet can work this shift, and what is stopping the rest. The same declarations the Pre-deployment sheet collects — counted once, on the server."
          subtitleOnIcon
          icon={Forklift}
          tone="gold"
          actions={
            <>
              <span className="inline-flex items-center gap-1.5 text-[11.5px]
                               text-txt-muted mr-1">
                <CalendarDays className="w-3.5 h-3.5 text-txt-light" />
                {fmtDay(day)}
              </span>
              <div className="inline-flex rounded-lg border border-border overflow-hidden">
                {SHIFTS.map((sx) => (
                  <button key={sx} onClick={() => setShift(sx)}
                    title={sx === "GENERAL" ? "General shift" : `${sx} shift`}
                    aria-pressed={shift === sx}
                    className={`px-3 py-1.5 text-[12px] font-semibold transition-colors
                      ${shift === sx ? "bg-navy text-white"
                                     : "bg-bg-base text-txt-muted hover:bg-bg-light"}`}>
                    {sx === "GENERAL" ? "Gen" : sx}
                  </button>
                ))}
              </div>
              {/* The SAME file the Pre-deployment tab hands out. A second
                  export built here would be a second thing to keep in step
                  with the mine's paper. */}
              <Button variant="secondary"
                onClick={() => {
                  const q = new URLSearchParams({ day, shift }).toString();
                  window.open(`/api/minehub/predeployment/export?${q}`, "_blank");
                }}>
                <Download className="w-3.5 h-3.5" /> Excel
              </Button>
            </>
          }
        />
        {/* A RANGE IN THE HEADER OVER A ONE-DAY BOARD NEEDS SAYING. Without
            this line somebody reading "1 - 10 Dec" above a 71% could
            reasonably take it for ten days of average availability. */}
        <div className="px-5 py-2 border-t border-border-light bg-bg-light
                        text-[11.5px] text-txt-muted">
          A shift is declared on one day, so this board shows{" "}
          <span className="font-semibold text-txt-secondary">{fmtDay(day)}</span>
          {" "}— the last day of the header&rsquo;s range ({rangeLabel}). Change the
          date up there to look at another.
        </div>
        {/* NOT COUNTED HERE. Information only -- these machines are outside
            every figure below, and this strip changes none of them. It says
            where the rest of the register went. */}
        {board?.excluded && board.excluded.total > 0 && (() => {
          const ex = board.excluded;
          const open = ex.stages.find((x) => x.code === outStage) ?? null;
          return (
            <div className="px-5 py-2.5 border-t border-border-light text-[12px]">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
                <span className="text-[10.5px] font-semibold uppercase tracking-wider text-txt-muted">
                  Not counted here
                </span>
                <span className="font-semibold text-txt-secondary">
                  {ex.total} machine{ex.total === 1 ? "" : "s"}
                </span>
                <span className="text-txt-muted">by stage:</span>
                {ex.stages.map((x) => (
                  <button key={x.code} type="button"
                    onClick={() => setOutStage(outStage === x.code ? null : x.code)}
                    aria-pressed={outStage === x.code}
                    title={`Show the ${x.machines} ${x.label.toLowerCase()} machine${x.machines === 1 ? "" : "s"}`}
                    className={`px-2 py-0.5 rounded-full border text-[11.5px] transition-colors
                      ${outStage === x.code
                        ? "bg-navy text-white border-navy"
                        : "bg-bg-base text-txt-secondary border-border-light hover:bg-bg-light"}`}>
                    <span className="font-semibold">{x.machines}</span> {x.label}
                  </button>
                ))}
                <span className="text-txt-muted">
                  &mdash; for information only; not part of the availability below.
                </span>
              </div>
              {open && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {open.items.map((m) => (
                    <span key={m.fleet_code}
                      title={m.type_name ?? undefined}
                      className="px-2 py-0.5 rounded bg-bg-light text-txt-secondary text-[11.5px]">
                      {m.fleet_code}
                      {m.nickname && m.nickname.trim() !== m.fleet_code
                        && <span> ({m.nickname})</span>}
                      {m.type_name && <span className="text-txt-muted"> &middot; {m.type_name}</span>}
                    </span>
                  ))}
                </div>
              )}
            </div>
          );
        })()}
      </Card>

      {/* The ring's list. Rows come from the board every render, and the
          band rule is the same one the tables use. */}
      {openBand && board && (() => {
        const b = BANDS.find((x) => `${x.hired ? "Hired" : "Owned"} ${x.band}` === openBand);
        if (!b) return null;
        return (
          <BandModal
            title={b.label}
            rows={board.machines.filter((m) => inBand(m, b.key))}
            onClose={() => setOpenBand(null)} />
        );
      })()}

      {error && <Alert tone="error">{error}</Alert>}
      {busy && !board && (
        <div className="flex items-center gap-2 text-txt-muted text-sm px-1">
          <Loader2 className="w-4 h-4 animate-spin" /> Reading the sheet…
        </div>
      )}

      {k && board && (
        <>
          {/* ── how much can work ────────────────────────────────────────
              ONE CARD, NOT THREE. Owned 62% and Hired 92% were tiles, and
              then the same two figures appeared again split by tipper and
              machine in a card below, under a heading saying the same thing a
              third way. A reader comparing 62% against 57% and 68% is doing
              arithmetic to discover they are one fact at two depths. The
              headline leads, the split stands beside it, and the two numbers
              that change a plan rather than describe today sit underneath,
              where they are read last. */}
          <Card>
            <CardHeader
              title="How much of the fleet can work"
              subtitle="The headline counts every machine in service, hired ones included and counted honestly. Beside it, the fleet split three ways — tippers, excavators, everything else — with what the mine owns next to what it hires."
              subtitleOnIcon icon={CheckCircle2} tone="gold"
/>

            <div className="grid xl:grid-cols-[13.5rem_1fr] gap-3.5 p-4">
              <div className="flex flex-col justify-center rounded-xl border
                              border-border-light bg-bg-light px-5 py-4">
                <span className="font-condensed text-[10.5px] font-bold uppercase
                                 tracking-[.14em] text-txt-light">
                  Fleet availability
                </span>
                <span className={`text-[2.75rem] leading-none font-bold tabular-nums
                                  mt-1.5 ${pctClass(k.availability)}`}>
                  {k.availability === null ? "—" : `${Math.round(k.availability)}%`}
                </span>
                <span className="block h-2 rounded-full bg-bg-base mt-3 overflow-hidden">
                  <span className={`block h-full rounded-full ${barClass(k.availability)}`}
                        style={{ width: `${Math.max(2, Math.min(100, k.availability ?? 0))}%` }} />
                </span>
                <span className="text-[12px] text-txt-muted mt-2">
                  <span className="font-semibold text-txt-secondary">{k.ready}</span>
                  {" "}of {k.total} machines can work
                </span>
                <span className="text-[11px] text-txt-light mt-0.5">
                  {k.owned_down} owned down &middot; {k.hired_down} hired down
                </span>
              </div>

              {/* THREE PANELS OF TWO, NOT SIX CARDS IN A ROW.
                  The pair is the unit of meaning here -- owned against hired
                  for ONE fleet -- and six identical cards in a line left the
                  reader to work out which two belonged together by reading
                  the labels. A shared panel does that before a word is read.
                  The fleet is named once on the panel, so each card inside it
                  needs only say Owned or Hired. */}
              <div className="grid gap-2.5 sm:grid-cols-2 xl:grid-cols-3">
                {FLEETS.map((f) => {
                  const pair = board.groups.filter((g) => g.kind === f.kind);
                  if (pair.length === 0) return null;
                  const run = pair.reduce((n, g) => n + g.running, 0);
                  const tot = pair.reduce((n, g) => n + g.total, 0);
                  return (
                    <div key={f.kind}
                      className={`rounded-xl border ${f.border} ${f.wash} p-2.5`}>
                      <div className="flex items-baseline gap-2 px-1 pb-2">
                        <span className={`text-[11px] font-bold uppercase
                                          tracking-[.1em] ${f.text}`}>
                          {f.label}
                        </span>
                        {/* The fleet's own total, so the panel is a figure in
                            its own right and not only a container. */}
                        <span className="ml-auto text-[11.5px] tabular-nums text-txt-muted">
                          <span className="font-semibold text-txt-secondary">{run}</span>
                          {" "}of {tot} working
                        </span>
                      </div>
                      <div className="grid grid-cols-2 gap-2">
                        {pair.map((g) => (
                          <Ring key={g.key} g={g} onClick={() => setOpenBand(g.key)} />
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            <div className="grid sm:grid-cols-2 border-t border-border-light">
              <Stat icon={Timer} tone={k.long_down ? "rose" : "emerald"}
                label="Long breakdown" value={k.long_down}
                hint={k.long_down
                  ? "not coming back this week — plan without them"
                  : "nothing is out long-term"} />
              <Stat icon={Clock} tone={k.carried_over ? "amber" : "emerald"}
                label="Confirmed today" value={`${k.confirmed_today} / ${k.total}`}
                hint={k.carried_over
                  ? `${k.carried_over} carried over — nobody has looked at them today`
                  : "every machine was declared today"}
                divider />
            </div>
          </Card>

          {/* ── by category ───────────────────────────────────────────── */}
          {board.classes.length > 0 && (
            <Card>
              <CardHeader
                title="By category"
                subtitle="Every class of machine with its own availability. One dozer down out of three matters more than one tipper down out of forty, and the fleet figure above cannot show that. Click a category to read the whole screen through it."
                subtitleOnIcon icon={Layers} tone="indigo"
                actions={cls ? (
                  <Button variant="secondary" onClick={() => setCls(null)}>
                    <X className="w-3.5 h-3.5" /> All categories
                  </Button>
                ) : undefined}
              />
              {/* A GRID, NOT A WRAP. Thirteen chips of their own widths wrapped
                  into a ragged two rows that read as a paragraph; on a grid
                  the percentages line up in columns, which is what makes the
                  weak categories findable without reading each one. */}
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5
                              xl:grid-cols-7 gap-2 p-4">
                {board.classes.map((c) => (
                  <ClassChip key={c.name} c={c} on={cls === c.name}
                             onClick={() => setCls(cls === c.name ? null : c.name)} />
                ))}
              </div>
            </Card>
          )}

          {/* ── availability by label ─────────────────────────────────── */}
          {board.labels.filter((r) => r.code !== LABEL_TOTAL).length > 1 && (
            <Card>
              <CardHeader
                title="New against old"
                subtitle="The fleet counted by what the mine calls it. This is the comparison the sheet could never make, and the one a replacement case is built on. Click one to read the screen through it."
                subtitleOnIcon icon={Tags} tone="violet"
                actions={lbl ? (
                  <Button variant="secondary" onClick={() => setLbl(null)}>
                    <X className="w-3.5 h-3.5" /> All labels
                  </Button>
                ) : undefined} />
              <div className="flex flex-wrap gap-2 p-4">
                {board.labels.filter((r) => r.code !== LABEL_TOTAL).map((r) => {
                  const pct = r.total ? Math.round((100 * r.running) / r.total) : null;
                  const on = lbl === r.code;
                  return (
                    <button key={r.code} type="button"
                      onClick={() => setLbl(on ? null : r.code)}
                      title={`Read the screen through ${r.label.toLowerCase()} only`}
                      className={`text-left rounded-xl border bg-bg-base px-4 py-3
                                  min-w-[9.5rem] transition-all
                                  ${on ? "border-gold ring-2 ring-gold/20"
                                       : "border-border-light hover:shadow-md hover:-translate-y-px"}`}>
                      <Chip tone={r.tone} dot={r.code !== "__none__"}>{r.label}</Chip>
                      <div className={`text-2xl font-bold tabular-nums mt-2 ${pctClass(pct)}`}>
                        {pct === null ? "—" : `${pct}%`}
                      </div>
                      <div className="text-[11px] text-txt-light">
                        {r.running} of {r.total} working
                        {r.long_down > 0 && ` · ${r.long_down} long B/D`}
                      </div>
                    </button>
                  );
                })}
              </div>
            </Card>
          )}

          {/* ── narrow it down ────────────────────────────────────────── */}
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative flex-1 min-w-[12rem]">
              <Search className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 text-txt-light" />
              <input value={find} onChange={(e) => setFind(e.target.value)}
                     placeholder="Machine, type, fault, vendor…"
                     className={inputClass + " pl-9"} />
            </div>
            {/* WHAT IS NARROWING THIS LIST, BESIDE THE LIST. The category and
                label cards are a screen-height above the tables; with the page
                scrolled down, a filter set up there is invisible and a short
                list just reads as a short fleet. */}
            {cls && (
              <button onClick={() => setCls(null)}
                title="Stop filtering by category"
                className="inline-flex items-center gap-1.5 rounded-full border
                           border-indigo/40 bg-indigo/10 px-3 py-1 text-[12px]
                           font-medium text-indigo hover:bg-indigo/20">
                <Layers className="w-3.5 h-3.5" /> {cls}
                <X className="w-3.5 h-3.5 opacity-70" />
              </button>
            )}
            {lbl && (
              <button onClick={() => setLbl(null)}
                title="Stop filtering by label"
                className="inline-flex items-center gap-1.5 rounded-full border
                           border-violet/40 bg-violet/10 px-3 py-1 text-[12px]
                           font-medium text-violet hover:bg-violet/20">
                <Tags className="w-3.5 h-3.5" />
                {lbl === UNLABELLED
                  ? "Unlabelled"
                  : board.labels.find((r) => r.code === lbl)?.label ?? lbl}
                <X className="w-3.5 h-3.5 opacity-70" />
              </button>
            )}
            {system && (
              <button onClick={() => setSystem(null)}
                title="Stop filtering by system"
                className="inline-flex items-center gap-1.5 rounded-full border
                           border-rose/40 bg-rose/10 px-3 py-1 text-[12px]
                           font-medium text-danger hover:bg-rose/20">
                <TrendingDown className="w-3.5 h-3.5" /> {system}
                <X className="w-3.5 h-3.5 opacity-70" />
              </button>
            )}
            {([["all", "Everything"], ["ready", "Ready"], ["down", "Not working"],
               ["long", "Long B/D"], ["hired", "Hired"]] as [Only, string][]
             ).map(([id, label]) => (
              <button key={id} onClick={() => setOnly(id)}
                      className={filterSelectClass(only === id)}>
                {label} · {countOf(scoped, id)}
              </button>
            ))}
          </div>

          {/* ── the six lists ─────────────────────────────────────────────
              PAIRED, AND EACH CARD ITS OWN HEIGHT. Two tables of very
              different lengths in one grid row used to stretch the short one
              to match the tall one, so Hired Equipment's three machines sat
              in a card with four hundred pixels of white under them. The grid
              now starts each card at the top and lets it end where its
              content ends, and a long list scrolls inside the card rather
              than setting the height of everything beside it. */}
          <div className="grid xl:grid-cols-2 gap-4 items-start">
            {BLOCKS.map((b) => {
              const rows = shown.filter((m) => inBand(m, b.key));
              const all = board.machines.filter((m) => inBand(m, b.key));
              if (all.length === 0) return null;
              if (rows.length === 0 && narrowed) return null;
              return (
                <Card key={b.key}>
                  <CardHeader
                    title={b.label}
                    subtitle={rows.length === all.length
                      ? `${all.length} machine${all.length === 1 ? "" : "s"}`
                      : `${rows.length} shown of ${all.length}`}
                    icon={b.icon}
                    tone={all.some((m) => m.declaration === "LONG_BD") ? "rose"
                        : all.some((m) => isDown(m.declaration)) ? "gold" : "emerald"}
                  />
                  <MachineTable rows={rows} empty={all.length === 0
                    ? "None in service." : "Nothing matches."} />
                </Card>
              );
            })}
          </div>

          {/* ── what is stopping it ──────────────────────────────────────
              BELOW THE TABLES, where the mine asked for it: the lists are
              what a shift is planned from, and the diagnosis is what is read
              after seeing which machines are missing. It still filters those
              tables -- clicking a system scrolls nothing, so the pill above
              them is what shows the list has narrowed. */}
          {board.systems.length > 0 && (
            <Card>
              <CardHeader
                title="What is stopping the fleet"
                subtitle="Every breakdown reason on the sheet, rolled up to the system at fault. Counted per machine, so a tipper with four things wrong with its air conditioning is one air-conditioning problem. Click a bar to see those machines."
                subtitleOnIcon icon={TrendingDown} tone="rose"
                actions={system ? (
                  <Button variant="secondary" onClick={() => setSystem(null)}>
                    <X className="w-3.5 h-3.5" /> All systems
                  </Button>
                ) : undefined}
              />
              <div className="p-4 space-y-1.5">
                {board.systems.map((row) => (
                  <Bar key={row.system} row={row}
                       max={board.systems[0].count}
                       on={system === row.system}
                       onClick={() => setSystem(system === row.system ? null : row.system)} />
                ))}
              </div>
              {board.causes.length > 0 && (
                <div className="px-5 py-3 border-t border-border-light bg-bg-light">
                  <div className="text-[11px] font-bold uppercase tracking-wider
                                  text-txt-light mb-2">
                    The exact words, commonest first
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {board.causes.map((c) => (
                      <span key={c.fault}
                        title={c.machines.join(", ")}
                        className="inline-flex items-center gap-1.5 rounded-full border
                                   border-border bg-bg-base px-2.5 py-1 text-[11.5px]">
                        <span className="text-txt-secondary">{c.fault}</span>
                        <span className="font-bold tabular-nums text-danger">
                          ×{c.count}
                        </span>
                      </span>
                    ))}
                  </div>
                  <p className="text-[11px] text-txt-light mt-2">
                    Free text written by the supervisor, grouped by what was typed —
                    so &ldquo;low rpm&rdquo; and &ldquo;RPM low&rdquo; would not meet.
                    It surfaces the obvious repeats, which is what nobody currently sees.
                  </p>
                </div>
              )}
            </Card>
          )}

          {/* ── how far back this can honestly be read ────────────────── */}
          <Card>
            <div className="px-5 py-3 text-[11.5px] text-txt-muted">
              {board.history.days <= 1 ? (
                <>
                  <span className="font-semibold text-txt-secondary">
                    No trend yet.
                  </span>{" "}
                  Declarations began on {board.history.first ?? "—"}, so there is
                  {" "}{board.history.days} day of history. A line drawn through one
                  day is a dot, so this board shows today and will grow a trend as
                  the days accumulate.
                </>
              ) : (
                <>
                  {board.history.days} days of declarations,
                  {" "}{board.history.first} to {board.history.last}.
                </>
              )}
            </div>
          </Card>
        </>
      )}
    </div>
  );
}

/* ── small parts ──────────────────────────────────────────────────────── */

function band(pct: number | null): Tone {
  if (pct === null) return "slate";
  return pct >= 85 ? "emerald" : pct >= 70 ? "amber" : "rose";
}
/** The day as a person says it, not as the API carries it. */
function fmtDay(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  if (!y || !m || !d) return iso;
  return new Date(y, m - 1, d).toLocaleDateString("en-GB",
    { day: "numeric", month: "short", year: "numeric" });
}

function barClass(pct: number | null): string {
  if (pct === null) return "bg-bg-section";
  return pct >= 85 ? "bg-emerald" : pct >= 70 ? "bg-gold" : "bg-rose";
}

/** A figure that belongs under the headline rather than beside it. */
function Stat({ icon: Icon, tone, label, value, hint, divider }: {
  icon: React.ElementType; tone: Tone; label: string;
  value: React.ReactNode; hint: string; divider?: boolean;
}) {
  return (
    <div className={`flex items-start gap-3 px-5 py-3.5
                     ${divider ? "sm:border-l border-border-light" : ""}`}>
      <span className={`w-8 h-8 rounded-lg shrink-0 flex items-center justify-center
                        ${tone === "rose" ? "bg-rose/10 text-danger"
                        : tone === "amber" ? "bg-gold/10 text-warning"
                        : "bg-emerald/10 text-emerald"}`}>
        <Icon className="w-4 h-4" />
      </span>
      <div className="min-w-0">
        <div className="font-condensed text-[10.5px] font-bold uppercase
                        tracking-[.14em] text-txt-light">{label}</div>
        <div className={`text-xl font-bold tabular-nums leading-tight
                         ${tone === "rose" ? "text-danger"
                         : tone === "amber" ? "text-warning" : "text-emerald"}`}>
          {value}
        </div>
        <div className="text-[11.5px] text-txt-muted">{hint}</div>
      </div>
    </div>
  );
}

function pctClass(pct: number | null): string {
  if (pct === null) return "text-txt-light";
  return pct >= 85 ? "text-emerald" : pct >= 70 ? "text-warning" : "text-danger";
}

/** A percentage with the bar under it, because a number alone makes 61% and
 *  71% look alike at a glance and they are not alike. */
function Meter({ pct }: { pct: number | null }) {
  if (pct === null) return <span className="text-txt-light">—</span>;
  return (
    <span className="block">
      <span className={`text-2xl font-bold tabular-nums ${pctClass(pct)}`}>
        {Math.round(pct)}%
      </span>
      <span className="block h-1.5 rounded-full bg-bg-light mt-1.5 overflow-hidden">
        <span className={`block h-full rounded-full ${
          pct >= 85 ? "bg-emerald" : pct >= 70 ? "bg-gold" : "bg-rose"}`}
          style={{ width: `${Math.max(2, Math.min(100, pct))}%` }} />
      </span>
    </span>
  );
}

/** The machine list, used by a card on the page and by the ring's modal.
 *
 *  ONE COMPONENT, because the modal exists to show "the list of equipment
 *  with status that is shown in the tables below" -- if it were written
 *  twice, the day a column changed in one place the modal would quietly
 *  start telling a different story from the table it is meant to echo.
 *
 *  `cap` scrolls the body instead of letting a thirty-row list set the
 *  height of the card beside it. */
function MachineTable({ rows, empty, cap = "max-h-[26rem]" }: {
  rows: Machine[]; empty: string; cap?: string;
}) {
  return (
    <div className={`overflow-auto ${cap}`}>
      <table className="w-full text-sm">
        {/* The header stays put while the body scrolls -- a status column
            you cannot name is not a status column. */}
        <thead className="sticky top-0 z-10 bg-bg-light">
          <tr><Th>Machine</Th><Th>Status</Th><Th>What is wrong</Th></tr>
        </thead>
        <tbody>
          {rows.length === 0 && <EmptyRow colSpan={3}>{empty}</EmptyRow>}
          {rows.map((m) => (
            <tr key={m.asset_id} className="hover:bg-bg-light/60">
              <Td>
                <div className="font-medium flex items-center gap-1.5 flex-wrap">
                  {m.fleet_code}
                  {m.ev && (
                    <Chip tone="emerald" dot={false} className="text-[10px] px-1.5 py-0">
                      <Zap className="w-2.5 h-2.5" /> EV
                    </Chip>
                  )}
                </div>
                {m.nickname && m.nickname.trim() !== m.fleet_code && (
                  <div className="text-[11.5px] text-txt-secondary">{m.nickname}</div>
                )}
                <div className="text-[11px] text-txt-light">{m.type_name}</div>
                {m.labels.length > 0 && (
                  <div className="flex flex-wrap gap-1 mt-1">
                    {m.labels.map((t) => (
                      <Chip key={t.code} tone={t.tone} dot={false}
                            className="text-[10px] px-1.5 py-0">{t.label}</Chip>
                    ))}
                  </div>
                )}
              </Td>
              <Td>
                <Chip tone={said(m.declaration).tone}>{said(m.declaration).label}</Chip>
                {/* HOW LONG, NOT JUST THAT IT IS DOWN. A sheet retyped every
                    morning cannot show a machine has been broken five weeks. */}
                {m.down_days != null && m.down_days > 0 && (
                  <div className="text-[10.5px] text-txt-light mt-0.5">
                    {m.down_days} day{m.down_days === 1 ? "" : "s"}
                  </div>
                )}
              </Td>
              <Td title={m.reason}>
                {m.reason ? (
                  <span className="text-danger inline-flex items-start gap-1">
                    <AlertTriangle className="w-3.5 h-3.5 mt-px shrink-0" />
                    {m.reason}
                  </span>
                ) : m.vendor ? (
                  <span className="text-txt-muted">{m.vendor}</span>
                ) : (
                  <span className="text-txt-light">—</span>
                )}
                {m.carried_over && (
                  <div className="text-[10.5px] text-warning mt-0.5">
                    carried over · nobody has confirmed this today
                  </div>
                )}
              </Td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}


/** The list behind a ring. Closes on Escape, on the backdrop, and on the
 *  button; the body scrolls so thirty tippers do not run off the screen. */
function BandModal({ title, rows, onClose }: {
  title: string; rows: Machine[]; onClose: () => void;
}) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k);
    // The page behind must not scroll while this is open, or dismissing it
    // puts the reader somewhere they never navigated to.
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", k);
      document.body.style.overflow = prev;
    };
  }, [onClose]);

  const down = rows.filter((m) => isDown(m.declaration)).length;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4
                    bg-navy/40 backdrop-blur-[2px]"
         onClick={onClose} role="presentation">
      <div className="w-full max-w-3xl max-h-[85vh] flex flex-col overflow-hidden
                      rounded-2xl bg-bg-base shadow-2xl border border-border-light"
           onClick={(e) => e.stopPropagation()}
           role="dialog" aria-modal="true" aria-label={title}>
        <div className="flex items-start gap-3 px-5 py-4 border-b border-border-light">
          <div className="min-w-0">
            <h3 className="text-[15px] font-semibold text-txt-primary">{title}</h3>
            <p className="text-[12px] text-txt-muted mt-0.5">
              {rows.length - down} of {rows.length} working
              {down > 0 && <span className="text-danger"> · {down} down</span>}
            </p>
          </div>
          <button onClick={onClose} aria-label="Close"
            className="ml-auto shrink-0 w-8 h-8 rounded-lg flex items-center
                       justify-center text-txt-muted hover:bg-bg-light
                       hover:text-txt-primary transition-colors">
            <X className="w-4 h-4" />
          </button>
        </div>
        <MachineTable rows={rows} empty="None in service." cap="max-h-none" />
      </div>
    </div>
  );
}


function Ring({ g, onClick }: { g: Group; onClick: () => void }) {
  const pct = g.availability ?? 0;
  // The platform's own three, from globals.css -- not a fourth green chosen
  // here, which is how a screen ends up almost matching the rest of them.
  const col = pct >= 85 ? "var(--green)"
            : pct >= 70 ? "var(--gold)" : "var(--red)";
  /* STACKED, NOT SIDE BY SIDE. Six of these stand in one row, so the card
     has to be narrow; a donut with three lines of text beside it needs
     roughly twice the width and the row could only ever be two or three
     across. Stacking turns the width the text was taking into height the
     row has to spare, and it buys something besides the fit: the six
     percentages now sit at one height, so the weak fleet is found by
     looking along a line rather than reading six cards. */
  return (
    <button type="button" onClick={onClick}
      title={`${g.key}: see all ${g.total} machines and their status`}
      className="flex flex-col items-center text-center rounded-xl border
                 border-border-light bg-bg-base px-3 py-3.5 transition-all
                 hover:shadow-md hover:-translate-y-px hover:border-gold/60
                 focus:outline-none focus-visible:ring-2 focus-visible:ring-gold/40">
      <div className="relative w-[4.25rem] h-[4.25rem] shrink-0 rounded-full"
           style={{ background: `conic-gradient(${col} ${pct}%, #e4e9f1 0)` }}
           role="img"
           aria-label={`${g.key}: ${Math.round(pct)} per cent available`}>
        {/* ONE bg UTILITY, NOT TWO. A tint was added here beside bg-bg-base
            and the transparent one won, so the hole went see-through and the
            donut rendered as a pie. The hole must stay opaque. */}
        <div className="absolute inset-[7px] rounded-full bg-bg-base flex items-center
                        justify-center text-[13.5px] font-bold tabular-nums">
          {g.availability === null ? "—" : `${Math.round(pct)}%`}
        </div>
      </div>
      {/* The owner is the quieter half of the name: six cards whose first
          word alternates Owned, Hired turn the word into noise, while the
          fleet is what the eye is actually looking for. */}
      <div className="mt-2.5 leading-tight">
        <div className="text-[13px] font-semibold text-txt-primary">{g.owner}</div>
      </div>
      <div className="text-[12px] tabular-nums mt-1">
        <span className="font-semibold text-emerald">{g.running}</span>
        <span className="text-txt-light"> / {g.total} working</span>
      </div>
      <div className={`text-[11px] ${g.down ? "text-danger" : "text-txt-light"}`}>
        {g.down ? `${g.down} down` : "none down"}
        {g.long_down > 0 && ` · ${g.long_down} long`}
      </div>
    </button>
  );
}

/** One category, with its own availability on its face.
 *
 *  The ratio is on the chip rather than behind a click because "which
 *  categories are in trouble" is the question, and answering it by clicking
 *  thirteen chips in turn is not answering it. */
function ClassChip({ c, on, onClick }: {
  c: ClassBox; on: boolean; onClick: () => void;
}) {
  const pct = c.total ? Math.round((100 * c.running) / c.total) : null;
  return (
    <button type="button" onClick={onClick}
      title={`${c.name}: ${c.running} of ${c.total} working`}
      className={`text-left rounded-xl border px-3 py-2.5 transition-all
                  ${on ? "border-gold ring-2 ring-gold/20 bg-gold/5"
                       : "border-border-light bg-bg-base hover:shadow-md hover:-translate-y-px"}`}>
      <div className="flex items-baseline gap-1.5">
        <span className={`text-lg font-bold tabular-nums ${pctClass(pct)}`}>
          {c.running}
        </span>
        <span className="text-[11.5px] text-txt-light tabular-nums">/ {c.total}</span>
        <span className={`ml-auto text-[11.5px] font-semibold tabular-nums ${pctClass(pct)}`}>
          {pct === null ? "—" : `${pct}%`}
        </span>
      </div>
      <div className="text-[12.5px] font-medium text-txt-primary mt-0.5">{c.name}</div>
      <div className={`text-[10.5px] ${c.down ? "text-danger" : "text-emerald"}`}>
        {c.down ? `${c.down} down` : "all working"}
        {c.long_down > 0 && ` · ${c.long_down} long B/D`}
      </div>
    </button>
  );
}

function Bar({ row, max, on, onClick }: {
  row: SystemRow; max: number; on: boolean; onClick: () => void;
}) {
  const w = max ? Math.max(4, Math.round((100 * row.count) / max)) : 0;
  return (
    <button onClick={onClick} title={row.machines.join(", ")}
      className={`w-full text-left rounded-lg px-2.5 py-1.5 transition-colors
                  ${on ? "bg-gold/10 ring-1 ring-gold/30" : "hover:bg-bg-light"}`}>
      <div className="flex items-center justify-between gap-3 text-[12.5px]">
        <span className="font-medium text-txt-primary">{row.system}</span>
        <span className="tabular-nums text-txt-muted">
          {row.count}
          {row.long_down > 0 && (
            <span className="text-danger font-semibold"> · {row.long_down} long</span>
          )}
        </span>
      </div>
      <span className="block h-2 rounded-full bg-bg-light mt-1 overflow-hidden">
        <span className="block h-full rounded-full bg-rose" style={{ width: `${w}%` }} />
      </span>
    </button>
  );
}

