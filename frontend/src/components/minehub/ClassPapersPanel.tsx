"use client";
/**
 * The class sheet — which papers each kind of machine must carry.
 *
 * ── WHY THERE IS A SHEET AT ALL ─────────────────────────────────────────────
 * Every cell on this grid already has an answer. Migration 151 derives one
 * from what two thirds of a class already holds, and that derivation does
 * real work: it is why fourteen tippers with no PUC appear on the gap list
 * and why no excavator appears there for having no road tax.
 *
 * But a count cannot settle the cases that matter. Three insured excavators
 * out of fourteen is below the line either way — it means eleven uninsured
 * machines or eleven unrecorded policies, and nothing in the data says
 * which. Those sat on the alerts screen as open questions with nowhere to be
 * answered. This is where they get answered.
 *
 * ── THREE STATES, AND THE THIRD IS THE IMPORTANT ONE ────────────────────────
 * Must carry, not needed, and NOT YET SAID. Twenty-four classes against ten
 * document types is 240 decisions, and a sheet that has to be filled in
 * before the screen works again is a sheet nobody starts. So the mine
 * declares what it is sure of, the derivation keeps covering the rest, and
 * every cell says plainly which of the two is speaking.
 *
 * ── THE SHEET SHOWS BOTH ANSWERS, NOT JUST THE WINNER ───────────────────────
 * When a declaration contradicts the machines — not needed, while most of
 * the class carries one — the cell keeps showing what the fleet does. A
 * screen that hides the disagreement is how a misclick becomes policy.
 *
 * ── THE WHOLE CATALOGUE, NOT THE FIVE IN USE ────────────────────────────────
 * Columns nobody holds a single document for are the ones most worth
 * declaring: declare it and every machine of that class shows as a gap the
 * same day, rather than the first one surfacing whenever somebody happens to
 * file one.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Check, ChevronDown, ChevronRight, ClipboardList, Loader2, Minus, Sparkles,
} from "lucide-react";
import api from "@/lib/api";
import { useAuth } from "@/contexts/useAuth";
import { Alert, Button, Card, CardHeader, Field, inputClass } from "./ui";

type Requirement = "REQUIRED" | "NOT_REQUIRED" | null;

interface Cell {
  /** The answer in force, whoever gave it. */
  expected: boolean;
  requirement: Requirement;
  source: "DECLARED" | "DERIVED";
  /** What the two-thirds rule says on its own, declaration set aside. */
  derived_expected: boolean;
  machines_holding: number;
  pct_holding: number;
  gaps: number;
  gaps_in_operation: number;
  reminder_days: number | null;
  note: string | null;
  declared_by: string | null;
  declared_at: string | null;
}

interface ClassRow {
  asset_type_id: number;
  name: string;
  category: string | null;
  machines: number;
  in_operation: number;
  cells: Record<string, Cell>;
}

interface Sheet {
  document_types: string[];
  classes: ClassRow[];
  progress: {
    cells: number; declared: number;
    classes_with_machines: number; classes: number;
  };
}

/** Column headings. The stored code is shouting and twice as wide. */
const SHORT: Record<string, string> = {
  INSURANCE: "Insurance", FITNESS: "Fitness", PUC: "PUC", ROAD_TAX: "Road tax",
  PERMIT: "Permit", NATIONAL_PERMIT: "National permit",
  STATUTORY_INSPECTION: "Statutory inspection", EXPLOSIVE_LICENCE: "Explosive licence",
  POLLUTION_NOC: "Pollution NOC", OTHER: "Other",
};
const label = (dt: string) => SHORT[dt] ?? dt.replace(/_/g, " ").toLowerCase();

/* Tailwind reads the source to decide which classes to ship, so every one of
   these is written out whole. A class assembled as `bg-${tone}-bg` is never
   generated and the cell renders with no colour at all — a miss that looks
   like a design choice rather than a bug. */
function look(c: Cell): { box: string; ink: string; mark: "yes" | "no" } {
  if (c.requirement === "REQUIRED")
    return { box: "border-emerald bg-emerald-bg", ink: "text-emerald", mark: "yes" };
  if (c.requirement === "NOT_REQUIRED")
    return { box: "border-slate bg-slate-bg", ink: "text-slate", mark: "no" };
  if (c.derived_expected)
    return { box: "border-emerald-ring border-dashed bg-bg-base", ink: "text-emerald", mark: "yes" };
  return { box: "border-border-light border-dashed bg-bg-base", ink: "text-txt-light", mark: "no" };
}

export default function ClassPapersPanel({ onChanged }: { onChanged?: () => void }) {
  const mayManage = useAuth((s) => s.can("platform.registry.manage"));

  const [sheet, setSheet] = useState<Sheet | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showEmpty, setShowEmpty] = useState(false);

  /** The cell being settled, and the answer being drafted for it. */
  const [sel, setSel] = useState<{ typeId: number; dt: string } | null>(null);
  const [draft, setDraft] = useState<Requirement>(null);
  const [note, setNote] = useState("");
  const [window_, setWindow] = useState("");

  /* The answer opens below a grid two dozen rows tall, so clicking a cell
     near the top did nothing a reader could see -- the cell took its ring
     eight hundred pixels above the thing that had just appeared. */
  const editorRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!sel || !editorRef.current) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    editorRef.current.scrollIntoView({
      block: "nearest", behavior: still ? "auto" : "smooth" });
  }, [sel]);

  const load = useCallback(async () => {
    setError(null);
    try {
      const { data } = await api.get("/minehub/class-papers");
      setSheet(data ?? null);
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setError(d ?? "Could not load the sheet.");
    } finally { setLoading(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const withMachines = useMemo(
    () => (sheet?.classes ?? []).filter((c) => c.machines > 0), [sheet]);
  const without = useMemo(
    () => (sheet?.classes ?? []).filter((c) => c.machines === 0), [sheet]);

  const selected = useMemo(() => {
    if (!sel || !sheet) return null;
    const cls = sheet.classes.find((c) => c.asset_type_id === sel.typeId);
    const cell = cls?.cells[sel.dt];
    return cls && cell ? { cls, cell, dt: sel.dt } : null;
  }, [sel, sheet]);

  const pick = (cls: ClassRow, dt: string) => {
    if (!mayManage) return;
    const cell = cls.cells[dt];
    setSel({ typeId: cls.asset_type_id, dt });
    setDraft(cell.requirement);
    setNote(cell.note ?? "");
    setWindow(cell.reminder_days ? String(cell.reminder_days) : "");
    setSaid(null);
    setError(null);
  };

  const save = async () => {
    if (!selected) return;
    setBusy(true); setError(null);
    try {
      const { data } = await api.put(
        `/minehub/class-papers/${selected.cls.asset_type_id}/${selected.dt}`,
        { requirement: draft, note: note.trim() || null,
          reminder_days: window_.trim() || null });
      setSaid(data?.message ?? "Recorded.");
      setSel(null);
      await load();
      onChanged?.();
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setError(d ?? "Could not record that.");
    } finally { setBusy(false); }
  };

  if (loading) {
    return <Card><div className="px-5 py-12 flex items-center justify-center gap-2
                                 text-[13px] text-txt-muted">
      <Loader2 className="w-4 h-4 animate-spin" /> Reading the register…
    </div></Card>;
  }
  if (!sheet) return <Alert tone="error">{error ?? "Nothing to show."}</Alert>;

  const cols = sheet.document_types;
  const { declared, cells } = sheet.progress;

  const row = (cls: ClassRow) => (
    <tr key={cls.asset_type_id} className="border-t border-border-light">
      <th scope="row" className="sticky left-0 z-10 bg-bg-base px-4 py-2 text-left align-middle
                                 border-r border-border-light">
        <div className="text-[12.5px] font-semibold text-navy whitespace-nowrap">{cls.name}</div>
        <div className="text-[10.5px] text-txt-light tabular-nums">
          {cls.machines ? `${cls.machines} machine${cls.machines === 1 ? "" : "s"}`
                        : "none registered yet"}
        </div>
      </th>
      {cols.map((dt) => {
        const cell = cls.cells[dt];
        const l = look(cell);
        const on = sel?.typeId === cls.asset_type_id && sel?.dt === dt;
        return (
          <td key={dt} className="px-1.5 py-1.5 text-center">
            <button
              type="button"
              disabled={!mayManage}
              onClick={() => pick(cls, dt)}
              title={`${cls.name} · ${label(dt)} — ` + (
                cell.source === "DECLARED"
                  ? `the mine says ${cell.requirement === "REQUIRED" ? "it must carry one" : "it does not need one"}`
                  : `nobody has said; ${cell.machines_holding} of ${cls.machines} carry one`)}
              className={`w-full min-w-[74px] rounded-lg border px-2 py-1.5 transition-all
                          ${l.box} ${on ? "ring-2 ring-gold" : ""}
                          ${mayManage ? "hover:shadow-sm cursor-pointer" : "cursor-default"}`}>
              <span className={`flex items-center justify-center gap-1 ${l.ink}`}>
                {l.mark === "yes" ? <Check className="w-3.5 h-3.5" strokeWidth={3} />
                                  : <Minus className="w-3.5 h-3.5" strokeWidth={3} />}
                <span className="text-[11px] font-semibold tabular-nums">
                  {cls.machines ? `${cell.pct_holding}%` : "—"}
                </span>
              </span>
              {cell.gaps > 0 && (
                <span className="mt-0.5 block text-[10px] font-semibold text-rose tabular-nums">
                  {cell.gaps} missing
                </span>
              )}
            </button>
          </td>
        );
      })}
    </tr>
  );

  return (
    <div className="space-y-4">
      {error && <Alert tone="error">{error}</Alert>}
      {said && <Alert tone="success">{said}</Alert>}

      <Card>
        <CardHeader
          title="What each kind of machine must carry"
          icon={ClipboardList}
          tone="gold"
          subtitle={
            declared === 0
              ? `Nothing declared yet. All ${cells} cells are answered by what two thirds of each class already holds — right most of the time, and unable to tell an uninsured machine from an unrecorded policy.`
              : `${declared} of ${cells} settled by the mine. The rest are still answered by what two thirds of each class already holds.`
          }
        />

        {/* The legend is not decoration. Solid against dashed is the only
            thing on this grid carrying the distinction the sheet exists for,
            and nobody guesses it from the shapes alone. */}
        <div className="px-5 pb-3 flex flex-wrap items-center gap-x-5 gap-y-2 text-[11px] text-txt-muted">
          <span className="inline-flex items-center gap-1.5">
            <span className="w-4 h-4 rounded border border-emerald bg-emerald-bg inline-flex items-center justify-center">
              <Check className="w-2.5 h-2.5 text-emerald" strokeWidth={3} />
            </span>
            the mine says it must carry one
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="w-4 h-4 rounded border border-slate bg-slate-bg inline-flex items-center justify-center">
              <Minus className="w-2.5 h-2.5 text-slate" strokeWidth={3} />
            </span>
            the mine says it does not
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="w-4 h-4 rounded border border-dashed border-emerald-ring inline-flex items-center justify-center">
              <Check className="w-2.5 h-2.5 text-emerald" strokeWidth={3} />
            </span>
            nobody has said — the two-thirds rule is answering
          </span>
          <span className="inline-flex items-center gap-1.5 tabular-nums">
            <span className="text-rose font-semibold">11 missing</span>
            machines of that class with no such paper on record
          </span>
        </div>

        <div className="overflow-x-auto border-t border-border-light">
          <table className="w-full border-collapse">
            <thead>
              <tr className="bg-bg-section">
                <th className="sticky left-0 z-10 bg-bg-section px-4 py-2 text-left
                               border-r border-border-light">
                  <span className="font-condensed text-[10.5px] font-bold uppercase
                                   tracking-[.14em] text-txt-light">Class of machine</span>
                </th>
                {cols.map((dt) => (
                  <th key={dt} className="px-1.5 py-2 align-bottom">
                    <span className="block max-w-[82px] mx-auto font-condensed text-[10.5px]
                                     font-bold uppercase tracking-[.1em] text-txt-light leading-tight">
                      {label(dt)}
                    </span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>{withMachines.map(row)}</tbody>
          </table>
        </div>

        {/* A class with no machines can still be declared, and that
            declaration is the one waiting when the first one arrives. It is
            folded away because ten empty rows above the fourteen real ones
            is how a sheet stops being read. */}
        {without.length > 0 && (
          <div className="border-t border-border-light">
            <button type="button" onClick={() => setShowEmpty((v) => !v)}
              className="w-full px-5 py-2.5 flex items-center gap-2 text-[11.5px]
                         text-txt-muted hover:bg-bg-light transition-colors">
              {showEmpty ? <ChevronDown className="w-3.5 h-3.5" />
                         : <ChevronRight className="w-3.5 h-3.5" />}
              {without.length} classes with no machines registered yet
              <span className="text-txt-light">
                — declaring one now means it is already answered when the first arrives
              </span>
            </button>
            {showEmpty && (
              <div className="overflow-x-auto border-t border-border-light">
                <table className="w-full border-collapse">
                  <tbody>{without.map(row)}</tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </Card>

      {selected && (
        <div ref={editorRef}>
        <Card tone="gold">
          <CardHeader
            title={`${selected.cls.name} · ${label(selected.dt)}`}
            icon={Sparkles}
            tone="gold"
            subtitle={
              selected.cls.machines === 0
                ? "No machine of this kind is registered yet. A declaration made now applies to the first one that is."
                : `${selected.cell.machines_holding} of ${selected.cls.machines} carry one today (${selected.cell.pct_holding}%). On that alone the rule says ${selected.cell.derived_expected ? "this class must carry one" : "this class does not need one"}.`
            }
            actions={<Button onClick={() => setSel(null)}>Close</Button>}
          />
          <div className="px-5 py-4 space-y-4">
            <div className="flex flex-wrap gap-2">
              {([
                ["REQUIRED", "Must carry one"],
                ["NOT_REQUIRED", "Does not need one"],
                [null, "Leave it to the rule"],
              ] as [Requirement, string][]).map(([value, text]) => (
                <button key={text} type="button" onClick={() => setDraft(value)}
                  className={`rounded-lg border px-3.5 py-2 text-[12px] font-semibold transition-all
                              ${draft === value
                                ? "border-gold bg-gold/10 text-gold-dark ring-2 ring-gold/20"
                                : "border-border-light bg-bg-base text-txt-secondary hover:border-border"}`}>
                  {text}
                </button>
              ))}
            </div>

            {draft === null && (
              <p className="text-[11.5px] text-txt-muted">
                Leaving it to the rule is not the same as saying it is not needed:
                the cell goes back to following the fleet, so the answer keeps up
                as machines are added instead of being frozen at today&apos;s.
              </p>
            )}

            <div className="grid gap-4 md:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
              <Field
                label="Why"
                hint={draft === "NOT_REQUIRED" && selected.cell.derived_expected
                  ? "Needed — most of this class carries one, so this is a claim about the law and not about the data."
                  : "Optional. Worth a line anyway when the answer would surprise somebody."}>
                <textarea
                  className={`${inputClass} min-h-[66px] resize-y`}
                  value={note} onChange={(e) => setNote(e.target.value)}
                  placeholder="e.g. covered by the plant-wide consent to operate" />
              </Field>
              <Field
                label="Start warning"
                hint="Days before expiry. Blank leaves the usual 30.">
                <input
                  className={inputClass} inputMode="numeric"
                  value={window_} onChange={(e) => setWindow(e.target.value)}
                  placeholder="30" />
              </Field>
            </div>

            {selected.cell.source === "DECLARED" && (
              <p className="text-[11px] text-txt-light">
                Last set by {selected.cell.declared_by ?? "somebody"}
                {selected.cell.declared_at
                  ? ` on ${new Date(selected.cell.declared_at).toLocaleDateString("en-GB",
                      { day: "numeric", month: "short", year: "numeric" })}`
                  : ""}.
              </p>
            )}

            <div className="flex items-center gap-2 pt-1">
              <Button variant="primary" onClick={save} disabled={busy}>
                {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : null}
                Save
              </Button>
              <Button onClick={() => setSel(null)}>Cancel</Button>
              {draft === "REQUIRED" && !selected.cell.expected && selected.cls.machines > 0 && (
                <span className="text-[11.5px] text-txt-muted">
                  This will put {selected.cls.machines - selected.cell.machines_holding} machine
                  {selected.cls.machines - selected.cell.machines_holding === 1 ? "" : "s"} on
                  the gap list.
                </span>
              )}
              {draft === "NOT_REQUIRED" && selected.cell.gaps > 0 && (
                <span className="text-[11.5px] text-txt-muted">
                  This will take {selected.cell.gaps} machine
                  {selected.cell.gaps === 1 ? "" : "s"} off the gap list.
                </span>
              )}
            </div>
          </div>
        </Card>
        </div>
      )}

      {!mayManage && (
        <p className="text-[11.5px] text-txt-muted px-1">
          You can read the sheet but not settle it. An Access Manager grants{" "}
          <code>platform.registry.manage</code>.
        </p>
      )}
    </div>
  );
}
