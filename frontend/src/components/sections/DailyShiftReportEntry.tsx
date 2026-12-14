"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Check, ClipboardList, Download, History, Loader2, Plus, RotateCcw, Save, Settings2, Undo2, X } from "lucide-react";
import api from "@/lib/api";
import FormShell from "@/components/ui/FormShell";
import { useAuth } from "@/contexts/useAuth";

/**
 * One shift of the mine's Daily Shift Report — AS THE MINE'S SHEET
 * ("Daily Shift Report Format.xlsx"), and it behaves like Excel, as the
 * Hourly Production form does:
 *
 *   · the equipment block: party, equipment, OMR, CMR, R/H, location, type of
 *     work, the material trips, total, deviation, the loss heads, remark;
 *   · the dumper block: vehicle, OMR, CMR, run hours, trips, total;
 *   · the shift's remarks under the shift incharge's name;
 *   · Enter / Shift+Enter, arrows, Tab move; Esc undoes a cell; Ctrl+D copies
 *     the cell above; Ctrl+V pastes a block copied from Excel; Ctrl+S saves;
 *   · a block of cells, as in Excel: drag, Shift+click or Shift+arrows to
 *     select it; Ctrl+C / Ctrl+X copy or cut it (it pastes into Excel as it
 *     is); Delete clears it; Ctrl+V of one value fills it.
 *
 * NOTHING IS FIXED HERE. The shifts come from the shift calendar, the
 * machines from dsr_unit, the material and loss columns from their masters
 * (migration 152) — and the loss heads carry the LCM's controllability.
 *
 * R/H = CMR − OMR, deviation = shift hours − R/H, and the losses should add
 * up to the deviation: a mismatch is shown, and warned on save, not refused.
 * A blank cell is "not reported". Only what changed is sent; emptied clears.
 */

interface Shift { code: string; name: string; start: string; end: string; hours: number | null; filed?: boolean }
interface Unit {
  unit_id: number; section: "EQUIPMENT" | "DUMPER"; party: string | null; name: string;
  name_shift_log: string | null; sort_order: number; is_active: boolean;
  /** The machine in the Equipment master (Equipment 360) this row is. */
  asset_id?: number | null; asset_ref?: string | null;
}
/** A machine in the Equipment master, as the machine list's picker offers it. */
interface MasterMachine {
  asset_id: number; asset_ref: string | null; fleet_code: string | null; label: string;
  type_name: string | null; owner: string | null; status: string; registration_no: string | null;
  in_fleet: boolean; on_sheet: { unit_id: number; name: string; section: string } | null;
}
interface MatCol { code: string; label: string; uom: string; for_equipment: boolean; for_dumper: boolean }
interface LossCol { code: string; label: string; loss_type: string | null }
interface Row {
  unit_id: number; party: string | null; omr: number | null; cmr: number | null; location: string | null;
  work_type: string | null; remark: string | null; run_hours: number | null;
}
interface ShiftForm {
  date: string; shift: string; shifts: Shift[]; shift_hours: number; entered: boolean;
  report: { shift_incharge: string | null; remarks: string | null };
  last_edited_by: string | null; last_edited_at: string | null;
  units: Unit[]; material_columns: MatCol[]; loss_columns: LossCol[];
  rows: Row[];
  materials: { unit_id: number; code: string; qty: number }[];
  losses: { unit_id: number; code: string; hours: number }[];
  prev_cmr: Record<string, { cmr: number | null; date: string; shift: string }>;
  suggest: { incharges: string[]; locations: string[]; work_types: string[]; parties: string[] };
  limits: { max_qty: number; tolerance: number; meter_jump_warn: number };
  /** Migration 153: the Location column takes only names on the report's list. */
  locations_fixed?: boolean;
  /** The sheet's REMARKS:- line, the same under every shift (migration 162). */
  fixed_remark?: string | null;
}
interface Edit {
  unit_name: string | null; party: string | null; field: string; action: string;
  old_value: string | null; new_value: string | null; entry_id: string; entry_date: string | null;
}
/** One editable column of a block. */
interface Col { field: string; kind: "meter" | "qty" | "hours" | "text"; list?: string; w: number }

const EDIT = "dsr.edit";
const MANAGE = "dsr.manage";
const UNIT_FIELDS = ["party", "omr", "cmr", "location", "work_type", "remark"];
const ck = (u: number, f: string) => `${u}|${f}`;
const NUM: Record<Exclude<Col["kind"], "text">, RegExp> = {
  meter: /^\d{1,8}(\.\d)?$/, qty: /^\d{1,4}(\.\d{1,2})?$/, hours: /^\d{1,2}(\.\d{1,2})?$/,
};
const fmt = (n: number, dp = 1) => (Math.round(n * 10 ** dp) / 10 ** dp).toLocaleString("en-IN", { maximumFractionDigits: dp });

function today(): string {
  const d = new Date();
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}
function stamp(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("en-IN", {
    day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  });
}
function apiProblem(e: unknown, fallback: string): string[] {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (d && typeof d === "object" && "problems" in d) return (d as { problems: string[] }).problems;
  if (d && typeof d === "object" && "message" in d) return [String((d as { message: string }).message)];
  return [typeof d === "string" ? d : fallback];
}
/** The shift running now, when the day is today; else the first. */
function currentShift(list: Shift[], day: string): string {
  if (!list.length) return "";
  if (day !== today()) return list[0].code;
  const now = new Date();
  const m = now.getHours() * 60 + now.getMinutes();
  const mins = (t: string) => { const [h, mm] = t.split(":").map(Number); return h * 60 + mm; };
  const hit = list.find((s) => {
    const a = mins(s.start), b = mins(s.end);
    return a < b ? m >= a && m < b : m >= a || m < b;
  });
  return (hit ?? list[0]).code;
}
const isUncontrollable = (t: string | null) => !!t && /^(un|non)/i.test(t.trim());

/* ── Shift Incharge: a person from the employee master ──────────────────────
 * Management maps the incharge to an employee. Typing a name (or an employee
 * id) offers matches from balcorpdb.v_employee_master; picking one fills the
 * box as "NAME (EMPID)", which is what is saved and what the workbook prints.
 * A changed incharge that was not picked from the list is not saved. */
const EMP_ID_TAIL = /\(([^()]+)\)\s*$/;
interface Emp { empid: string; name: string; designation: string | null; department: string | null; plant_name: string | null }

function InchargePicker({ value, onChange, disabled, className, title }: {
  value: string; onChange: (v: string) => void; disabled?: boolean; className?: string; title?: string;
}) {
  const box = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [hi, setHi] = useState(0);
  const [term, setTerm] = useState("");
  const [pos, setPos] = useState<{ top: number; left: number; width: number } | null>(null);

  // Search on what was typed, without the "(id)" of an earlier pick; wait for a pause in typing.
  useEffect(() => {
    const t = setTimeout(() => setTerm(value.replace(EMP_ID_TAIL, "").trim()), 250);
    return () => clearTimeout(t);
  }, [value]);
  useEffect(() => setHi(0), [term]);

  const q = useQuery({
    queryKey: ["dsr-employees", term],
    queryFn: async () => (await api.get("/daily-shift-report/employees", { params: { q: term } })).data.employees as Emp[],
    enabled: open && term.length >= 2,
    staleTime: 5 * 60_000,
  });
  const list = useMemo(() => (term.length >= 2 ? q.data ?? [] : []), [q.data, term]);

  // The list floats over the sheet (a portal), so no scrolling box can clip it.
  const place = useCallback(() => {
    const r = box.current?.getBoundingClientRect();
    if (r) setPos({ top: r.bottom + 2, left: r.left, width: Math.max(r.width, 380) });
  }, []);
  useEffect(() => {
    if (!open) return;
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => { window.removeEventListener("resize", place); window.removeEventListener("scroll", place, true); };
  }, [open, place]);

  const pick = (e: Emp) => { onChange(`${e.name.trim()} (${e.empid})`); setOpen(false); };
  const onKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setOpen(true); setHi((h) => Math.min(h + 1, Math.max(list.length - 1, 0))); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setHi((h) => Math.max(h - 1, 0)); }
    else if (e.key === "Enter" && open && list[hi]) { e.preventDefault(); pick(list[hi]); }
    else if (e.key === "Escape" && open) { e.preventDefault(); setOpen(false); }
  };

  return (
    <>
      <input ref={box} type="text" value={value} disabled={disabled} maxLength={120} autoComplete="off"
             placeholder={disabled ? undefined : "Type a name or employee ID"} title={title}
             role="combobox" aria-expanded={open} aria-autocomplete="list"
             onChange={(e) => { onChange(e.target.value); setOpen(true); }}
             onFocus={() => setOpen(true)} onBlur={() => setOpen(false)} onKeyDown={onKey}
             className={className} />
      {open && pos && typeof document !== "undefined" && createPortal(
        <div role="listbox" style={{ position: "fixed", top: pos.top, left: pos.left, width: pos.width, zIndex: 1000 }}
             className="max-h-72 overflow-auto rounded border border-[#bfbfbf] bg-white shadow-lg text-[12px] font-normal"
             onMouseDown={(e) => e.preventDefault()}>
          {term.length < 2 ? (
            <p className="px-3 py-2 text-txt-muted">Type at least 2 letters of the name, or the employee ID.</p>
          ) : q.isFetching && !q.data ? (
            <p className="px-3 py-2 text-txt-muted"><Loader2 size={12} className="animate-spin inline mr-1.5" />Searching employees…</p>
          ) : q.isError ? (
            <p className="px-3 py-2 text-danger">The employee list could not be read.</p>
          ) : !list.length ? (
            <p className="px-3 py-2 text-txt-muted">No employee matches “{term}”.</p>
          ) : list.map((e, i) => (
            <button key={e.empid} type="button" role="option" aria-selected={i === hi}
                    onMouseEnter={() => setHi(i)} onClick={() => pick(e)}
                    className={`w-full text-left px-3 py-1.5 border-b border-[#eee] last:border-b-0 ${i === hi ? "bg-[#e8f0e8]" : "bg-white"}`}>
              <span className="flex items-center justify-between gap-2">
                <span className="font-semibold text-navy">{e.name}</span>
                <span className="font-mono text-[11px] px-1.5 rounded bg-[#eef2f7] text-[#0b2545]">{e.empid}</span>
              </span>
              <span className="block text-[11px] text-[#6b6b6b]">
                {[e.designation, e.department, e.plant_name].filter(Boolean).join(" · ")}
              </span>
            </button>
          ))}
        </div>,
        document.body,
      )}
    </>
  );
}

export default function DailyShiftReportEntry({
  open, onClose, onSaved, inline,
}: {
  open: boolean;
  inline?: boolean;
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}) {
  const user = useAuth((s) => s.user);
  const canEdit = !!user?.permissions?.includes(EDIT);
  const canManage = !!user?.permissions?.includes(MANAGE);

  const [day, setDay] = useState(today);
  const [shift, setShift] = useState("");
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [typedRep, setTypedRep] = useState<{ shift_incharge?: string; remarks?: string }>({});
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [done, setDone] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  const [showHistory, setShowHistory] = useState(false);
  const [showMachines, setShowMachines] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const eqGrid = useRef<HTMLDivElement>(null);
  const dmGrid = useRef<HTMLDivElement>(null);

  const sq = useQuery<{ shifts: Shift[]; ready: boolean }>({
    queryKey: ["daily-shift-report", "shifts", day],
    queryFn: async () => (await api.get("/daily-shift-report/shifts", { params: { report_date: day } })).data,
    enabled: open,
    staleTime: 60 * 1000,
  });
  // A day's shifts can differ from the last day's; keep the shift if it exists.
  useEffect(() => {
    const list = sq.data?.shifts ?? [];
    if (!list.length) return;
    if (!list.some((s) => s.code === shift)) setShift(currentShift(list, day));
  }, [sq.data, day, shift]);

  useEffect(() => {
    setTyped({}); setTypedRep({}); setProblems([]); setWarnings([]); setDone(null); setBanner(null); setShowHistory(false);
  }, [day, shift, open]);

  const ready = !!sq.data?.ready;
  const q = useQuery<ShiftForm>({
    queryKey: ["daily-shift-report", day, shift],
    queryFn: async () => (await api.get("/daily-shift-report", { params: { report_date: day, shift } })).data,
    enabled: open && ready && !!shift,
    staleTime: 10 * 1000,
  });
  const hist = useQuery<{ history: Edit[] }>({
    queryKey: ["daily-shift-report", "history", day, shift],
    queryFn: async () => (await api.get("/daily-shift-report/history", { params: { report_date: day, shift } })).data,
    enabled: open && ready && !!shift && showHistory,
    staleTime: 10 * 1000,
  });

  const f = q.data;
  const shiftHours = f?.shift_hours ?? 8;
  const tol = f?.limits.tolerance ?? 0.05;
  const maxQty = f?.limits.max_qty ?? 9999;
  const jumpWarn = f?.limits.meter_jump_warn ?? 2;
  const eqUnits = useMemo(() => (f?.units ?? []).filter((u) => u.section === "EQUIPMENT"), [f]);
  const dmUnits = useMemo(() => (f?.units ?? []).filter((u) => u.section === "DUMPER"), [f]);
  const eqMats = useMemo(() => (f?.material_columns ?? []).filter((c) => c.for_equipment), [f]);
  const dmMats = useMemo(() => (f?.material_columns ?? []).filter((c) => c.for_dumper), [f]);
  const lossCols = useMemo(() => f?.loss_columns ?? [], [f]);
  const unitById = useMemo(() => new Map((f?.units ?? []).map((u) => [u.unit_id, u])), [f]);

  /* The editable columns of each block, left to right — the keys walk these. */
  const eqCols: Col[] = useMemo(() => [
    { field: "omr", kind: "meter", w: 78 }, { field: "cmr", kind: "meter", w: 78 },
    { field: "location", kind: "text", list: "dsr-locations", w: 130 },
    { field: "work_type", kind: "text", list: "dsr-work", w: 130 },
    ...eqMats.map((c): Col => ({ field: `m:${c.code}`, kind: "qty", w: 52 })),
    ...lossCols.map((c): Col => ({ field: `l:${c.code}`, kind: "hours", w: 40 })),
    { field: "remark", kind: "text", w: 180 },
  ], [eqMats, lossCols]);
  const dmCols: Col[] = useMemo(() => [
    { field: "omr", kind: "meter", w: 78 }, { field: "cmr", kind: "meter", w: 78 },
    ...dmMats.map((c): Col => ({ field: `m:${c.code}`, kind: "qty", w: 60 })),
  ], [dmMats]);

  const stored = useMemo(() => {
    const m: Record<string, string> = {};
    for (const r of f?.rows ?? []) for (const k of UNIT_FIELDS) {
      const v = r[k as keyof Row];
      if (v != null && v !== "") m[ck(r.unit_id, k)] = String(v);
    }
    for (const x of f?.materials ?? []) m[ck(x.unit_id, `m:${x.code}`)] = String(x.qty);
    for (const x of f?.losses ?? []) m[ck(x.unit_id, `l:${x.code}`)] = String(x.hours);
    return m;
  }, [f]);
  const storedRep = useMemo(() => ({
    shift_incharge: f?.report.shift_incharge ?? "", remarks: f?.report.remarks ?? "",
  }), [f]);

  const cell = useCallback((u: number, fld: string) => typed[ck(u, fld)] ?? stored[ck(u, fld)] ?? "", [typed, stored]);
  // REMARKS: the shift's own remark once one is saved; until then the box
  // starts from the sheet's fixed REMARKS:- line (dsr_setting, migration 162),
  // which the entry person may edit for this shift. Saving stores it on the
  // shift only — the fixed line under every other shift is unchanged.
  const baseRep = (k: "shift_incharge" | "remarks") =>
    k === "remarks" ? (storedRep.remarks || (f?.fixed_remark ?? "")) : storedRep[k];
  const rep = (k: "shift_incharge" | "remarks") => typedRep[k] ?? baseRep(k);
  const num = useCallback((u: number, fld: string) => {
    const v = cell(u, fld).trim();
    return v !== "" && !Number.isNaN(Number(v)) ? Number(v) : null;
  }, [cell]);

  /* ── the sheet's formulas ────────────────────────────────────────────── */
  const runOf = useCallback((u: number) => {
    const o = num(u, "omr"), c = num(u, "cmr");
    return o != null && c != null ? Math.round((c - o) * 10) / 10 : null;
  }, [num]);
  const matTotal = useCallback((u: number, cols: MatCol[]) =>
    cols.reduce((a, c) => a + (num(u, `m:${c.code}`) ?? 0), 0), [num]);
  const lossTotal = useCallback((u: number) =>
    lossCols.reduce((a, c) => a + (num(u, `l:${c.code}`) ?? 0), 0), [lossCols, num]);
  const hasLoss = useCallback((u: number) => lossCols.some((c) => cell(u, `l:${c.code}`).trim() !== ""), [lossCols, cell]);

  const locSet = useMemo(() => (f?.locations_fixed ? new Set(f.suggest.locations.map((x) => x.toLowerCase())) : null), [f]);
  /** Why a cell is wrong, or null. */
  const cellProblem = useCallback((u: number, col: Col): string | null => {
    const v = cell(u, col.field).trim();
    if (v !== "" && col.field === "location" && locSet) {
      // A name filed before it was retired may stay; anything new must be on the list.
      const was = stored[ck(u, "location")];
      if (!locSet.has(v.toLowerCase()) && !(was && was.toLowerCase() === v.toLowerCase())) {
        return "Pick a location from the list.";
      }
    }
    if (v === "" || col.kind === "text") return null;
    if (!NUM[col.kind].test(v)) {
      return col.kind === "meter" ? "A meter reading: a number with at most one decimal."
        : col.kind === "qty" ? `Trips: a number from 0 to ${maxQty}.` : "Hours: a number with at most two decimals.";
    }
    const n = Number(v);
    if (col.kind === "qty" && n > maxQty) return `Trips cannot be more than ${maxQty}.`;
    if (col.kind === "hours" && n > shiftHours) return `More than the shift's ${shiftHours} hours.`;
    if (col.field === "cmr") {
      const o = num(u, "omr");
      if (o != null && n < o) return "CMR is below OMR.";
      if (o != null && n - o > shiftHours + tol) return `Run of ${fmt(n - o)} h is longer than the ${shiftHours} h shift.`;
    }
    return null;
  }, [cell, num, maxQty, shiftHours, tol, locSet, stored]);

  const invalid = useMemo(() => {
    const bad: string[] = [];
    const scan = (list: Unit[], cols: Col[]) => {
      for (const u of list) for (const c of cols) {
        const p = cellProblem(u.unit_id, c);
        if (p) bad.push(`${u.name}: ${p}`);
      }
    };
    scan(eqUnits, eqCols); scan(dmUnits, dmCols);
    for (const u of eqUnits) if (lossTotal(u.unit_id) > shiftHours + tol) bad.push(`${u.name}: losses add up to more than the shift.`);
    return bad;
  }, [eqUnits, dmUnits, eqCols, dmCols, cellProblem, lossTotal, shiftHours, tol]);

  const cellChanges = useMemo(() => Object.keys(typed).filter((k) => typed[k].trim() !== (stored[k] ?? "")), [typed, stored]);
  const repChanges = (["shift_incharge", "remarks"] as const).filter((k) => typedRep[k] != null && typedRep[k]!.trim() !== baseRep(k).trim());
  const changes = cellChanges.length + repChanges.length;

  // RESET: empties every cell of the sheet — readings, location, work,
  // trips, loss hours, row remarks — and the incharge; the REMARKS box goes
  // back to the fixed line. Like any edit it is only on screen (yellow cells)
  // until Save; Cancel or Esc on a cell brings the saved figures back.
  const resetSheet = () => {
    if (!f) return;
    if (!window.confirm("Clear the whole sheet for this shift?\n\nEvery cell is emptied on screen. Nothing is deleted until you press Save — Cancel brings the saved figures back.")) return;
    const next: Record<string, string> = {};
    for (const [list, cols] of [[eqUnits, eqCols], [dmUnits, dmCols]] as const) {
      for (const u of list) for (const c of cols) {
        if (cell(u.unit_id, c.field) !== "") next[ck(u.unit_id, c.field)] = "";
      }
    }
    setTyped((p) => ({ ...p, ...next }));
    setTypedRep({ shift_incharge: "", remarks: f.fixed_remark ?? "" });
    setDone(null);
  };
  // Something on screen to clear: a cell, the incharge, or a remark other than the fixed line.
  const sheetHasEntries = !!f && (
    ([[eqUnits, eqCols], [dmUnits, dmCols]] as const).some(([list, cols]) =>
      list.some((u) => cols.some((c) => cell(u.unit_id, c.field) !== "")))
    || rep("shift_incharge") !== "" || rep("remarks").trim() !== (f.fixed_remark ?? "").trim());
  const canReset = canEdit && !busy && sheetHasEntries;
  // A changed incharge must be an employee picked from the list ("NAME (EMPID)"); blank clears it.
  const inchargeBad = repChanges.includes("shift_incharge") && rep("shift_incharge").trim() !== ""
    && !EMP_ID_TAIL.test(rep("shift_incharge"));
  const problemsNow = inchargeBad ? [...invalid, "Shift Incharge: pick the name from the employee list."] : invalid;
  const canSave = canEdit && !busy && problemsNow.length === 0 && changes > 0;

  useEffect(() => {
    if (!changes) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [changes]);

  const save = useCallback(async () => {
    if (!canSave) return;
    setBusy(true); setProblems([]); setWarnings([]); setDone(null);
    try {
      const units: Record<number, Record<string, unknown>> = {};
      const materials: { unit_id: number; code: string; qty: number | null }[] = [];
      const losses: { unit_id: number; code: string; hours: number | null }[] = [];
      for (const k of cellChanges) {
        const [u, fld] = [Number(k.split("|")[0]), k.slice(k.indexOf("|") + 1)];
        const v = typed[k].trim();
        if (fld.startsWith("m:")) materials.push({ unit_id: u, code: fld.slice(2), qty: v === "" ? null : Number(v) });
        else if (fld.startsWith("l:")) losses.push({ unit_id: u, code: fld.slice(2), hours: v === "" ? null : Number(v) });
        else {
          units[u] = units[u] ?? { unit_id: u };
          units[u][fld] = v === "" ? null : (fld === "omr" || fld === "cmr" ? Number(v) : v);
        }
      }
      const body: Record<string, unknown> = { units: Object.values(units), materials, losses };
      if (repChanges.length) {
        // A remark left equal to the fixed line is not the shift's own: it is
        // stored as none, so the shift keeps following the fixed line.
        body.report = Object.fromEntries(repChanges.map((k) => {
          const v = (typedRep[k] ?? "").trim();
          return [k, (k === "remarks" && v === (f?.fixed_remark ?? "").trim()) ? null : (v || null)];
        }));
      }
      const r = await api.post("/daily-shift-report", body, { params: { report_date: day, shift } });
      setDone(r.data?.action === "unchanged" ? "Nothing had changed — nothing was written."
        : `Saved — ${r.data?.changes} change${r.data?.changes === 1 ? "" : "s"}.`);
      setWarnings(r.data?.warnings ?? []);
      setTyped({}); setTypedRep({}); setBanner(null);
      await q.refetch();
      void sq.refetch();
      if (showHistory) await hist.refetch();
      await onSaved();
    } catch (e) {
      setProblems(apiProblem(e, "The shift could not be saved."));
    } finally {
      setBusy(false);
    }
  }, [canSave, cellChanges, repChanges, typed, typedRep, day, shift, q, sq, hist, showHistory, onSaved]);

  /** Fill every empty OMR in the EQUIPMENT section with the machine's previous
   *  closing reading. Dumpers are left untouched on purpose — their OMR is entered by hand. */
  const carryOmr = useCallback(() => {
    const next: Record<string, string> = {};
    for (const u of eqUnits) {
      const p = f?.prev_cmr[String(u.unit_id)];
      if (p?.cmr != null && cell(u.unit_id, "omr").trim() === "") next[ck(u.unit_id, "omr")] = String(p.cmr);
    }
    const n = Object.keys(next).length;
    const withPrev = eqUnits.some((u) => f?.prev_cmr[String(u.unit_id)]?.cmr != null);
    setTyped((prev) => ({ ...prev, ...next }));
    setBanner(n ? `Carried ${n} Equipment OMR reading${n === 1 ? "" : "s"} from the previous shift's CMR (Dumper section left as it is) — check, then press Save.`
      : withPrev ? "Every equipment with a previous reading already has an OMR."
      : "No earlier shift has a closing reading (CMR) saved yet for the equipment, so there is nothing to carry.");
  }, [f, cell, eqUnits]);

  const download = useCallback(async () => {
    setDownloading(true);
    try {
      const r = await api.get("/daily-shift-report/export", { params: { report_date: day, shift }, responseType: "blob" });
      const cd = String(r.headers?.["content-disposition"] ?? "");
      const m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
      const name = m ? decodeURIComponent(m[1]) : `Daily Shift Report ${day} ${shift}.xlsx`;
      const url = URL.createObjectURL(r.data as Blob);
      const a = document.createElement("a");
      a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
    } catch (e) {
      setProblems(apiProblem(e, "The workbook could not be downloaded."));
    } finally {
      setDownloading(false);
    }
  }, [day, shift]);

  /* ── spreadsheet keys, per block ─────────────────────────────────────── */
  const blocks = useMemo(() => ({
    E: { units: eqUnits, cols: eqCols, ref: eqGrid },
    D: { units: dmUnits, cols: dmCols, ref: dmGrid },
  }), [eqUnits, eqCols, dmUnits, dmCols]);
  type B = keyof typeof blocks;

  const focusCell = useCallback((b: B, r: number, c: number) => {
    const el = blocks[b].ref.current?.querySelector<HTMLInputElement>(`[data-rc="${b}-${r}-${c}"]`);
    if (el) { el.focus(); el.select(); return true; }
    return false;
  }, [blocks]);
  const setAt = useCallback((b: B, r: number, c: number, v: string) => {
    const u = blocks[b].units[r], col = blocks[b].cols[c];
    if (!u || !col) return;
    setTyped((prev) => ({ ...prev, [ck(u.unit_id, col.field)]: v }));
  }, [blocks]);

  /* ── a block of cells, as in Excel ───────────────────────────────────────
   * Anchor (where the selection started — it keeps the focus) and the far
   * corner. One block at a time: a selection never spans equipment and dumpers.
   * Like any edit, what a cut, clear or fill does is only on screen until Save. */
  type Sel = { b: B; ar: number; ac: number; fr: number; fc: number };
  const [sel, setSel] = useState<Sel | null>(null);
  const dragging = useRef(false);
  useEffect(() => {
    const up = () => { dragging.current = false; };
    window.addEventListener("mouseup", up);
    return () => window.removeEventListener("mouseup", up);
  }, []);
  const span = (x: Sel) => ({ r0: Math.min(x.ar, x.fr), r1: Math.max(x.ar, x.fr), c0: Math.min(x.ac, x.fc), c1: Math.max(x.ac, x.fc) });
  const multi = !!sel && (sel.ar !== sel.fr || sel.ac !== sel.fc);
  const inSel = (b: B, r: number, c: number) => {
    if (!sel || sel.b !== b) return false;
    const { r0, r1, c0, c1 } = span(sel);
    return r >= r0 && r <= r1 && c >= c0 && c <= c1;
  };
  const extendTo = (b: B, r: number, c: number) => {
    const { units, cols } = blocks[b];
    const rr = Math.max(0, Math.min(r, units.length - 1)), cc = Math.max(0, Math.min(c, cols.length - 1));
    setSel((x) => (x && x.b === b ? { ...x, fr: rr, fc: cc } : { b, ar: rr, ac: cc, fr: rr, fc: cc }));
  };
  /** The selection as Excel's clipboard text: tabs between cells, a line per row. */
  const selText = (x: Sel) => {
    const { units, cols } = blocks[x.b];
    const { r0, r1, c0, c1 } = span(x);
    const lines: string[] = [];
    for (let r = r0; r <= r1; r++) {
      const row: string[] = [];
      for (let c = c0; c <= c1; c++) row.push(cell(units[r].unit_id, cols[c].field));
      lines.push(row.join("\t"));
    }
    return lines.join("\r\n");
  };
  /** Put `v` in every cell of the selection ("" clears). */
  const fillSel = (x: Sel, v: string) => {
    const { units, cols } = blocks[x.b];
    const { r0, r1, c0, c1 } = span(x);
    const next: Record<string, string> = {};
    for (let r = r0; r <= r1; r++) for (let c = c0; c <= c1; c++) {
      const u = units[r], col = cols[c];
      if (u && col && cell(u.unit_id, col.field) !== v) next[ck(u.unit_id, col.field)] = v;
    }
    setTyped((p) => ({ ...p, ...next }));
    return (r1 - r0 + 1) * (c1 - c0 + 1);
  };
  const sizeOf = (x: Sel) => { const { r0, r1, c0, c1 } = span(x); return `${r1 - r0 + 1} row${r1 > r0 ? "s" : ""} × ${c1 - c0 + 1} column${c1 > c0 ? "s" : ""}`; };

  function onCellMouseDown(e: React.MouseEvent<HTMLInputElement>, b: B, r: number, c: number) {
    if (e.button !== 0) return;
    if (e.shiftKey && sel && sel.b === b) { e.preventDefault(); extendTo(b, r, c); return; }
    setSel({ b, ar: r, ac: c, fr: r, fc: c });
    dragging.current = true;
  }
  function onCellMouseEnter(b: B, r: number, c: number) {
    if (!dragging.current || !sel || sel.b !== b) return;
    window.getSelection()?.removeAllRanges();
    extendTo(b, r, c);
  }
  function onCopy(e: React.ClipboardEvent<HTMLInputElement>, cut: boolean) {
    if (!sel || !multi) return;                       // one cell: the input copies its own text
    e.preventDefault();
    e.clipboardData.setData("text/plain", selText(sel));
    if (cut && canEdit) fillSel(sel, "");
    setBanner(`${cut && canEdit ? "Cut" : "Copied"} ${sizeOf(sel)} — paste it here or into Excel.${cut && canEdit ? " Press Save to keep the cut." : ""}`);
  }

  function onKey(e: React.KeyboardEvent<HTMLInputElement>, b: B, r: number, c: number) {
    const el = e.currentTarget;
    const { units, cols } = blocks[b];
    const isText = cols[c].kind === "text";
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); void save(); return; }
    // Shift+arrows grow the selection from the anchor; the focus stays where it began.
    const step: Record<string, [number, number]> = { ArrowDown: [1, 0], ArrowUp: [-1, 0], ArrowRight: [0, 1], ArrowLeft: [0, -1] };
    if (e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey && step[e.key]) {
      e.preventDefault();
      const base = sel && sel.b === b ? sel : { b, ar: r, ac: c, fr: r, fc: c };
      if (base !== sel) setSel(base);
      extendTo(b, base.fr + step[e.key][0], base.fc + step[e.key][1]);
      return;
    }
    if (multi && sel && (e.key === "Delete" || e.key === "Backspace")) {
      e.preventDefault();
      fillSel(sel, "");
      setBanner(`Cleared ${sizeOf(sel)} — press Save to keep it, or Cancel.`);
      return;
    }
    if (multi && e.key === "Escape") { e.preventDefault(); setSel({ b, ar: r, ac: c, fr: r, fc: c }); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "d") {
      e.preventDefault();
      if (r > 0) setAt(b, r, c, cell(units[r - 1].unit_id, cols[c].field));
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      const k = ck(units[r].unit_id, cols[c].field);
      setTyped((p) => { const n = { ...p }; delete n[k]; return n; });
      return;
    }
    const atStart = el.selectionStart === 0 && el.selectionEnd === 0;
    const atEnd = el.selectionStart === el.value.length;
    const allSel = el.selectionStart === 0 && el.selectionEnd === el.value.length;
    let to: [number, number] | null = null;
    if (e.key === "Enter") to = [e.shiftKey ? r - 1 : r + 1, c];
    else if (e.key === "ArrowDown" && !(isText && e.altKey)) to = [r + 1, c];
    else if (e.key === "ArrowUp") to = [r - 1, c];
    else if (e.key === "ArrowRight" && (!isText || atEnd || allSel)) to = [r, c + 1];
    else if (e.key === "ArrowLeft" && (!isText || atStart || allSel)) to = [r, c - 1];
    if (to && focusCell(b, to[0], to[1])) e.preventDefault();
  }

  function onPaste(e: React.ClipboardEvent<HTMLInputElement>, b: B, r: number, c: number) {
    const text = e.clipboardData.getData("text/plain");
    const one = !text.replace(/\r?\n$/, "").includes("\t") && !text.replace(/\r?\n$/, "").includes("\n");
    if (one) {
      // One value over a selected block fills every cell of it, as Excel does.
      if (!multi || !sel || sel.b !== b) return;
      e.preventDefault();
      const v = text.replace(/\r?\n$/, "").trim();
      setBanner(`Filled ${sizeOf(sel)} with “${v}” — check, then press Save.`);
      fillSel(sel, v);
      return;
    }
    e.preventDefault();
    // A block starts at the selection's top-left corner, else at this cell.
    if (multi && sel && sel.b === b) { const { r0, c0 } = span(sel); r = r0; c = c0; }
    const rows = text.replace(/\r/g, "").split("\n");
    if (rows.length && rows[rows.length - 1] === "") rows.pop();
    rows.forEach((line, i) => line.split("\t").forEach((v, j) => setAt(b, r + i, c + j, v.trim())));
    setBanner(`Pasted ${rows.length} row${rows.length === 1 ? "" : "s"} — check the figures, then press Save.`);
  }

  if (!open) return null;

  /* ── look: Excel's gridlines and the mine's light-blue header ────────── */
  const gl = "border-r border-b border-[#d4d4d4]";
  const inp = "w-full h-full bg-transparent px-1 py-[3px] outline-none focus:bg-white focus:outline-2 focus:outline-[#217346] focus:-outline-offset-2 disabled:text-txt-secondary";
  const headCls = "bg-[#9bc2e6] border-r border-b border-[#7f9db9] align-middle text-center font-bold text-[#0b2545] px-1";
  const calcCls = `${gl} px-1.5 text-right font-mono bg-[#f2f2f2]`;
  const btn = "inline-flex items-center gap-1.5 px-3 py-1.5 rounded border border-border bg-white text-[12px] font-semibold text-navy hover:bg-bg-section disabled:opacity-40";

  /** One editable cell. */
  const input = (b: B, r: number, c: number, u: Unit) => {
    const col = blocks[b].cols[c];
    const k = ck(u.unit_id, col.field);
    const v = cell(u.unit_id, col.field);
    const changed = typed[k] != null && typed[k].trim() !== (stored[k] ?? "");
    const prob = cellProblem(u.unit_id, col);
    const prev = col.field === "omr" ? f?.prev_cmr[String(u.unit_id)] : undefined;
    const o = col.field === "omr" ? num(u.unit_id, "omr") : null;
    const jump = prev?.cmr != null && o != null && Math.abs(o - prev.cmr) > jumpWarn;
    const title = prob ?? (jump ? `Previous CMR was ${prev!.cmr} (${prev!.date} ${prev!.shift}) — this OMR is ${fmt(Math.abs(o! - prev!.cmr!))} h away.`
      : prev?.cmr != null ? `Previous CMR: ${prev.cmr} (${prev.date} shift ${prev.shift})` : undefined);
    const bg = prob ? "bg-[#fde2e2]" : changed ? "bg-[#fff8d6]" : jump ? "bg-[#fdf0d5]" : "";
    const ph = b === "E" && prev?.cmr != null && col.field === "omr" ? String(prev.cmr) : undefined;
    const picked = multi && inSel(b, r, c);
    return (
      <td key={col.field} className={`${gl} p-0 ${bg} ${picked ? "shadow-[inset_0_0_0_9999px_rgba(33,115,70,0.16)] outline outline-1 -outline-offset-1 outline-[#217346]/40" : ""}`}
          style={{ minWidth: col.w, width: col.w }} title={title}>
        <input data-rc={`${b}-${r}-${c}`} type="text" inputMode={col.kind === "text" ? "text" : "decimal"}
               list={col.list} value={v} disabled={!canEdit} placeholder={ph}
               className={`${inp} ${col.kind === "text" ? "text-left" : "text-right font-mono"} placeholder:text-[#b0b0b0]`}
               onChange={(e) => setTyped((p) => ({ ...p, [k]: e.target.value }))}
               onKeyDown={(e) => onKey(e, b, r, c)} onPaste={(e) => onPaste(e, b, r, c)}
               onCopy={(e) => onCopy(e, false)} onCut={(e) => onCopy(e, true)}
               onMouseDown={(e) => onCellMouseDown(e, b, r, c)} onMouseEnter={() => onCellMouseEnter(b, r, c)}
               onFocus={() => { if (!dragging.current && !inSel(b, r, c)) setSel({ b, ar: r, ac: c, fr: r, fc: c }); }} />
      </td>
    );
  };

  const shifts = sq.data?.shifts ?? [];
  const eqLossBase = 4 + eqMats.length;   // index of the first loss column in eqCols

  return (
    <FormShell inline={inline} maxW="max-w-7xl" label="Enter daily shift report" onClose={onClose}>
      {/* ── toolbar ──────────────────────────────────────────────────────── */}
      <div className="px-4 py-2.5 border-b border-border-light flex items-center gap-2 flex-wrap">
        <ClipboardList size={15} className="text-accent" />
        <span className="font-condensed font-bold text-[13px] text-navy tracking-widest uppercase">Enter Daily Shift Report</span>
        <div className="ml-auto flex items-center gap-2 flex-wrap">
          {canEdit && f && (
            <button type="button" onClick={carryOmr} className={btn} title="Copies each equipment's CMR (closing reading) from the previous shift into this shift's empty Equipment OMR cells. The Dumper section is not touched.">
              <Undo2 size={13} /> Carry CMR from previous shift
            </button>
          )}
          {f && (
            <button type="button" onClick={() => void download()} disabled={downloading || changes > 0} className={btn}
                    title={changes > 0 ? "Save first — the workbook is built from what is saved" : "Download this shift as the mine's workbook"}>
              {downloading ? <Loader2 size={13} className="animate-spin" /> : <Download size={13} />} Download Excel
            </button>
          )}
          {f?.entered && (
            <button type="button" onClick={() => setShowHistory((v) => !v)} aria-expanded={showHistory} className={btn}>
              <History size={13} /> {showHistory ? "Hide changes" : "Change history"}
            </button>
          )}
          {canManage && ready && (
            <button type="button" onClick={() => setShowMachines((v) => !v)} aria-expanded={showMachines} className={btn}>
              <Settings2 size={13} /> {showMachines ? "Hide lists" : "Machines & locations"}
            </button>
          )}
          {!inline && (
            <button onClick={onClose} aria-label="Close" className="p-1 rounded hover:bg-bg-section text-txt-muted hover:text-navy">
              <X size={16} />
            </button>
          )}
        </div>
      </div>

      {showHistory && (
        <div className="px-4 py-2.5 border-b border-border-light bg-bg-section/40">
          {hist.isLoading ? (
            <p className="text-[11px] text-txt-muted"><Loader2 size={11} className="animate-spin inline mr-1.5" />Reading the log…</p>
          ) : !hist.data?.history?.length ? (
            <p className="text-[11px] text-txt-muted">No edits recorded for this shift.</p>
          ) : (
            <ul className="space-y-1 max-h-52 overflow-y-auto">
              {hist.data.history.map((h, i) => {
                const fld = h.field.startsWith("m:") ? (f?.material_columns.find((c) => c.code === h.field.slice(2))?.label ?? h.field)
                  : h.field.startsWith("l:") ? (lossCols.find((c) => c.code === h.field.slice(2))?.label ?? h.field)
                  : h.field.replace(/_/g, " ").toLowerCase();
                const where = [h.unit_name, fld].filter(Boolean).join(" · ");
                return (
                  <li key={i} className="text-[11px] font-mono text-txt-secondary flex items-baseline gap-2 flex-wrap">
                    <span className="font-bold text-navy w-[280px] shrink-0 truncate" title={where}>{where}</span>
                    <span>
                      {h.action === "INSERT" && <>set to <strong>{h.new_value}</strong></>}
                      {h.action === "UPDATE" && <><span className="line-through text-txt-muted">{h.old_value}</span>{" → "}<strong>{h.new_value}</strong></>}
                      {h.action === "DELETE" && <>cleared (was <span className="line-through text-txt-muted">{h.old_value}</span>)</>}
                    </span>
                    <span className="ml-auto text-[10px] text-txt-muted">{h.entry_id} · {stamp(h.entry_date)}</span>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      )}

      {showMachines && canManage && (
        <MachinesPanel onChanged={async () => { await q.refetch(); }} fixedRemark={f?.fixed_remark} />
      )}

      {banner && (
        <div className="px-4 pt-2.5">
          <p className="rounded border border-[#217346]/40 bg-[#e8f0e8] px-3 py-1.5 text-[11.5px] text-[#1e5c38]">{banner}</p>
        </div>
      )}

      <div className="p-3 space-y-3">
        {/* Row 1 of the workbook: title, date, shift, incharge */}
        <div className="border border-[#bfbfbf] bg-white text-[13px]">
          <div className="text-center py-1.5 font-bold text-navy tracking-wide border-b border-[#bfbfbf]">DAILY SHIFT REPORT</div>
          <div className="flex items-stretch flex-wrap">
            <label className="flex items-center gap-1 px-2 border-r border-[#bfbfbf] font-bold text-navy whitespace-nowrap">
              Date:
              <input type="date" value={day} max={today()} onChange={(e) => e.target.value && setDay(e.target.value)}
                     className="px-1 py-1 font-bold text-navy bg-transparent outline-none focus:outline-2 focus:outline-[#217346]" />
            </label>
            <div className="flex items-center gap-1 px-2 border-r border-[#bfbfbf]" role="tablist" aria-label="Shift">
              <span className="font-bold text-navy mr-1">Shift:</span>
              {shifts.map((s) => (
                <button key={s.code} type="button" role="tab" aria-selected={s.code === shift}
                        onClick={() => {
                          if (s.code === shift) return;
                          if (changes && !window.confirm("You have unsaved changes on this shift. Leave them?")) return;
                          setShift(s.code);
                        }}
                        title={`${s.name} · ${s.start}–${s.end}${s.hours ? ` · ${s.hours} h` : ""}${f?.shifts.find((x) => x.code === s.code)?.filed ? " · filed" : ""}`}
                        className={`relative px-2.5 py-0.5 rounded text-[12px] font-bold border ${s.code === shift
                          ? "bg-[#217346] text-white border-[#217346]" : "bg-white text-navy border-[#bfbfbf] hover:bg-[#e8f0e8]"}`}>
                  {s.code}
                  {f?.shifts.find((x) => x.code === s.code)?.filed && (
                    <span className={`absolute -top-1 -right-1 w-2 h-2 rounded-full ${s.code === shift ? "bg-[#9be3b4]" : "bg-[#217346]"}`} />
                  )}
                </button>
              ))}
              {f && (
                <span className="ml-1 text-[11.5px] text-[#595959] whitespace-nowrap">
                  {shifts.find((s) => s.code === shift)?.start}–{shifts.find((s) => s.code === shift)?.end} · {shiftHours} h
                </span>
              )}
            </div>
            <label className="flex items-center gap-1 px-2 flex-1 min-w-[260px] font-bold text-navy whitespace-nowrap">
              Shift Incharge:
              <InchargePicker value={rep("shift_incharge")} disabled={!canEdit || !f}
                     onChange={(v) => setTypedRep((p) => ({ ...p, shift_incharge: v }))}
                     title={inchargeBad ? "Pick the name from the employee list so the employee ID is recorded." : undefined}
                     className={`flex-1 px-1 py-1 font-semibold bg-transparent outline-none focus:outline-2 focus:outline-[#217346]
                                 ${inchargeBad ? "bg-[#fde2e2]" : typedRep.shift_incharge != null && typedRep.shift_incharge.trim() !== storedRep.shift_incharge ? "bg-[#fff8d6]" : ""}`} />
            </label>
          </div>
        </div>

        {sq.isLoading || (ready && q.isLoading) ? (
          <div className="py-10 text-center text-[12px] text-txt-muted"><Loader2 size={16} className="animate-spin inline mr-2" />Opening the sheet…</div>
        ) : sq.isError ? (
          <p className="px-4 py-6 text-[12px] text-danger">{apiProblem(sq.error, "The shifts could not be read.")[0]}</p>
        ) : !ready ? (
          <p className="px-4 py-6 text-[12px] text-amber-800 bg-amber-50 border border-amber-200 rounded">
            The Daily Shift Report is not set up in the database yet (migration 152). Ask the administrator to apply it.
          </p>
        ) : !shifts.length ? (
          <p className="px-4 py-6 text-[12px] text-txt-muted">No shifts are set in the shift calendar for this day.</p>
        ) : q.isError ? (
          <p className="px-4 py-6 text-[12px] text-danger">{apiProblem(q.error, "The sheet could not be opened.")[0]}</p>
        ) : f && (
          <>
            {/* ── equipment block ────────────────────────────────────────── */}
            <div ref={eqGrid} className="isolate max-h-[60vh] overflow-auto border-l border-t border-[#bfbfbf]">
              <table className="border-separate border-spacing-0 text-[12px] bg-white">
                <thead className="sticky top-0 z-20">
                  <tr>
                    <th rowSpan={2} className={`${headCls} sticky left-0 z-30 w-[34px] min-w-[34px]`}>SL</th>
                    <th rowSpan={2} className={`${headCls}`}>Party</th>
                    <th rowSpan={2} className={`${headCls} sticky left-[34px] z-30 min-w-[130px] text-left`}>Equipment</th>
                    <th rowSpan={2} className={headCls}>OMR</th>
                    <th rowSpan={2} className={headCls}>CMR</th>
                    <th rowSpan={2} className={headCls} title="Run hours = CMR − OMR">R/H</th>
                    <th rowSpan={2} className={headCls}>Location</th>
                    <th rowSpan={2} className={headCls}>Type of work</th>
                    {eqMats.length > 0 && <th colSpan={eqMats.length + 1} className={headCls}>Material (trips)</th>}
                    <th rowSpan={2} className={headCls} title="Deviation = shift hours − R/H">Devi&shy;ation</th>
                    {lossCols.length > 0 && <th colSpan={lossCols.length + 1} className={headCls}>Loss hours</th>}
                    <th rowSpan={2} className={headCls}>Remark</th>
                  </tr>
                  <tr>
                    {eqMats.map((c) => <th key={c.code} className={`${headCls} text-[10.5px]`}>{c.label}</th>)}
                    {eqMats.length > 0 && <th className={`${headCls} text-[10.5px]`}>Total</th>}
                    {lossCols.map((c) => (
                      <th key={c.code} title={`${c.label}${c.loss_type ? ` — ${c.loss_type}` : ""}`}
                          className={`${headCls} p-0 text-[10px] ${isUncontrollable(c.loss_type) ? "!bg-[#d9d9d9]" : "!bg-[#f8cbad]"}`}>
                        <span className="[writing-mode:vertical-rl] rotate-180 inline-block h-[132px] leading-[1.15] py-1 break-words">{c.label}</span>
                      </th>
                    ))}
                    {lossCols.length > 0 && <th className={`${headCls} text-[10.5px]`}>Total</th>}
                  </tr>
                </thead>
                <tbody>
                  {eqUnits.map((u, r) => {
                    const run = runOf(u.unit_id);
                    const dev = run != null ? Math.round((shiftHours - run) * 100) / 100 : null;
                    const lt = lossTotal(u.unit_id);
                    const off = dev != null && hasLoss(u.unit_id) && Math.abs(lt - dev) > tol;
                    return (
                      <tr key={u.unit_id} className={!u.is_active ? "opacity-60" : ""}>
                        <td className={`${gl} sticky left-0 z-10 bg-white text-center text-[#595959]`}>{r + 1}</td>
                        {/* Party: the Equipment 360 party (units() reads it live), not typed here. */}
                        <td className={`${gl} px-1.5 text-[#404040] whitespace-nowrap`} style={{ minWidth: 104 }}>{u.party ?? ""}</td>
                        <td className={`${gl} sticky left-[34px] z-10 bg-white px-1.5 font-semibold text-navy whitespace-nowrap`}
                            title={u.asset_ref ? `Equipment 360: ${u.asset_ref}` : "Not linked to the Equipment master"}>{u.name}</td>
                        {input("E", r, 0, u)}
                        {input("E", r, 1, u)}
                        <td className={calcCls}>{run != null ? fmt(run) : ""}</td>
                        {input("E", r, 2, u)}
                        {input("E", r, 3, u)}
                        {eqMats.map((_, i) => input("E", r, 4 + i, u))}
                        {eqMats.length > 0 && <td className={`${calcCls} font-bold`}>{matTotal(u.unit_id, eqMats) || ""}</td>}
                        <td className={calcCls}>{dev != null ? fmt(dev, 2) : ""}</td>
                        {lossCols.map((_, i) => input("E", r, eqLossBase + i, u))}
                        {lossCols.length > 0 && (
                          <td className={`${calcCls} font-bold ${off ? "!bg-[#fde2e2] text-danger" : hasLoss(u.unit_id) && dev != null ? "!bg-[#e2f0d9] text-[#1e5c38]" : ""}`}
                              title={off ? `Losses ${fmt(lt, 2)} h ≠ deviation ${fmt(dev!, 2)} h` : undefined}>
                            {hasLoss(u.unit_id) ? fmt(lt, 2) : ""}
                          </td>
                        )}
                        {input("E", r, eqLossBase + lossCols.length, u)}
                      </tr>
                    );
                  })}
                  {/* Totals row */}
                  <tr className="font-bold">
                    <td className={`${gl} sticky left-0 z-10 bg-[#ddebf7]`} />
                    <td className={`${gl} bg-[#ddebf7]`} />
                    <td className={`${gl} sticky left-[34px] z-10 bg-[#ddebf7] px-1.5 text-navy`}>TOTAL</td>
                    <td className={`${gl} bg-[#ddebf7]`} /><td className={`${gl} bg-[#ddebf7]`} />
                    <td className={`${calcCls} !bg-[#ddebf7]`}>{fmt(eqUnits.reduce((a, u) => a + (runOf(u.unit_id) ?? 0), 0))}</td>
                    <td className={`${gl} bg-[#ddebf7]`} /><td className={`${gl} bg-[#ddebf7]`} />
                    {eqMats.map((c) => (
                      <td key={c.code} className={`${calcCls} !bg-[#ddebf7]`}>
                        {eqUnits.reduce((a, u) => a + (num(u.unit_id, `m:${c.code}`) ?? 0), 0) || ""}
                      </td>
                    ))}
                    {eqMats.length > 0 && <td className={`${calcCls} !bg-[#ddebf7]`}>{eqUnits.reduce((a, u) => a + matTotal(u.unit_id, eqMats), 0) || ""}</td>}
                    <td className={`${gl} bg-[#ddebf7]`} />
                    {lossCols.map((c) => {
                      const t = eqUnits.reduce((a, u) => a + (num(u.unit_id, `l:${c.code}`) ?? 0), 0);
                      return <td key={c.code} className={`${calcCls} !bg-[#ddebf7] text-[11px]`}>{t ? fmt(t, 2) : ""}</td>;
                    })}
                    {lossCols.length > 0 && <td className={`${calcCls} !bg-[#ddebf7]`}>{fmt(eqUnits.reduce((a, u) => a + lossTotal(u.unit_id), 0), 2)}</td>}
                    <td className={`${gl} bg-[#ddebf7]`} />
                  </tr>
                </tbody>
              </table>
            </div>

            {/* ── dumper block ───────────────────────────────────────────── */}
            {dmUnits.length > 0 && (
              <div ref={dmGrid} className="isolate max-h-[50vh] overflow-auto border-l border-t border-[#bfbfbf] inline-block max-w-full align-top">
                <table className="border-separate border-spacing-0 text-[12px] bg-white">
                  <thead className="sticky top-0 z-20">
                    <tr>
                      <th className={`${headCls} sticky left-0 z-30 w-[34px] min-w-[34px]`}>SL</th>
                      <th className={`${headCls} sticky left-[34px] z-30 min-w-[170px] text-left`}>Dumper</th>
                      <th className={headCls}>OMR</th>
                      <th className={headCls}>CMR</th>
                      <th className={headCls} title="CMR − OMR">Run</th>
                      {dmMats.map((c) => <th key={c.code} className={`${headCls} text-[10.5px]`}>{c.label}</th>)}
                      <th className={headCls}>Total</th>
                    </tr>
                  </thead>
                  <tbody>
                    {dmUnits.map((u, r) => {
                      const run = runOf(u.unit_id);
                      return (
                        <tr key={u.unit_id} className={!u.is_active ? "opacity-60" : ""}>
                          <td className={`${gl} sticky left-0 z-10 bg-white text-center text-[#595959]`}>{r + 1}</td>
                          <td className={`${gl} sticky left-[34px] z-10 bg-white px-1.5 font-semibold text-navy whitespace-nowrap`}
                              title={[u.party, u.asset_ref ? `Equipment 360: ${u.asset_ref}` : null].filter(Boolean).join(" · ") || undefined}>
                            {u.name}{u.party && <span className="ml-1 text-[10px] font-normal text-[#7f7f7f]">{u.party}</span>}
                          </td>
                          {input("D", r, 0, u)}
                          {input("D", r, 1, u)}
                          <td className={calcCls}>{run != null ? fmt(run) : ""}</td>
                          {dmMats.map((_, i) => input("D", r, 2 + i, u))}
                          <td className={`${calcCls} font-bold`}>{matTotal(u.unit_id, dmMats) || ""}</td>
                        </tr>
                      );
                    })}
                    <tr className="font-bold">
                      <td className={`${gl} sticky left-0 z-10 bg-[#ddebf7]`} />
                      <td className={`${gl} sticky left-[34px] z-10 bg-[#ddebf7] px-1.5 text-navy`}>TOTAL</td>
                      <td className={`${gl} bg-[#ddebf7]`} /><td className={`${gl} bg-[#ddebf7]`} />
                      <td className={`${calcCls} !bg-[#ddebf7]`}>{fmt(dmUnits.reduce((a, u) => a + (runOf(u.unit_id) ?? 0), 0))}</td>
                      {dmMats.map((c) => (
                        <td key={c.code} className={`${calcCls} !bg-[#ddebf7]`}>
                          {dmUnits.reduce((a, u) => a + (num(u.unit_id, `m:${c.code}`) ?? 0), 0) || ""}
                        </td>
                      ))}
                      <td className={`${calcCls} !bg-[#ddebf7]`}>{dmUnits.reduce((a, u) => a + matTotal(u.unit_id, dmMats), 0) || ""}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            )}

            {/* ── remarks: the sheet's REMARKS:- box, centred under the sheet.
                 Editable per shift; it starts from the fixed line (see baseRep). ── */}
            <div className="flex justify-center pt-4">
              <label className={`block w-full max-w-[640px] rounded-md border shadow-sm px-3 py-2 transition-colors
                                 ${typedRep.remarks != null && typedRep.remarks.trim() !== baseRep("remarks").trim()
                                   ? "bg-[#fff8d6] border-[#e6c35c]" : "bg-white border-[#bfbfbf] focus-within:border-[#217346]"}`}>
                <span className="block font-bold text-[12px] text-[#0b2545] tracking-wide">REMARKS:-</span>
                <textarea value={rep("remarks")} disabled={!canEdit} maxLength={4000}
                          rows={Math.min(8, Math.max(2, rep("remarks").split("\n").length + Math.floor(rep("remarks").length / 85)))}
                          onChange={(e) => setTypedRep((p) => ({ ...p, remarks: e.target.value }))}
                          className="block w-full mt-0.5 bg-transparent text-[12px] font-bold text-navy outline-none resize-none" />
              </label>
            </div>

            <datalist id="dsr-parties">{f.suggest.parties.map((x) => <option key={x} value={x} />)}</datalist>
            <datalist id="dsr-locations">{f.suggest.locations.map((x) => <option key={x} value={x} />)}</datalist>
            <datalist id="dsr-work">{f.suggest.work_types.map((x) => <option key={x} value={x} />)}</datalist>

            <p className="text-[10.5px] text-txt-muted">
              Click a cell and type · <b>Enter</b> down · <b>Tab</b> right · arrows move · <b>Ctrl+V</b> pastes a block copied from Excel ·
              {" "}<b>Ctrl+D</b> copies the cell above · <b>Esc</b> undoes the cell · <b>Ctrl+S</b> saves.
              {" "}Select many cells by <b>dragging</b>, <b>Shift+click</b> or <b>Shift+arrows</b>, then <b>Ctrl+C</b> / <b>Ctrl+X</b> copy or cut,
              {" "}<b>Delete</b> clears, <b>Ctrl+V</b> pastes (one value fills the whole selection).
              {" "}Grey Equipment OMR hint = previous shift&apos;s CMR. Loss total turns <span className="text-danger font-semibold">red</span> when it does not match the deviation.
              {" "}Loss heads: <span className="px-1 bg-[#f8cbad]">controllable</span> · <span className="px-1 bg-[#d9d9d9]">uncontrollable</span>.
            </p>
          </>
        )}
      </div>

      {problemsNow.length > 0 && (
        <div className="px-4 pb-2">
          <div className="rounded border border-amber-200 bg-amber-50 px-3 py-2 flex items-start gap-2">
            <AlertTriangle size={13} className="text-amber-600 mt-0.5 shrink-0" />
            <p className="text-[11px] text-amber-900">
              Check the red cells: <strong>{problemsNow.slice(0, 5).map((s) => s.replace(/\.$/, "")).join("; ")}</strong>
              {problemsNow.length > 5 ? ` and ${problemsNow.length - 5} more` : ""}.
            </p>
          </div>
        </div>
      )}
      {warnings.length > 0 && (
        <div className="px-4 pb-2">
          <div className="rounded border border-amber-200 bg-amber-50 px-3 py-2">
            <p className="text-[11px] font-semibold text-amber-900 mb-0.5">Saved, but please check:</p>
            <ul className="list-disc pl-4 space-y-0.5">{warnings.map((w) => <li key={w} className="text-[11px] text-amber-900">{w}</li>)}</ul>
          </div>
        </div>
      )}
      {problems.length > 0 && (
        <div className="px-4 pb-2">
          <div className="rounded border border-danger/30 bg-danger/5 px-3 py-2">
            <ul className="list-disc pl-4 space-y-0.5">{problems.map((p) => <li key={p} className="text-[11px] text-danger">{p}</li>)}</ul>
          </div>
        </div>
      )}

      {/* ── footer ───────────────────────────────────────────────────────── */}
      <div className="px-4 py-3 border-t border-border-light bg-bg-soft flex items-center gap-3 flex-wrap">
        <div className="text-[11px] text-txt-muted">
          {done != null ? (
            <span className="text-success font-semibold inline-flex items-center gap-1"><Check size={12} /> {done}</span>
          ) : changes > 0 ? (
            <span className="font-semibold text-[#9c6500]">{changes} unsaved change{changes === 1 ? "" : "s"} (yellow cells)</span>
          ) : f?.entered ? (
            <>Saved{f.last_edited_at ? ` · last edited ${stamp(f.last_edited_at)}${f.last_edited_by ? ` by ${f.last_edited_by}` : ""}` : ""}</>
          ) : f ? "Not entered yet" : ""}
          {!canEdit && <span className="ml-2 text-amber-700">Read only — you may view this report but not change it.</span>}
        </div>
        <div className="ml-auto flex items-center gap-2">
          <button onClick={resetSheet} disabled={!canReset}
                  title="Empty every cell of this shift's sheet — nothing is deleted until you press Save"
                  className="px-3 py-1.5 rounded border border-[#e0a3a3] text-[12px] font-semibold text-[#b42318] hover:bg-[#fdecec]
                             disabled:opacity-40 disabled:cursor-not-allowed inline-flex items-center gap-1.5">
            <RotateCcw size={12} /> Reset
          </button>
          <button onClick={onClose}
                  className="px-3 py-1.5 rounded border border-border text-[12px] font-semibold text-txt-secondary hover:bg-bg-section">
            {inline ? "Cancel" : "Close"}
          </button>
          <button onClick={() => void save()} disabled={!canSave}
                  className="px-4 py-1.5 rounded bg-[#217346] text-white text-[12px] font-semibold disabled:opacity-40 disabled:cursor-not-allowed
                             hover:bg-[#1a5c38] inline-flex items-center gap-1.5">
            {busy ? <Loader2 size={12} className="animate-spin" /> : <Save size={12} />} Save
          </button>
        </div>
      </div>
    </FormShell>
  );
}

/* ── the machine list (dsr.manage) ──────────────────────────────────────── */
function MachinesPanel({ onChanged, fixedRemark }: { onChanged: () => void | Promise<void>; fixedRemark?: string | null }) {
  const lq = useQuery<{ units: Unit[] }>({
    queryKey: ["daily-shift-report", "units"],
    queryFn: async () => (await api.get("/daily-shift-report/units", { params: { include_inactive: true } })).data,
    staleTime: 10 * 1000,
  });
  // The Equipment master (Equipment 360): a machine goes on the sheet only as one of these.
  const mq = useQuery<{ machines: MasterMachine[] }>({
    queryKey: ["daily-shift-report", "master-machines"],
    queryFn: async () => (await api.get("/daily-shift-report/master-machines")).data,
    staleTime: 10 * 1000,
  });
  const [section, setSection] = useState<"EQUIPMENT" | "DUMPER" | "LOCATIONS" | "REMARK">("EQUIPMENT");
  const [draft, setDraft] = useState({ asset_id: "" });
  const [edit, setEdit] = useState<Record<number, { asset_id?: string; sort_order?: string }>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string[]>([]);

  const list = (lq.data?.units ?? []).filter((u) => u.section === section);
  const machines = useMemo(() => mq.data?.machines ?? [], [mq.data]);
  const byId = useMemo(() => new Map(machines.map((m) => [m.asset_id, m])), [machines]);
  const unlinked = list.filter((u) => u.is_active && u.asset_id == null).length;
  /** The picker for one row: machines still in the fleet and not on another
   *  row of the sheet, grouped by type — plus the row's own machine. */
  const options = (own: number | null | undefined, unitId: number | null) => {
    const groups = new Map<string, MasterMachine[]>();
    for (const m of machines) {
      const mine = own != null && m.asset_id === own;
      if (!mine && (!m.in_fleet || (m.on_sheet && m.on_sheet.unit_id !== unitId))) continue;
      const g = m.type_name ?? "Other";
      groups.set(g, [...(groups.get(g) ?? []), m]);
    }
    return [...groups.entries()].map(([g, ms]) => (
      <optgroup key={g} label={g}>
        {ms.map((m) => (
          <option key={m.asset_id} value={m.asset_id}>
            {m.label}{m.fleet_code && m.fleet_code !== m.label ? ` · ${m.fleet_code}` : ""} · {m.owner ?? "—"}
            {m.asset_ref ? ` · ${m.asset_ref}` : ""}{m.in_fleet ? "" : ` (${m.status.toLowerCase()})`}
          </option>
        ))}
      </optgroup>
    ));
  };
  const run = async (key: string, fn: () => Promise<unknown>) => {
    setBusy(key); setErr([]);
    try { await fn(); await lq.refetch(); await mq.refetch(); await onChanged(); }
    catch (e) { setErr(apiProblem(e, "The change was not saved.")); }
    finally { setBusy(null); }
  };
  const add = () => run("add", async () => {
    // Name and party are the Equipment master's: only the machine is sent.
    await api.post("/daily-shift-report/units", { section, asset_id: Number(draft.asset_id) });
    setDraft({ asset_id: "" });
  });
  const draftM = draft.asset_id ? byId.get(Number(draft.asset_id)) : undefined;
  const saveRow = (u: Unit) => {
    const e = edit[u.unit_id];
    if (!e) return;
    const body: Record<string, unknown> = {};
    if (e.asset_id) body.asset_id = Number(e.asset_id);
    if (e.sort_order != null) body.sort_order = e.sort_order;
    void run(`u${u.unit_id}`, async () => {
      await api.patch(`/daily-shift-report/units/${u.unit_id}`, body);
      setEdit((p) => { const n = { ...p }; delete n[u.unit_id]; return n; });
    });
  };
  const fld = "w-full px-1.5 py-1 border border-[#d4d4d4] rounded text-[11.5px] outline-none focus:border-[#217346]";

  return (
    <div className="px-4 py-3 border-b border-border-light bg-bg-section/40">
      <div className="flex items-center gap-2 mb-2">
        <span className="font-bold text-[12px] text-navy">Lists</span>
        {(["EQUIPMENT", "DUMPER", "LOCATIONS", "REMARK"] as const).map((s) => (
          <button key={s} type="button" onClick={() => { setSection(s); setErr([]); }}
                  className={`px-2.5 py-0.5 rounded border text-[11px] font-semibold ${section === s ? "bg-[#217346] text-white border-[#217346]" : "bg-white text-navy border-border"}`}>
            {s === "EQUIPMENT" ? "Equipment" : s === "DUMPER" ? "Dumpers" : s === "LOCATIONS" ? "Locations" : "Remark"}
          </button>
        ))}
        <span className="text-[10.5px] text-txt-muted">
          {section === "LOCATIONS"
            ? "The Location column takes only these names. A location is never deleted — retire it and it leaves the dropdown, but filed shifts keep it."
            : section === "REMARK"
            ? "The REMARKS:- line shown under every shift and printed in the Excel download."
            : <>Every machine is picked from the Equipment master — one not there must be registered in Equipment 360 first.
                Name and party come from Equipment 360 (nickname, and supplier or hiring contractor) — change them there.
                A machine is never deleted — retire it and it leaves the sheet, but its filed shifts keep it.</>}
        </span>
      </div>
      {(section === "EQUIPMENT" || section === "DUMPER") && unlinked > 0 && (
        <p className="mb-2 text-[11px] text-amber-800 bg-amber-50 border border-amber-200 rounded px-2 py-1">
          {unlinked} machine{unlinked === 1 ? " is" : "s are"} not linked to the Equipment master yet (amber below). Pick each one&apos;s machine and press Save.
        </p>
      )}
      {section === "REMARK" ? <RemarkEditor value={fixedRemark} onChanged={onChanged} />
        : section === "LOCATIONS" ? <LocationsList onChanged={onChanged} /> : <>
      {err.length > 0 && <ul className="mb-2 list-disc pl-4">{err.map((x) => <li key={x} className="text-[11px] text-danger">{x}</li>)}</ul>}
      {lq.isLoading ? (
        <p className="text-[11px] text-txt-muted"><Loader2 size={11} className="animate-spin inline mr-1.5" />Reading…</p>
      ) : (
        <div className="max-h-64 overflow-auto border border-[#d4d4d4] bg-white">
          <table className="w-full text-[11.5px]">
            <thead className="sticky top-0 bg-[#9bc2e6] text-[#0b2545]">
              <tr>
                <th className="px-1.5 py-1 text-left w-[60px]">Order</th>
                <th className="px-1.5 py-1 text-left w-[380px]">Equipment master</th>
                <th className="px-1.5 py-1 text-left">Name on the sheet</th>
                <th className="px-1.5 py-1 text-left w-[160px]">Party</th>
                <th className="px-1.5 py-1 w-[150px]" />
              </tr>
            </thead>
            <tbody>
              {list.map((u) => {
                const e = edit[u.unit_id] ?? {};
                const set = (k: keyof typeof e, v: string) => setEdit((p) => ({ ...p, [u.unit_id]: { ...p[u.unit_id], [k]: v } }));
                // What the sheet will show: the picked machine's master values (live).
                const picked = e.asset_id ? byId.get(Number(e.asset_id)) : undefined;
                const linked = u.asset_id != null || !!picked;
                return (
                  <tr key={u.unit_id} className={`border-t border-[#eee] ${u.is_active ? "" : "opacity-50"}`}>
                    <td className="px-1.5 py-0.5"><input className={fld} value={e.sort_order ?? String(u.sort_order)} onChange={(x) => set("sort_order", x.target.value)} /></td>
                    <td className="px-1.5 py-0.5">
                      <select className={`${fld} ${(e.asset_id ?? u.asset_id) == null || (e.asset_id ?? String(u.asset_id ?? "")) === "" ? "bg-amber-50 border-amber-300" : "bg-white"}`}
                              value={e.asset_id ?? (u.asset_id != null ? String(u.asset_id) : "")}
                              title={u.asset_id != null ? byId.get(u.asset_id)?.registration_no ?? undefined : "Not linked to the Equipment master"}
                              onChange={(x) => set("asset_id", x.target.value)}>
                        {u.asset_id == null && <option value="">— not linked — pick the machine</option>}
                        {options(u.asset_id, u.unit_id)}
                      </select>
                    </td>
                    <td className="px-1.5 py-0.5 font-semibold text-[#0b2545]">
                      {picked ? picked.label : u.name}
                      {!linked && <span className="ml-1.5 text-[10px] font-normal text-amber-700">(old sheet name — pick its machine)</span>}
                    </td>
                    <td className="px-1.5 py-0.5 text-[#404040]">{picked ? (picked.owner ?? "—") : (u.party ?? "—")}</td>
                    <td className="px-1.5 py-0.5 text-right whitespace-nowrap">
                      {edit[u.unit_id] && (
                        <button type="button" disabled={busy != null} onClick={() => saveRow(u)}
                                className="mr-1 px-2 py-0.5 rounded bg-[#217346] text-white text-[11px] font-semibold disabled:opacity-40">Save</button>
                      )}
                      <button type="button" disabled={busy != null}
                              onClick={() => void run(`a${u.unit_id}`, () => api.patch(`/daily-shift-report/units/${u.unit_id}`, { is_active: !u.is_active }))}
                              className="px-2 py-0.5 rounded border border-border text-[11px] font-semibold text-navy disabled:opacity-40">
                        {busy === `a${u.unit_id}` ? <Loader2 size={10} className="animate-spin inline" /> : u.is_active ? "Retire" : "Bring back"}
                      </button>
                    </td>
                  </tr>
                );
              })}
              <tr className="border-t border-[#d4d4d4] bg-[#f6faf6]">
                <td className="px-1.5 py-1 text-[10.5px] text-txt-muted">new</td>
                <td className="px-1.5 py-1">
                  <select className={`${fld} bg-white`} value={draft.asset_id} onChange={(x) => setDraft({ asset_id: x.target.value })}>
                    <option value="">{mq.isLoading ? "Reading the Equipment master…" : "Pick from the Equipment master…"}</option>
                    {options(null, null)}
                  </select>
                </td>
                <td className="px-1.5 py-1 font-semibold text-[#0b2545]">{draftM?.label ?? <span className="font-normal text-txt-muted">from the master</span>}</td>
                <td className="px-1.5 py-1 text-[#404040]">{draftM ? (draftM.owner ?? "—") : ""}</td>
                <td className="px-1.5 py-1 text-right">
                  <button type="button" disabled={busy != null || !draft.asset_id} onClick={() => void add()}
                          title={draft.asset_id ? undefined : "Pick the machine from the Equipment master first"}
                          className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[#217346] text-white text-[11px] font-semibold disabled:opacity-40">
                    {busy === "add" ? <Loader2 size={10} className="animate-spin" /> : <Plus size={11} />} Add
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      )}
      </>}
    </div>
  );
}

/* ── the Location column's list (migration 153, dsr.manage) ─────────────── */
interface Loc { location_id: number; name: string; sort_order: number; is_active: boolean }
/* ── the sheet's fixed REMARKS:- line (dsr.manage, migration 162) ────────── */
function RemarkEditor({ value, onChanged }: { value?: string | null; onChanged: () => void | Promise<void> }) {
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string[]>([]);
  const [ok, setOk] = useState(false);
  if (value == null) {
    return <p className="text-[11px] text-amber-800">The fixed remark is not set up yet (migration 162).</p>;
  }
  const v = draft ?? value;
  const save = async () => {
    setBusy(true); setErr([]); setOk(false);
    try { await api.patch("/daily-shift-report/fixed-remark", { value: v }); await onChanged(); setDraft(null); setOk(true); }
    catch (e) { setErr(apiProblem(e, "The remark was not saved.")); }
    finally { setBusy(false); }
  };
  return (
    <div className="max-w-[640px]">
      {err.length > 0 && <ul className="mb-2 list-disc pl-4">{err.map((x) => <li key={x} className="text-[11px] text-danger">{x}</li>)}</ul>}
      <textarea value={v} maxLength={4000} rows={3} onChange={(e) => { setDraft(e.target.value); setOk(false); }}
                className="w-full px-2 py-1.5 border border-[#d4d4d4] rounded text-[12px] font-bold text-navy outline-none focus:border-[#217346] bg-white" />
      <div className="mt-1.5 flex items-center gap-2">
        <button type="button" disabled={busy || !v.trim() || v.trim() === value} onClick={() => void save()}
                className="px-3 py-1 rounded bg-[#217346] text-white text-[11px] font-semibold disabled:opacity-40">
          {busy ? "Saving…" : "Save remark"}
        </button>
        {ok && <span className="text-[11px] text-success font-semibold">Saved — every shift now shows this remark.</span>}
      </div>
    </div>
  );
}

function LocationsList({ onChanged }: { onChanged: () => void | Promise<void> }) {
  const lq = useQuery<{ locations: Loc[]; ready: boolean }>({
    queryKey: ["daily-shift-report", "locations"],
    queryFn: async () => (await api.get("/daily-shift-report/locations", { params: { include_inactive: true } })).data,
    staleTime: 10 * 1000,
  });
  const [draft, setDraft] = useState("");
  const [edit, setEdit] = useState<Record<number, { name?: string; sort_order?: string }>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string[]>([]);
  const run = async (key: string, fn: () => Promise<unknown>) => {
    setBusy(key); setErr([]);
    try { await fn(); await lq.refetch(); await onChanged(); }
    catch (e) { setErr(apiProblem(e, "The change was not saved.")); }
    finally { setBusy(null); }
  };
  const fld = "w-full px-1.5 py-1 border border-[#d4d4d4] rounded text-[11.5px] outline-none focus:border-[#217346]";

  if (lq.isLoading) return <p className="text-[11px] text-txt-muted"><Loader2 size={11} className="animate-spin inline mr-1.5" />Reading…</p>;
  if (!lq.data?.ready) {
    return <p className="text-[11px] text-amber-800">The list of locations is not set up yet (migration 153). Until it is, the Location column takes any text.</p>;
  }
  return (
    <>
      {err.length > 0 && <ul className="mb-2 list-disc pl-4">{err.map((x) => <li key={x} className="text-[11px] text-danger">{x}</li>)}</ul>}
      <div className="max-h-64 overflow-auto border border-[#d4d4d4] bg-white max-w-[620px]">
        <table className="w-full text-[11.5px]">
          <thead className="sticky top-0 bg-[#9bc2e6] text-[#0b2545]">
            <tr>
              <th className="px-1.5 py-1 text-left w-[70px]">Order</th>
              <th className="px-1.5 py-1 text-left">Location</th>
              <th className="px-1.5 py-1 w-[150px]" />
            </tr>
          </thead>
          <tbody>
            {lq.data.locations.map((l) => {
              const e = edit[l.location_id];
              const set = (k: "name" | "sort_order", v: string) =>
                setEdit((p) => ({ ...p, [l.location_id]: { ...p[l.location_id], [k]: v } }));
              return (
                <tr key={l.location_id} className={`border-t border-[#eee] ${l.is_active ? "" : "opacity-50"}`}>
                  <td className="px-1.5 py-0.5"><input className={fld} value={e?.sort_order ?? String(l.sort_order)} onChange={(x) => set("sort_order", x.target.value)} /></td>
                  <td className="px-1.5 py-0.5"><input className={fld} value={e?.name ?? l.name} onChange={(x) => set("name", x.target.value)} /></td>
                  <td className="px-1.5 py-0.5 text-right whitespace-nowrap">
                    {e && (
                      <button type="button" disabled={busy != null}
                              onClick={() => void run(`u${l.location_id}`, async () => {
                                await api.patch(`/daily-shift-report/locations/${l.location_id}`, e);
                                setEdit((p) => { const n = { ...p }; delete n[l.location_id]; return n; });
                              })}
                              className="mr-1 px-2 py-0.5 rounded bg-[#217346] text-white text-[11px] font-semibold disabled:opacity-40">Save</button>
                    )}
                    <button type="button" disabled={busy != null}
                            onClick={() => void run(`a${l.location_id}`, () => api.patch(`/daily-shift-report/locations/${l.location_id}`, { is_active: !l.is_active }))}
                            className="px-2 py-0.5 rounded border border-border text-[11px] font-semibold text-navy disabled:opacity-40">
                      {busy === `a${l.location_id}` ? <Loader2 size={10} className="animate-spin inline" /> : l.is_active ? "Retire" : "Bring back"}
                    </button>
                  </td>
                </tr>
              );
            })}
            <tr className="border-t border-[#d4d4d4] bg-[#f6faf6]">
              <td className="px-1.5 py-1 text-[10.5px] text-txt-muted">new</td>
              <td className="px-1.5 py-1"><input className={fld} placeholder="New location name" value={draft} onChange={(x) => setDraft(x.target.value)} /></td>
              <td className="px-1.5 py-1 text-right">
                <button type="button" disabled={busy != null || !draft.trim()}
                        onClick={() => void run("add", async () => { await api.post("/daily-shift-report/locations", { name: draft }); setDraft(""); })}
                        className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[#217346] text-white text-[11px] font-semibold disabled:opacity-40">
                  {busy === "add" ? <Loader2 size={10} className="animate-spin" /> : <Plus size={11} />} Add
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </>
  );
}
