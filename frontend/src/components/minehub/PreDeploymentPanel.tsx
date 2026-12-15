"use client";

/**
 * The pre-deployment equipment status sheet.
 *
 * ── WHY ──────────────────────────────────────────────────────────────────────
 * The mine fills one of these in before every shift: every machine, is it
 * ready, is it broken, is it in for maintenance, and a line about why. It has
 * been a spreadsheet retyped from scratch each time.
 *
 * Retyping is not the expensive part. The expensive part is that a sheet typed
 * fresh every morning cannot show you that MAN-12's low RPM has been on it for
 * five weeks — every copy looks one day old. So nothing is ever obviously
 * overdue, and a breakdown that has quietly become permanent reads exactly
 * like one reported at breakfast.
 *
 * ── WHAT THIS CHANGES ────────────────────────────────────────────────────────
 * You type what CHANGED. Everything else is carried forward with the day count
 * attached, so "down 37 days" is on the screen without anybody tracking it.
 *
 * ── WHY IT IS NOT ITS OWN LIST ───────────────────────────────────────────────
 * A declaration here writes to the same availability record the handover and
 * the fleet board read. Marking a machine broken here marks it broken there,
 * within the same second. That is the point: the mine already had a sheet that
 * nobody else could see, and a second one would have been no better.
 */

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle, CalendarDays, CheckCircle2, Download, Info, Layers, Loader2,
  Search, Settings2, Tags, Truck, Wrench, X,
} from "lucide-react";

import api from "@/lib/api";
import { useAuth } from "@/contexts/useAuth";
import MachineDrawer from "./MachineDrawer";
import Dialog from "./Dialog";
import {
  inClass as inClassOf, LABEL_TOTAL, matches, UNLABELLED, wearsLabel,
} from "./preDeploymentFilter";
import {
  Alert, Button, Card, CardHeader, Chip, EmptyRow, filterSelectClass,
  inputClass, Td, Th, Tile, type Tone,
} from "./ui";

interface StageChoice {
  code: string; label: string; machines: number;
  on_sheet: boolean; retired: boolean;
}

// ── the four words the sheet uses ───────────────────────────────────────────
//
// These are the mine's own words, not the database's. "Running B/D" and "Long
// B/D" are what is written on the paper, and the difference between them is
// the single most useful thing on the sheet: one is coming back, one is not.
type Declaration = "READY" | "RUNNING_BD" | "LONG_BD" | "MAINTENANCE"
  | "LOCKED" | "RESTRICTED";

const SAYS: Record<Declaration, { label: string; tone: Tone; short: string }> = {
  READY:       { label: "Ready",       tone: "emerald", short: "OK" },
  RUNNING_BD:  { label: "Running B/D", tone: "amber",   short: "R-B/D" },
  LONG_BD:     { label: "Long B/D",    tone: "rose",    short: "L-B/D" },
  MAINTENANCE: { label: "Maintenance", tone: "sky",     short: "Maint" },
  // Not a choice: a machine mid-handover is held by somebody else, and the
  // sheet should say so rather than quietly calling it ready.
  LOCKED:      { label: "In handover", tone: "violet",  short: "HOTO" },
  RESTRICTED:  { label: "Restricted",  tone: "slate",   short: "Ltd" },
};

const CHOICES: Declaration[] = ["READY", "RUNNING_BD", "LONG_BD", "MAINTENANCE"];

interface Machine {
  asset_id: number;
  fleet_code: string;
  asset_ref: string | null;
  type_name: string | null;
  category: string | null;
  is_tipper: boolean;
  hired: boolean;
  declaration: Declaration;
  reason: string;
  since: string | null;
  down_days: number | null;
  declared_for: string | null;
  recorded_by: string | null;
  carried_over: boolean;
  // What the handover (or anything else) says. Deliberately NOT merged into
  // the declaration above: the sheet and the handover are two activities by
  // two people at two moments, and the gap between them is worth seeing.
  elsewhere: Declaration | null;
  elsewhere_reason: string;
  elsewhere_source: string | null;
  elsewhere_days: number | null;
  disagrees: boolean;
  // What the mine calls this machine. The same labels the Equipment Registry
  // applies, not a second vocabulary — add one there and it turns up here.
  labels: MachineLabel[];
}

interface MachineLabel { code: string; label: string; tone: Tone }

interface Box {
  owner: string; kind: string;
  total: number; running: number; down: number; long_down: number;
}

interface ClassBox {
  name: string; is_tipper: boolean;
  total: number; running: number; down: number; long_down: number;
  hired: number;
}

/** A row of the By label table. Two codes are not labels at all:
 *  `__none__` is the machines wearing none, `__total__` is the total row —
 *  which counts DISTINCT machines and so does not equal the column above it. */
interface LabelRow {
  code: string; label: string; tone: Tone;
  total: number; running: number; down: number; long_down: number;
  hired: number;
  double_counted?: number;
}

interface Sheet {
  day: string; shift: string | null;
  machines: Machine[]; summary: Box[];
  // Counted by equipment class, worst-affected first. Not derived in the
  // browser: the figures have to agree with the export and the summary, and
  // three places counting the same machines is three places to disagree.
  classes: ClassBox[];
  // Counted by label, including an Unlabelled row. Server-side for the same
  // reason the classes are: the screen, the export and the summary have to
  // agree, and three places counting the same machines is three places to
  // disagree.
  labels: LabelRow[];
  // Defined in Manage labels but on no machine in service. A footer, not
  // rows of zero — a table of empty rows reads as a broken table.
  unused_labels: string[];
  disagreements: number;
  excluded?: {
    total: number;
    stages: {
      code: string; label: string; machines: number;
      items: { fleet_code: string | null; nickname: string | null;
               type_name: string | null }[];
    }[];
  };
}

const SHIFTS = ["A", "B", "C", "GENERAL"];

/** The server's two non-label rows, named once so the table, the filter and
 *  the chip strip cannot drift apart on a magic string. */


function today(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(
    d.getDate()).padStart(2, "0")}`;
}

export default function PreDeploymentPanel() {
  // Declaring on the sheet changes what a machine IS, which the fleet board
  // and the handover both read — so it takes the same right as changing the
  // machine itself, not a weaker one invented for this screen.
  const can = useAuth((s) => s.can);
  const mayDeclare = can("platform.registry.manage");

  const [day, setDay] = useState(today());
  // EMPTY MEANS "WHICHEVER IS ON NOW". The sheet used to open on A whatever
  // the hour, so at half past ten at night a supervisor on C was filling in
  // A's sheet unless he spotted it. The browser does not work the shift out —
  // the mine's shift_calendar does, and the first response says which it was.
  const [shift, setShift] = useState("");
  const [sheet, setSheet] = useState<Sheet | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // The message AND whether it carried a clash with another record. A line
  // saying the handover still holds the machine over a critical brake defect
  // is not good news, and rendering it in the same green as "saved" is how a
  // warning gets read as a tick.
  const [said, setSaid] = useState<{ text: string; clash: boolean } | null>(null);
  const [find, setFind] = useState("");
  const [only, setOnly] = useState<"all" | "down" | "todo" | "clash">("all");
  // One equipment class, or all of them. Set by clicking a class card, which
  // is what makes those cards worth the space they take.
  const [cls, setCls] = useState<string | null>(null);
  // Which label is being looked at. Independent of the class filter on
  // purpose: "the Old tippers that are down" is three narrowings of the same
  // list, and each one has to survive the other two.
  const [lbl, setLbl] = useState<string | null>(null);
  const [saving, setSaving] = useState<number | null>(null);

  // Which machine's history is open beside the sheet. The row opens it; the
  // sheet behind it stays exactly where it was.
  const [looking, setLooking] = useState<number | null>(null);

  // THE MORNING IS MOSTLY ONE WORD REPEATED. Thirty machines are ready and the
  // same four are still broken, and declaring that one row at a time is thirty
  // clicks to record that nothing changed — which is how a sheet ends up
  // half-confirmed with nobody able to say which half.
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [bulking, setBulking] = useState(false);

  const load = useCallback(async () => {
    setBusy(true); setError(null);
    try {
      const r = await api.get("/minehub/predeployment",
                              { params: { day, shift } });
      setSheet(r.data);
      // Only on the first load, when nothing was asked for. Afterwards the
      // buttons are the user's choice and the server echoes it back.
      if (!shift && r.data?.shift) setShift(r.data.shift);
    } catch {
      setError("The sheet could not be loaded. It may just need another go.");
    } finally {
      setBusy(false);
    }
  }, [day, shift]);

  useEffect(() => { void load(); }, [load]);

  /* THE TABLE AND THE COUNTS ABOVE IT NARROW THE SAME WAY, FROM ONE PLACE.
     They did not. The rows were filtered here and the chip counts in a second
     memo below, and when the label filter was added to only one of them,
     clicking a label lit the row up, changed every count, and left the table
     underneath showing the whole fleet. Two filters over the same list is two
     filters to keep in step, and this is what it costs when they slip. */
  const machines = useMemo(
    () => (sheet?.machines ?? []).filter(
      (m) => matches(m, { only, cls, lbl, find })),
    [sheet, find, only, cls, lbl]);

  const tippers = machines.filter((m) => m.is_tipper);
  const rest = machines.filter((m) => !m.is_tipper);

  // ONLY WHAT IS ON SCREEN CAN BE ACTED ON. A selection made under one filter
  // and then hidden by another would otherwise be declared sight-unseen: tick
  // ten machines, narrow to the one that differs from the handover, press
  // Ready, and nine machines you are not looking at change too. Intersecting
  // with the visible rows makes the count drop in front of you instead.
  const chosen = useMemo(
    () => machines.filter((m) => picked.has(m.asset_id)),
    [machines, picked]);

  // A different day or shift is a different sheet, so yesterday's ticks do
  // not carry into it.
  useEffect(() => { setPicked(new Set()); }, [day, shift]);

  const toggle = useCallback((asset_id: number) => {
    setPicked((was) => {
      const next = new Set(was);
      if (next.has(asset_id)) next.delete(asset_id); else next.add(asset_id);
      return next;
    });
  }, []);

  const toggleMany = useCallback((ids: number[], on: boolean) => {
    setPicked((was) => {
      const next = new Set(was);
      for (const id of ids) { if (on) next.add(id); else next.delete(id); }
      return next;
    });
  }, []);

  async function declare(m: Machine, said: Declaration, reason: string,
                         when?: string) {
    setSaving(m.asset_id); setError(null);
    try {
      const r = await api.post("/minehub/predeployment/declare", {
        asset_id: m.asset_id, declaration: said, reason, day,
        started_at: when || undefined,
      });
      setSaid(r.data?.message
        ? { text: r.data.message, clash: Boolean(r.data.clash) }
        : null);
      await load();
    } catch (e) {
      const detail = (e as { response?: { data?: { detail?: string } } })
        ?.response?.data?.detail;
      setError(detail ?? "That could not be recorded.");
    } finally {
      setSaving(null);
    }
  }

  const [tuning, setTuning] = useState(false);
  const [showLeftOut, setShowLeftOut] = useState(false);

  async function declareMany(said: Declaration, reason: string, when?: string) {
    if (chosen.length === 0) return;
    setBulking(true); setError(null);
    try {
      const r = await api.post("/minehub/predeployment/declare-many", {
        asset_ids: chosen.map((m) => m.asset_id),
        declaration: said, reason, day,
        started_at: when || undefined,
      });
      setSaid(r.data?.message
        ? { text: r.data.message, clash: Boolean(r.data.clash) }
        : null);
      setPicked(new Set());
      await load();
    } catch (e) {
      const detail = (e as { response?: { data?: { detail?: string } } })
        ?.response?.data?.detail;
      setError(detail ?? "Those could not be recorded.");
    } finally {
      setBulking(false);
    }
  }

  // THE FILTER COUNTS HAVE TO AGREE WITH WHAT PRESSING THE FILTER SHOWS. The
  // class cards and these buttons narrow different things, so counting the
  // whole sheet here meant selecting Dozer and still reading "Everything · 78"
  // above three rows.
  // The chip counts narrow by class and label but NOT by the chips
  // themselves -- "Not working · 8" has to count the 8 within the current
  // class and label, or pressing it shows a number that was never true.
  const inClass = useMemo(
    () => (sheet?.machines ?? []).filter(
      (m) => inClassOf(m, cls) && wearsLabel(m, lbl)),
    [sheet, cls, lbl]);

  // Is anything at all narrowing the list right now?
  const narrowed = Boolean(cls) || Boolean(lbl) || only !== "all"
                || find.trim() !== "";

  const down = inClass.filter((m) => m.declaration !== "READY");
  const todo = inClass.filter((m) => m.carried_over);
  const clashes = inClass.filter((m) => m.disagrees);

  return (
    <div className="space-y-4">
      {/* ── which day, which shift ─────────────────────────────────────── */}
      <Card>
        {/* THE TOOLBAR SITS ON THE TITLE ROW, AND THE EXPLANATION BEHIND THE
            ICON. These were two stacked rows plus three lines of subtitle —
            about a hundred and forty pixels spent, every time anybody opened
            the screen, on a sentence worth reading once. Tucked on the icon
            the sentence is still a hover away, and the summary starts where
            the subtitle used to end.

            The toolbar went on its own row originally because it ran off the
            edge of a narrow pane. CardHeader's action slot wraps now, so it
            drops to a second line there instead of disappearing. */}
        <CardHeader
          title="Pre-deployment status"
          subtitle="What each machine is, before the shift starts. Click the name for its history, the status to change it — what nobody changes carries forward."
          subtitleOnIcon
          icon={CalendarDays}
          tone="gold"
          actions={
            <>
              <input
                type="date"
                value={day}
                onChange={(e) => setDay(e.target.value)}
                className={inputClass + " !w-[10.5rem] flex-none"}
                aria-label="Which day"
              />
              <div className="flex flex-wrap gap-1">
                {SHIFTS.map((s) => (
                  <button
                    key={s}
                    onClick={() => setShift(s)}
                    className={filterSelectClass(shift === s, true)}
                    aria-pressed={shift === s}
                    title={s === "GENERAL" ? "General shift" : `${s} shift`}
                  >
                    {s === "GENERAL" ? "Gen" : s}
                  </button>
                ))}
              </div>
              {/* A bare icon was there first and could not be found: small,
                  grey, unlabelled, wedged between the date and the shifts.
                  Next to Excel, in the same clothes, with the word on it. */}
              <Button variant="secondary" onClick={() => setTuning(true)}
                title="Choose which register stages this sheet asks about">
                <Settings2 className="w-3.5 h-3.5" /> Stages
              </Button>
              <Button
                variant="secondary"
                onClick={() => {
                  const q = new URLSearchParams({ day, shift }).toString();
                  window.open(`/api/minehub/predeployment/export?${q}`, "_blank");
                }}
              >
                <Download className="w-3.5 h-3.5" /> Excel
              </Button>
            </>
          }
        />

        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 p-4">
          {(sheet?.summary ?? []).map((b) => (
            <Tile
              key={`${b.owner}-${b.kind}`}
              label={`${b.owner} ${b.kind}`}
              value={`${b.running} / ${b.total}`}
              // SAY IT THE WAY THE ROWS SAY IT. This read "11 down, 1 long",
              // and "long" is a word that appears nowhere else on the screen
              // — the status on every row is "Long B/D". A count nobody can
              // name is a count nobody trusts.
              hint={b.down
                ? `${b.down} down${b.long_down ? `, ${b.long_down} long B/D` : ""}`
                : "all working"}
              tone={b.long_down ? "rose" : b.down ? "gold" : "emerald"}
            />
          ))}
        </div>

        {/* WHAT IS NOT IN THOSE BOXES, UNDER THOSE BOXES. A supervisor who
            knows the mine has 44 tippers and counts 33 has to go and find out
            where the other eleven went. Said here it is a sentence; the Stages
            button beside it is where the rule lives, so the next question has
            somewhere to go. */}
        {(sheet?.excluded?.total ?? 0) > 0 && (
          <div className="px-4 pb-3 -mt-1">
            <button
              type="button"
              onClick={() => setShowLeftOut((v) => !v)}
              className="text-[11px] text-txt-muted hover:text-txt-secondary
                         text-left"
            >
              <span className="tabular-nums font-medium">
                {sheet!.excluded!.total}
              </span>{" "}
              machine{sheet!.excluded!.total === 1 ? "" : "s"} not counted above —{" "}
              {sheet!.excluded!.stages
                .map((g) => `${g.machines} ${g.label}`)
                .join(", ")}
              <span className="text-txt-light">
                {" "}· {showLeftOut ? "hide" : "which ones?"}
              </span>
            </button>
            {showLeftOut && (
              <div className="mt-1.5 space-y-1">
                {sheet!.excluded!.stages.map((g) => (
                  <div key={g.code} className="text-[11px] flex gap-2">
                    <span className="text-txt-muted w-[7.5rem] shrink-0">
                      {g.label}
                    </span>
                    <span className="text-txt-secondary">
                      {g.items.map((x) => x.fleet_code || x.nickname || "—")
                        .join(", ")}
                    </span>
                  </div>
                ))}
                <p className="text-[10.5px] text-txt-light pt-0.5">
                  These stages are not on the sheet. Stages, above, is where
                  that is decided.
                </p>
              </div>
            )}
          </div>
        )}
      </Card>

      {/* ── by what the machines ARE ────────────────────────────────────── */}
      {(sheet?.classes?.length ?? 0) > 0 && (
        <Card>
          <CardHeader
            title="By class"
            subtitle="The same machines counted by what they are. One dozer down out of three is not one tipper down out of forty — the owned/hired boxes above cannot show that. Click a class to see only those."
            subtitleOnIcon
            icon={Layers}
            tone="indigo"
            actions={cls ? (
              <Button variant="secondary" onClick={() => setCls(null)}>
                <X className="w-3.5 h-3.5" /> All classes
              </Button>
            ) : undefined}
          />
          <div className="flex flex-wrap gap-2 p-4">
            {(sheet?.classes ?? []).map((c) => (
              <ClassCard
                key={c.name}
                box={c}
                on={cls === c.name}
                onClick={() => setCls(cls === c.name ? null : c.name)}
              />
            ))}
          </div>
        </Card>
      )}

      {/* ── by label ──────────────────────────────────────────────────── */}
      {(sheet?.labels?.length ?? 0) > 1 && (
        <LabelTable
          rows={sheet!.labels}
          unused={sheet?.unused_labels ?? []}
          on={lbl}
          onPick={(code) => setLbl(lbl === code ? null : code)}
        />
      )}

      {said && (
        <Alert tone={said.clash ? "warning" : "success"}>{said.text}</Alert>
      )}
      {error && <Alert tone="error">{error}</Alert>}

      {/* ── narrow it down ──────────────────────────────────────────────── */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative flex-1 min-w-[12rem]">
          <Search className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 text-txt-light" />
          <input
            value={find}
            onChange={(e) => setFind(e.target.value)}
            placeholder="Machine, type, reason…"
            className={inputClass + " pl-9"}
          />
        </div>
        {/* WHAT IS NARROWING THIS LIST, BESIDE THE LIST. The By class and By
            label cards sit a screen-height above the table; with the page
            scrolled to the rows, a filter set up there is invisible, and a
            short list reads as a short fleet. These say so where the rows
            are, and clear from here too. */}
        {cls && (
          <button onClick={() => setCls(null)}
            title="Stop filtering by class"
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
              : (sheet?.labels ?? []).find((r) => r.code === lbl)?.label ?? lbl}
            <X className="w-3.5 h-3.5 opacity-70" />
          </button>
        )}
        <button onClick={() => setOnly("all")} className={filterSelectClass(only === "all")}>
          Everything · {inClass.length}
        </button>
        <button onClick={() => setOnly("down")} className={filterSelectClass(only === "down")}>
          Not working · {down.length}
        </button>
        <button onClick={() => setOnly("todo")} className={filterSelectClass(only === "todo")}>
          Not checked today · {todo.length}
        </button>
        {/* The morning's real question: where does this sheet and the
            handover describe the same machine differently? */}
        <button
          onClick={() => setOnly("clash")}
          className={filterSelectClass(only === "clash")}
          title="Machines this sheet and the handover describe differently"
        >
          Differs from handover · {clashes.length}
        </button>
      </div>

      {/* ONLY THE FIRST READ BLANKS THE SCREEN. Every save reloads the sheet,
          and swapping ninety-seven rows for a spinner each time meant pressing
          Record on a batch left you looking at an empty page with a floating
          bar on it. A refresh keeps the rows you were reading and says it is
          refreshing above them. */}
      {busy && !sheet && (
        <div className="flex items-center gap-2 text-sm text-txt-muted py-8 justify-center">
          <Loader2 className="w-4 h-4 animate-spin" /> Reading the sheet…
        </div>
      )}
      {busy && sheet && (
        <div className="flex items-center gap-2 text-[11.5px] text-txt-light">
          <Loader2 className="w-3 h-3 animate-spin" /> bringing the sheet up to date…
        </div>
      )}

      {sheet && (
        <div className="grid grid-cols-1 2xl:grid-cols-2 gap-4">
          {/* AN EMPTY GROUP IS ONLY WORTH SHOWING WHEN NOTHING IS NARROWING.
              Pick the Dozer card and a class that cannot contain a tipper has
              still reserved half the width for "Tippers · 0 — Nothing here",
              which is not an answer to anything. With no filter on, an empty
              side means the estate really has none, and that is worth saying
              once. */}
          {(tippers.length > 0 || !narrowed) && (
          <Group
            title="Tippers"
            icon={Truck}
            machines={tippers}
            onDeclare={declare}
            onLook={setLooking}
            saving={saving}
            mayDeclare={mayDeclare}
            picked={picked}
            onPick={toggle}
            onPickMany={toggleMany}
          />
          )}
          {(rest.length > 0 || !narrowed) && (
          <Group
            title="Machines"
            icon={Wrench}
            machines={rest}
            onDeclare={declare}
            onLook={setLooking}
            saving={saving}
            mayDeclare={mayDeclare}
            picked={picked}
            onPick={toggle}
            onPickMany={toggleMany}
          />
          )}
        </div>
      )}

      {/* ── what to do with the ones you ticked ─────────────────────────── */}
      {mayDeclare && chosen.length > 0 && (
        <Chosen
          machines={chosen}
          busy={bulking}
          onDeclare={declareMany}
          onClear={() => setPicked(new Set())}
        />
      )}

      <MachineDrawer assetId={looking} onClose={() => setLooking(null)} />

      {tuning && (
        <StageSheetDialog
          onClose={() => setTuning(false)}
          onSaved={(msg) => {
            setTuning(false);
            setSaid({ text: msg, clash: false });
            void load();
          }} />
      )}
    </div>
  );
}

/* ── one class, as a card you can press ───────────────────────────────────── */

/* ── the fleet, counted by what the mine calls it ──────────────────────────
 *
 *  A TABLE, NOT CARDS. The class cards work because there are thirteen of
 *  them and you scan for red; labels are few, each row carries six figures,
 *  and the point is comparing one row against another. "New 95% available,
 *  Old 61%" is a replacement case, and until this table existed it needed a
 *  spreadsheet to make.
 *
 *  THE ROWS DO NOT ADD UP TO THE FLEET, AND THEY SHOULD NOT. A machine may
 *  carry several labels — New AND fitted with an Eddy pump are both true — so
 *  it is counted under each. Rather than hide that, the total row counts
 *  distinct machines and a line underneath says how many are doubled. Summing
 *  the column would print 79 machines out of 78 and lose the table its
 *  credibility on the first morning anybody checked it.
 */
function LabelTable({ rows, unused, on, onPick }: {
  rows: LabelRow[];
  unused: string[];
  on: string | null;
  onPick: (code: string) => void;
}) {
  const total = rows.find((r) => r.code === LABEL_TOTAL);
  const body = rows.filter((r) => r.code !== LABEL_TOTAL);
  const doubled = total?.double_counted ?? 0;

  const pct = (r: LabelRow) =>
    r.total ? Math.round((100 * r.running) / r.total) : null;

  return (
    <Card>
      <CardHeader
        title="By label"
        subtitle="The same machines counted by what the mine calls them. Labels come from the Equipment Registry — add one there and it appears here. Click a row to see only those machines."
        subtitleOnIcon
        icon={Tags}
        tone="violet"
        actions={on ? (
          <Button variant="secondary" onClick={() => onPick(on)}>
            <X className="w-3.5 h-3.5" /> All labels
          </Button>
        ) : undefined}
      />
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr>
              <Th>Label</Th>
              <Th className="text-right">Machines</Th>
              <Th className="text-right">Working</Th>
              <Th className="text-right">Not working</Th>
              <Th className="text-right">Long B/D</Th>
              <Th className="text-right">Hired</Th>
              <Th className="text-right">Available</Th>
            </tr>
          </thead>
          <tbody>
            {body.map((r) => {
              const p = pct(r);
              const active = on === r.code;
              return (
                <tr
                  key={r.code}
                  onClick={() => onPick(r.code)}
                  title={`Show only the ${r.label.toLowerCase()} machines`}
                  className={`cursor-pointer transition-colors
                    ${active ? "bg-gold/10" : "hover:bg-bg-light/60"}`}
                >
                  <Td>
                    <div className="flex items-center gap-2">
                      <Chip tone={r.tone} dot={r.code !== UNLABELLED}>
                        {r.label}
                      </Chip>
                      {active && (
                        <span className="text-[10.5px] text-gold font-semibold">
                          showing
                        </span>
                      )}
                    </div>
                  </Td>
                  <Td className="text-right tabular-nums font-medium">{r.total}</Td>
                  <Td className="text-right tabular-nums text-emerald">{r.running}</Td>
                  <Td className={`text-right tabular-nums ${r.down ? "text-danger font-medium" : "text-txt-light"}`}>
                    {r.down || "—"}
                  </Td>
                  {/* Counted apart because it is the figure that changes a
                      plan: a long breakdown is not coming back this week. */}
                  <Td className={`text-right tabular-nums ${r.long_down ? "text-danger font-semibold" : "text-txt-light"}`}>
                    {r.long_down || "—"}
                  </Td>
                  <Td className="text-right tabular-nums text-txt-muted">
                    {r.hired || "—"}
                  </Td>
                  <Td className="text-right tabular-nums font-semibold">
                    {p === null ? "—" : (
                      <span className={p >= 85 ? "text-emerald"
                                     : p >= 70 ? "text-warning" : "text-danger"}>
                        {p}%
                      </span>
                    )}
                  </Td>
                </tr>
              );
            })}

            {total && (
              <tr className="border-t-2 border-border bg-bg-light/70 font-semibold">
                <Td>{total.label}</Td>
                <Td className="text-right tabular-nums">{total.total}</Td>
                <Td className="text-right tabular-nums text-emerald">{total.running}</Td>
                <Td className="text-right tabular-nums text-danger">{total.down}</Td>
                <Td className="text-right tabular-nums text-danger">{total.long_down}</Td>
                <Td className="text-right tabular-nums text-txt-muted">{total.hired}</Td>
                <Td className="text-right tabular-nums">
                  {pct(total) === null ? "—" : `${pct(total)}%`}
                </Td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {/* WHY THE COLUMN DOES NOT ADD UP, NEXT TO THE COLUMN. Left unsaid, the
          first person to sum it finds a machine that is not there and stops
          trusting the rest of the screen. */}
      {(doubled > 0 || unused.length > 0) && (
        <div className="px-5 py-2.5 border-t border-border-light bg-bg-light
                        text-[11.5px] text-txt-muted space-y-1">
          {doubled > 0 && (
            <div>
              {doubled === 1
                ? "1 machine carries more than one label and is counted on each row"
                : `${doubled} machines carry more than one label and are counted on each row`}
              , so the rows above total more than the fleet. The total counts each
              machine once.
            </div>
          )}
          {unused.length > 0 && (
            <div>
              Defined but on no machine in service:{" "}
              <span className="text-txt-secondary">{unused.join(", ")}</span>.
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

function ClassCard({ box, on, onClick }: {
  box: ClassBox; on: boolean; onClick: () => void;
}) {
  // Colour says only one thing: is anything in this class not working. A
  // class with a long breakdown in it is a different problem from one with a
  // machine in for a service, so those two do not share a colour.
  const tone: Tone = box.long_down ? "rose" : box.down ? "gold" : "emerald";
  const t = {
    rose:    "border-rose-ring bg-rose-bg text-rose",
    gold:    "border-gold/25 bg-gold/10 text-gold-dark",
    emerald: "border-emerald-ring bg-emerald-bg text-emerald",
  }[tone as "rose" | "gold" | "emerald"];

  return (
    <button
      onClick={onClick}
      aria-pressed={on}
      title={box.hired ? `${box.hired} of them hired` : undefined}
      className={`text-left rounded-xl border px-3 py-2 min-w-[8.5rem]
                  transition-all hover:shadow-sm
                  ${on ? "ring-2 ring-gold ring-offset-1" : ""} ${t}`}
    >
      <div className="flex items-baseline gap-1.5">
        <span className="text-[17px] font-semibold tabular-nums leading-none">
          {box.running}
        </span>
        <span className="text-[11px] opacity-70 tabular-nums">
          / {box.total}
        </span>
      </div>
      <div className="text-[11.5px] font-medium text-txt-primary mt-1 truncate">
        {box.name}
      </div>
      <div className="text-[10px] opacity-80">
        {box.down
          ? `${box.down} down${box.long_down ? ` · ${box.long_down} long B/D` : ""}`
          : "all working"}
      </div>
    </button>
  );
}

/* ── the bar that appears once anything is ticked ─────────────────────────── */

/** Now, in the shape a datetime-local input accepts, in local time.
 *  toISOString would hand it UTC, which on this estate is 5h30 adrift -- the
 *  max would sit in tomorrow morning and the field would accept a time that
 *  has not happened. */
function localNow(): string {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 16);
}

/** How long the machine will have been down, said back while it is typed, so
 *  a mistyped date is caught by reading rather than by arithmetic. */
function downFor(when: string): string {
  const mins = Math.round((Date.now() - new Date(when).getTime()) / 60000);
  if (!Number.isFinite(mins)) return "";
  if (mins < 0) return "that is in the future";
  if (mins < 60) return `down ${mins} min`;
  const h = Math.floor(mins / 60), m = mins % 60;
  if (h < 24) return `down ${h}h${m ? ` ${m}m` : ""}`;
  return `down ${Math.floor(h / 24)}d ${h % 24}h`;
}

function Chosen({ machines, busy, onDeclare, onClear }: {
  machines: Machine[];
  busy: boolean;
  onDeclare: (said: Declaration, reason: string, when?: string) => void;
  onClear: () => void;
}) {
  const [said, setSaid] = useState<Declaration | null>(null);
  const [reason, setReason] = useState("");
  const [when, setWhen] = useState("");
  const needsReason = said === "RUNNING_BD" || said === "LONG_BD";

  // The same reason goes on every machine in the batch, which is right for
  // "all four tippers are down on the same hydraulic line" and wrong for four
  // unrelated faults. Saying so is cheaper than forbidding it.
  const many = machines.length > 1;

  return (
    <div className="sticky bottom-3 z-20">
      <div className="rounded-2xl border border-gold/40 bg-bg-base shadow-xl
                      px-4 py-3 space-y-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[13px] font-semibold text-navy">
            {machines.length} selected
          </span>
          <span className="text-[11px] text-txt-light truncate max-w-[18rem]">
            {machines.slice(0, 4).map((m) => m.fleet_code).join(", ")}
            {machines.length > 4 ? ` +${machines.length - 4} more` : ""}
          </span>
          <button
            onClick={onClear}
            className="ml-auto text-[11.5px] text-txt-muted hover:text-navy
                       flex items-center gap-1"
          >
            <X className="w-3 h-3" /> Clear
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {CHOICES.map((c) => (
            <button
              key={c}
              onClick={() => setSaid(c)}
              className={filterSelectClass(said === c)}
            >
              {SAYS[c].label}
            </button>
          ))}
        </div>

        {needsReason && (
          <>
            <input
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder={many
                ? "What is wrong with them? This line goes on all of them."
                : "What is wrong with it? The workshop reads this."}
              className={inputClass}
              autoFocus
            />
            {/* One moment for the whole selection. The four machines a failed
                conveyor stopped all stopped together, and typing the time four
                times is how they end up four minutes apart. */}
            <label className="flex flex-wrap items-center gap-2
                              text-[11px] text-txt-muted">
              <span className="shrink-0">Stopped at</span>
              <input
                type="datetime-local"
                value={when}
                max={localNow()}
                onChange={(e) => setWhen(e.target.value)}
                className={inputClass + " !w-[14rem] flex-none"}
              />
              <span className="text-txt-light">
                {when
                  ? downFor(when) + (many ? `, all ${machines.length}` : "")
                  : "leave it to record now"}
              </span>
            </label>
            {many && (
              <p className="text-[10.5px] text-txt-light flex items-start gap-1">
                <Info className="w-3 h-3 mt-[1px] shrink-0" />
                One reason for all {machines.length}. If the faults are
                different, record them one at a time.
              </p>
            )}
          </>
        )}

        <div className="flex items-center gap-2">
          <Button
            variant="primary"
            onClick={() => { if (said) onDeclare(said, reason, when); }}
            disabled={busy || !said || (needsReason && !reason.trim())}
          >
            {busy
              ? <><Loader2 className="w-3.5 h-3.5 animate-spin" /> Recording…</>
              : <><CheckCircle2 className="w-3.5 h-3.5" />
                  Record {machines.length}
                  {said ? ` as ${SAYS[said].label}` : ""}</>}
          </Button>
          {!said && (
            <span className="text-[11px] text-txt-light">
              pick a status above
            </span>
          )}
        </div>
      </div>
    </div>
  );
}

function Group({ title, icon: Icon, machines, onDeclare, onLook, saving,
                 mayDeclare, picked, onPick, onPickMany }: {
  title: string;
  icon: React.ElementType;
  machines: Machine[];
  onDeclare: (m: Machine, said: Declaration, reason: string,
               when?: string) => void;
  onLook: (asset_id: number) => void;
  saving: number | null;
  mayDeclare: boolean;
  picked: Set<number>;
  onPick: (asset_id: number) => void;
  onPickMany: (ids: number[], on: boolean) => void;
}) {
  const down = machines.filter((m) => m.declaration !== "READY").length;
  const clashes = machines.filter((m) => m.disagrees).length;
  const ids = machines.map((m) => m.asset_id);
  const mine = ids.filter((id) => picked.has(id)).length;
  const allMine = ids.length > 0 && mine === ids.length;

  // "all working" counts only what THIS sheet says, so a group holding one
  // machine the workshop has locked was headed "all working" — on the very
  // filter whose job is to show that it isn't. The disagreement is part of
  // the group's state, so it belongs in the group's line.
  const note = [
    down ? `${down} not working` : "",
    clashes ? `${clashes} differ${clashes === 1 ? "s" : ""} from the handover` : "",
  ].filter(Boolean).join(" · ") || "all working";

  return (
    <Card>
      <CardHeader
        title={`${title} · ${machines.length}`}
        subtitle={note}
        icon={Icon}
        tone={clashes ? "rose" : down ? "gold" : "emerald"}
      />
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr>
              {mayDeclare && (
                <Th className="w-9">
                  <input
                    type="checkbox"
                    checked={allMine}
                    // Partly ticked is its own answer: it says the group holds
                    // more than you have chosen, which a bare empty box does
                    // not.
                    ref={(el) => {
                      if (el) el.indeterminate = mine > 0 && !allMine;
                    }}
                    onChange={() => onPickMany(ids, !allMine)}
                    aria-label={`Select all ${title.toLowerCase()}`}
                    className="w-3.5 h-3.5 accent-gold cursor-pointer align-middle"
                  />
                </Th>
              )}
              <Th>Machine</Th>
              <Th>Status</Th>
              <Th>What is wrong</Th>
              <Th className="text-right">Down for</Th>
            </tr>
          </thead>
          <tbody>
            {machines.length === 0 && (
              <EmptyRow colSpan={mayDeclare ? 5 : 4}>Nothing here.</EmptyRow>
            )}
            {machines.map((m) => (
              <Row
                key={m.asset_id}
                m={m}
                onDeclare={onDeclare}
                onLook={onLook}
                saving={saving === m.asset_id}
                mayDeclare={mayDeclare}
                picked={picked.has(m.asset_id)}
                onPick={onPick}
              />
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function Row({ m, onDeclare, onLook, saving, mayDeclare, picked, onPick }: {
  m: Machine;
  onDeclare: (m: Machine, said: Declaration, reason: string,
              when?: string) => void;
  onLook: (asset_id: number) => void;
  saving: boolean;
  mayDeclare: boolean;
  picked: boolean;
  onPick: (asset_id: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const [chose, setChose] = useState<Declaration>(m.declaration);
  const [reason, setReason] = useState(m.reason);
  const [when, setWhen] = useState("");

  // The row's own copy only lives while the editor is open; once the save
  // lands the sheet reloads and the prop is the truth again.
  useEffect(() => {
    if (!open) { setChose(m.declaration); setReason(m.reason); }
  }, [m.declaration, m.reason, open]);

  const says = SAYS[m.declaration] ?? SAYS.READY;
  const needsReason = chose === "RUNNING_BD" || chose === "LONG_BD";

  return (
    <>
      <tr className={picked ? "bg-gold/[0.07]"
        : m.carried_over ? "bg-warning/[0.04]" : undefined}>
        {mayDeclare && (
          <Td>
            <input
              type="checkbox"
              checked={picked}
              onChange={() => onPick(m.asset_id)}
              aria-label={`Select ${m.fleet_code}`}
              className="w-3.5 h-3.5 accent-gold cursor-pointer align-middle"
            />
          </Td>
        )}
        <Td>
          {/* THE NAME OPENS THE MACHINE, NOT A FORM. It used to open the
              status editor, which meant the one thing on the row that reads
              like a link to the machine was the one thing that changed it —
              and there was nowhere at all to simply look at a machine. */}
          <button
            onClick={() => onLook(m.asset_id)}
            className="font-medium hover:underline text-left"
            title="Open this machine's history"
          >
            {m.fleet_code}
          </button>
          <div className="text-[11px] text-txt-light">{m.type_name}</div>
          {/* WHY THIS ROW IS IN THIS LIST. Filtered to Old, the labels are
              what let somebody spot the machine that is labelled wrongly —
              which is the commonest fault in a tagged fleet and invisible
              without them. */}
          {(m.labels?.length ?? 0) > 0 && (
            <div className="flex flex-wrap gap-1 mt-1">
              {m.labels.map((t) => (
                <Chip key={t.code} tone={t.tone} dot={false}
                      className="text-[10px] px-1.5 py-0">
                  {t.label}
                </Chip>
              ))}
            </div>
          )}
        </Td>
        <Td>
          <div className="flex items-center gap-1.5">
            {/* And the status is what changes the status. */}
            {mayDeclare ? (
              <button
                onClick={() => setOpen((v) => !v)}
                title="Change this"
                className="rounded-full focus:outline-none focus-visible:ring-2
                           focus-visible:ring-gold/40"
              >
                <Chip tone={says.tone}
                      className="cursor-pointer hover:brightness-95">
                  {says.label}
                </Chip>
              </button>
            ) : (
              <Chip tone={says.tone}>{says.label}</Chip>
            )}
            {m.hired && <Chip tone="sky" dot={false}>hired</Chip>}
          </div>
        </Td>
        <Td title={m.reason}>
          <span className="text-txt-muted">{m.reason || "—"}</span>
          {m.carried_over && (
            <div className="text-[10.5px] text-warning mt-0.5">
              carried over · nobody has confirmed this today
            </div>
          )}
          {m.disagrees && m.elsewhere && (
            <div className="text-[10.5px] text-danger mt-0.5 flex items-start gap-1">
              <AlertTriangle className="w-3 h-3 mt-[1px] shrink-0" />
              <span>
                the handover has this as{" "}
                <strong>{SAYS[m.elsewhere]?.label ?? m.elsewhere}</strong>
                {m.elsewhere_reason ? ` — ${m.elsewhere_reason}` : ""}
              </span>
            </div>
          )}
        </Td>
        <Td className="text-right tabular-nums">
          {m.declaration === "READY" ? "—"
            : m.down_days === null ? "—"
            : m.down_days === 0 ? <span className="text-txt-muted">today</span>
            : (
              <span className={m.down_days >= 14 ? "text-danger font-medium" : ""}>
                {m.down_days}d
              </span>
            )}
        </Td>
      </tr>

      {open && (
        <tr>
          <td colSpan={mayDeclare ? 5 : 4}
              className="bg-surface-sunken px-4 py-3">
            <div className="flex flex-wrap items-center gap-2 mb-2">
              {CHOICES.map((c) => (
                <button
                  key={c}
                  onClick={() => setChose(c)}
                  className={filterSelectClass(chose === c)}
                >
                  {SAYS[c].label}
                </button>
              ))}
            </div>
            {needsReason && (
              <>
                <input
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  placeholder="What is wrong with it? The workshop reads this."
                  className={inputClass + " mb-2"}
                  autoFocus
                />
                {/* When it stopped, not when the sheet was filled in. A tipper
                    that went down at 06:30 and is recorded at 11:00 used to be
                    stamped 11:00, and "Down for" lost the difference -- which
                    is largest exactly when the morning is busiest. */}
                <label className="flex flex-wrap items-center gap-2 mb-2
                                  text-[11px] text-txt-muted">
                  <span className="shrink-0">Stopped at</span>
                  <input
                    type="datetime-local"
                    value={when}
                    max={localNow()}
                    onChange={(e) => setWhen(e.target.value)}
                    className={inputClass + " !w-[14rem] flex-none"}
                  />
                  <span className="text-txt-light">
                    {when ? downFor(when) : "leave it to record now"}
                  </span>
                </label>
              </>
            )}
            <div className="flex items-center gap-2">
              <Button
                variant="primary"
                onClick={() => { onDeclare(m, chose, reason, when); setOpen(false); }}
                disabled={saving || (needsReason && !reason.trim())}
              >
                {saving
                  ? <><Loader2 className="w-3.5 h-3.5 animate-spin" /> Saving…</>
                  : <><CheckCircle2 className="w-3.5 h-3.5" /> Record it</>}
              </Button>
              <Button variant="secondary" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              {needsReason && !reason.trim() && (
                <span className="text-[11px] text-txt-light flex items-center gap-1">
                  <AlertTriangle className="w-3 h-3" />
                  a breakdown needs a reason
                </span>
              )}
            </div>
          </td>
        </tr>
      )}
    </>
  );
}


/* ── which stages this sheet carries ──────────────────────────────────────
   This lived in a Python tuple until December 2026. It was right, and the
   trap in it was that Standby and Idle both describe a machine that is fit
   and standing on site -- so the first time anybody used either word, the
   machine would quietly leave the sheet. */
function StageSheetDialog({ onClose, onSaved }: {
  onClose: () => void; onSaved: (msg: string) => void;
}) {
  const [rows, setRows] = useState<StageChoice[] | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    void (async () => {
      try {
        const r = await api.get("/minehub/predeployment/stages");
        const list: StageChoice[] = r.data?.stages ?? [];
        setRows(list);
        setPicked(new Set(list.filter((x) => x.on_sheet).map((x) => x.code)));
      } catch { setErr("The stage list could not be read."); }
    })();
  }, []);

  const counted = (rows ?? [])
    .filter((r) => picked.has(r.code))
    .reduce((n, r) => n + r.machines, 0);

  async function save() {
    setBusy(true); setErr(null);
    try {
      const r = await api.put("/minehub/predeployment/stages",
        { stages: [...picked] });
      onSaved(r.data?.message ?? "Saved.");
    } catch (e) {
      const detail = (e as { response?: { data?: { detail?: string } } })
        ?.response?.data?.detail;
      setErr(detail ?? "That could not be saved.");
      setBusy(false);
    }
  }

  return (
    <Dialog open bare width={560} title="Which machines this sheet asks about"
      confirmLabel="Save" busy={busy} onCancel={onClose} onConfirm={save}>
      <p className="text-xs text-txt-secondary">
        A machine in any other stage is not listed, and cannot be declared
        against.
      </p>
      {err && <div className="mt-2"><Alert tone="error">{err}</Alert></div>}
      {rows === null ? (
        <p className="py-6 text-center text-sm text-txt-muted">Reading…</p>
      ) : (
        <ul className="mt-2">
          {rows.map((r) => {
            const on = picked.has(r.code);
            return (
              <li key={r.code}>
                <label className={`flex items-center gap-2.5 rounded-md px-2 py-1
                    ${r.retired ? "opacity-55" : "hover:bg-surface-sunken cursor-pointer"}`}>
                  <input
                    type="checkbox"
                    checked={on}
                    disabled={r.retired}
                    onChange={() => setPicked((prev) => {
                      const next = new Set(prev);
                      if (next.has(r.code)) next.delete(r.code);
                      else next.add(r.code);
                      return next;
                    })}
                  />
                  <span className="flex-1 text-[13px] text-txt-primary">{r.label}</span>
                  <span className="text-[11px] text-txt-muted tabular-nums">
                    {r.machines} machine{r.machines === 1 ? "" : "s"}
                  </span>
                  {r.retired && (
                    <span className="text-[10.5px] text-txt-light w-[7rem] text-right">
                      not coming to work
                    </span>
                  )}
                </label>
              </li>
            );
          })}
        </ul>
      )}
      <p className="mt-3 text-[12px] text-txt-muted">
        The sheet would carry <b className="tabular-nums">{counted}</b>{" "}
        machine{counted === 1 ? "" : "s"}.
      
        <span className="block mt-1 text-[10.5px] text-txt-light">
          This is one of six things a stage decides. The rest — whether it
          counts in the fleet, whether it can be sent to work — are set in
          Equipment Registry, under Stages.
        </span></p>
    </Dialog>
  );
}
