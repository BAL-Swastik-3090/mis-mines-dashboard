"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Check, Clock, Columns3, Download, History, Loader2, Plus, Save, X } from "lucide-react";
import api from "@/lib/api";
import FormShell from "@/components/ui/FormShell";
import { useAuth } from "@/contexts/useAuth";
import HourlyAddColumnDialog, { type Cat, type Loc, type Mat } from "./HourlyAddColumnDialog";
import HourlyColumnsPanel from "./HourlyColumnsPanel";
import HourlyGridEntry, { type GridDay } from "./HourlyGridEntry";

/**
 * One day of the mine's hourly production report — AS THE MINE'S SHEET.
 *
 * The people who fill this in have done it in an Excel sheet every day. So
 * the screen is that sheet, fixed as it is, and it behaves the way Excel
 * behaves:
 *
 *   · the same layout — "Daily Hourly Production Reports", the date top-left,
 *     the day's total top-right, the sheet's fixed columns across, the hours
 *     down, Remarks and KAM at the end, then the A-shift / B-shift / C-shift /
 *     MID DAY / Total rows at the bottom;
 *   · click a cell and type — the old value is replaced; Enter goes down,
 *     Tab goes right, the arrow keys move; Esc puts the cell back;
 *   · Ctrl+V pastes a block copied from Excel, starting at the cell clicked;
 *   · Ctrl+D copies the cell above (Excel's fill-down); Ctrl+S saves.
 *
 * THE COLUMNS ARE FIXED and nobody changes them here: they are the rows of
 * mines_hourly_point (migration 147 holds the sheet's set), the hours are
 * mines_hourly_slot. Nothing on this screen lists either.
 *
 * A blank cell is "not reported"; 0 is "nothing moved". Only what changed is
 * sent, and a cell emptied is cleared.
 *
 * A COLUMN NOT WORKED TODAY is closed with the × on its header and folds to a
 * thin grey strip (as the supervisor hid it in the workbook); clicking the
 * strip opens it again. It is saved for the day at once, and a new day starts
 * with the same columns closed as the last day set. A column with figures
 * cannot be closed. The keys and Excel paste skip closed columns.
 *
 * THE MINE RENAMES AND OPENS COLUMNS (migration 149). Double-click a heading
 * to rename it, as in Excel: the new name holds from this day on, earlier
 * days keep theirs, and the column — every trip under it — stays the same.
 * "+" after the last column adds one: existing columns are offered first, a
 * new one is placed (area, mRL, material) from the portal's lists. Whoever
 * holds hourly.manage reviews the columns, fixes identity and merges
 * duplicates under "Columns".
 */

interface Slot { slot_code: string; label: string; start_time: string; end_time: string; shift_group: string }
interface Point {
  point_id: number; label: string; material: string; is_active: boolean;
  location_name?: string | null; mrl?: string | null; material_name?: string | null;
}
interface DayForm {
  /** "grid": the fixed locations x materials form (migration 205); "sheet": the earlier sheet. */
  layout?: "grid" | "sheet";
  date: string; entered: boolean; last_edited_by: string | null; last_edited_at: string | null;
  slots: Slot[]; points: Point[];
  locations?: Loc[]; materials?: Mat[]; categories?: Cat[];
  trips: { slot_code: string; point_id: number; trips: number }[];
  notes: { slot_code: string; remarks: string | null; kam: string | null }[];
  kam_suggestions: string[]; max_trips: number;
  /** Columns closed for the day (migration 148), and the earlier day the set was carried from. */
  closed_points?: number[]; closed_from?: string | null;
}
interface Edit {
  slot_label: string | null; point_label: string | null; field: string; action: string;
  old_value: string | null; new_value: string | null; entry_id: string; entry_date: string | null;
}

const EDIT = "hourly.edit";
const MANAGE = "hourly.manage";
const identity = (p: Point) =>
  [p.location_name, p.mrl ? `${p.mrl} mRL` : null, p.material_name ?? p.material].filter(Boolean).join(" · ");
/** How the shift totals are labelled, as the workbook labels them. */
const TOTAL_LABEL: Record<string, string> = { A: "A-shift", B: "B-shift", C: "C-shift", MID: "MID DAY" };
const ck = (slot: string, point: number) => `${slot}|${point}`;
const isWhole = (s: string) => /^\d{1,3}$/.test(s);
type Field = "remarks" | "kam";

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
  return [typeof d === "string" ? d : fallback];
}

export default function HourlyProductionEntryModal({
  open, onClose, onSaved, inline,
}: {
  open: boolean;
  /** True on its own screen under Daily Entry Hub. See FormShell. */
  inline?: boolean;
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}) {
  const user = useAuth((s) => s.user);
  const canEdit = !!user?.permissions?.includes(EDIT);
  const canManage = !!user?.permissions?.includes(MANAGE);
  const [adding, setAdding] = useState(false);
  const [showColumns, setShowColumns] = useState(false);
  const [renaming, setRenaming] = useState<{ id: number; text: string } | null>(null);

  const [day, setDay] = useState(today);
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [typedNotes, setTypedNotes] = useState<Record<string, { remarks?: string; kam?: string }>>({});
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const [done, setDone] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  const [showHistory, setShowHistory] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const grid = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setTyped({}); setTypedNotes({}); setProblems([]); setDone(null); setBanner(null); setShowHistory(false); setDownloadError(null);
  }, [day, open]);

  useEffect(() => {
    if (!open || inline) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, inline, onClose]);

  const q = useQuery<DayForm>({
    queryKey: ["hourly-production", day],
    queryFn: async () => (await api.get("/hourly-production", { params: { report_date: day } })).data,
    enabled: open,
    staleTime: 10 * 1000,
  });
  const hist = useQuery<{ history: Edit[] }>({
    queryKey: ["hourly-production", "history", day],
    queryFn: async () => (await api.get("/hourly-production/history", { params: { report_date: day } })).data,
    enabled: open && showHistory,
    staleTime: 10 * 1000,
  });

  /* The saved day as one workbook: a sheet per material tab, plus a summary. */
  const download = useCallback(async () => {
    setDownloading(true); setDownloadError(null);
    try {
      const r = await api.get("/hourly-production/export", { params: { report_date: day }, responseType: "blob" });
      const cd = String(r.headers?.["content-disposition"] ?? "");
      const m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
      const name = m ? decodeURIComponent(m[1]) : `Hourly Production Report ${day}.xlsx`;
      const url = URL.createObjectURL(r.data as Blob);
      const a = document.createElement("a");
      a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
    } catch {
      setDownloadError("The workbook could not be downloaded.");
    } finally {
      setDownloading(false);
    }
  }, [day]);

  const slots = useMemo(() => q.data?.slots ?? [], [q.data]);
  const points = useMemo(() => q.data?.points ?? [], [q.data]);
  const maxTrips = q.data?.max_trips ?? 999;
  const closed = useMemo(() => new Set(q.data?.closed_points ?? []), [q.data]);
  const [toggling, setToggling] = useState<number | null>(null);

  const stored = useMemo(() => {
    const m: Record<string, string> = {};
    for (const t of q.data?.trips ?? []) m[ck(t.slot_code, t.point_id)] = String(t.trips);
    return m;
  }, [q.data]);
  const storedNotes = useMemo(() => {
    const m: Record<string, { remarks: string; kam: string }> = {};
    for (const n of q.data?.notes ?? []) m[n.slot_code] = { remarks: n.remarks ?? "", kam: n.kam ?? "" };
    return m;
  }, [q.data]);

  const cell = useCallback((s: string, p: number) => typed[ck(s, p)] ?? stored[ck(s, p)] ?? "", [typed, stored]);
  const note = useCallback((s: string, f: Field) => typedNotes[s]?.[f] ?? storedNotes[s]?.[f] ?? "", [typedNotes, storedNotes]);
  const num = useCallback((s: string, p: number) => {
    const v = cell(s, p).trim();
    return isWhole(v) ? Number(v) : 0;
  }, [cell]);

  /* The shift groups, in the order their slots come, for the total rows. */
  const groups = useMemo(() => {
    const out: { group: string; codes: string[] }[] = [];
    for (const s of slots) {
      const g = out.find((x) => x.group === s.shift_group);
      if (g) g.codes.push(s.slot_code); else out.push({ group: s.shift_group, codes: [s.slot_code] });
    }
    return out;
  }, [slots]);
  const colSum = useCallback((codes: string[], p: number) => codes.reduce((a, s) => a + num(s, p), 0), [num]);
  const dayTotal = useMemo(() => points.reduce((a, p) => a + colSum(slots.map((s) => s.slot_code), p.point_id), 0),
    [points, slots, colSum]);

  const invalid = useMemo(() => {
    const bad: string[] = [];
    for (const s of slots) for (const p of points) {
      const v = cell(s.slot_code, p.point_id).trim();
      if (v !== "" && (!isWhole(v) || Number(v) > maxTrips)) bad.push(`${p.label}, ${s.label}`);
    }
    return bad;
  }, [slots, points, cell, maxTrips]);

  const cellChanges = useMemo(() => Object.keys(typed).filter((k) => typed[k].trim() !== (stored[k] ?? "")), [typed, stored]);
  const noteChanges = useMemo(() => Object.keys(typedNotes).filter((s) =>
    note(s, "remarks").trim() !== (storedNotes[s]?.remarks ?? "") || note(s, "kam").trim() !== (storedNotes[s]?.kam ?? "")),
  [typedNotes, note, storedNotes]);
  const changes = cellChanges.length + noteChanges.length;
  const canSave = canEdit && !busy && invalid.length === 0 && changes > 0;

  /* Leaving with unsaved typing asks first, as Excel does on close. */
  useEffect(() => {
    if (!changes) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [changes]);

  const save = useCallback(async () => {
    if (!canSave) return;
    setBusy(true); setProblems([]); setDone(null);
    try {
      const cells = cellChanges.map((k) => {
        const [slot_code, p] = k.split("|");
        const v = typed[k].trim();
        return { slot_code, point_id: Number(p), trips: v === "" ? null : Number(v) };
      });
      const notes = noteChanges.map((s) => ({ slot_code: s, remarks: note(s, "remarks").trim() || null, kam: note(s, "kam").trim() || null }));
      const r = await api.post("/hourly-production", { cells, notes }, { params: { report_date: day } });
      setDone(r.data?.action === "unchanged" ? "Nothing had changed — nothing was written."
        : `Saved — ${r.data?.changes} change${r.data?.changes === 1 ? "" : "s"}.`);
      setTyped({}); setTypedNotes({}); setBanner(null);
      await q.refetch();
      if (showHistory) await hist.refetch();
      await onSaved();
    } catch (e) {
      setProblems(apiProblem(e, "The day could not be saved."));
    } finally {
      setBusy(false);
    }
  }, [canSave, cellChanges, noteChanges, typed, note, day, q, hist, showHistory, onSaved]);

  /** Close a column for the day, or open it again. Saved at once. */
  const toggleColumn = useCallback(async (p: Point, close: boolean) => {
    if (!canEdit || toggling != null) return;
    if (close && slots.some((s) => cell(s.slot_code, p.point_id).trim() !== "")) {
      setProblems([`${p.label} has figures on this day, so it cannot be closed. Clear its cells first.`]);
      return;
    }
    setToggling(p.point_id); setProblems([]); setDone(null);
    try {
      await api.post("/hourly-production/closed", { point_id: p.point_id, closed: close }, { params: { report_date: day } });
      await q.refetch();
      if (showHistory) await hist.refetch();
    } catch (e) {
      setProblems(apiProblem(e, "The column could not be changed."));
    } finally {
      setToggling(null);
    }
  }, [canEdit, toggling, slots, cell, day, q, hist, showHistory]);

  /** A heading renamed from this day on (Excel: double-click the cell). */
  const commitRename = useCallback(async () => {
    if (!renaming) return;
    const p = points.find((x) => x.point_id === renaming.id);
    const text = renaming.text.trim();
    setRenaming(null);
    if (!p || !text || text === p.label) return;
    setToggling(p.point_id); setProblems([]); setDone(null);
    try {
      await api.post(`/hourly-production/points/${p.point_id}/rename`, { label: text }, { params: { report_date: day } });
      await q.refetch();
      if (showHistory) await hist.refetch();
    } catch (e) {
      setProblems(apiProblem(e, "The column could not be renamed."));
    } finally {
      setToggling(null);
    }
  }, [renaming, points, day, q, hist, showHistory]);

  /* ── spreadsheet keys ────────────────────────────────────────────────── */
  // The editable columns in order: every fixed column, then Remarks, then KAM.
  const colCount = points.length + 2;
  // The columns a cursor or a paste can land in: the open ones.
  const openCols = useMemo(() => {
    const out: number[] = [];
    points.forEach((p, c) => { if (!closed.has(p.point_id)) out.push(c); });
    out.push(points.length, points.length + 1);
    return out;
  }, [points, closed]);
  const focusCell = useCallback((r: number, c: number) => {
    const el = grid.current?.querySelector<HTMLInputElement>(`[data-rc="${r}-${c}"]`);
    if (el) { el.focus(); el.select(); return true; }
    return false;
  }, []);

  const valueAt = useCallback((r: number, c: number): string => {
    const s = slots[r]?.slot_code;
    if (!s) return "";
    if (c < points.length) return cell(s, points[c].point_id);
    return note(s, c === points.length ? "remarks" : "kam");
  }, [slots, points, cell, note]);

  const setAt = useCallback((r: number, c: number, v: string) => {
    const s = slots[r]?.slot_code;
    if (!s || c < 0 || c >= colCount) return;
    if (c < points.length) {
      setTyped((prev) => ({ ...prev, [ck(s, points[c].point_id)]: v }));
    } else {
      const f: Field = c === points.length ? "remarks" : "kam";
      setTypedNotes((prev) => ({ ...prev, [s]: { ...prev[s], [f]: v } }));
    }
  }, [slots, points, colCount]);

  function onKey(e: React.KeyboardEvent<HTMLInputElement>, r: number, c: number, isText: boolean) {
    const el = e.currentTarget;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); void save(); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "d") {
      e.preventDefault();
      if (r > 0) setAt(r, c, valueAt(r - 1, c));
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      const s = slots[r].slot_code;
      if (c < points.length) setTyped((p) => { const n = { ...p }; delete n[ck(s, points[c].point_id)]; return n; });
      else {
        const f: Field = c === points.length ? "remarks" : "kam";
        setTypedNotes((p) => ({ ...p, [s]: { ...p[s], [f]: undefined } }));
      }
      return;
    }
    const atStart = el.selectionStart === 0 && el.selectionEnd === 0;
    const atEnd = el.selectionStart === el.value.length;
    const allSel = el.selectionStart === 0 && el.selectionEnd === el.value.length;
    let to: [number, number] | null = null;
    if (e.key === "Enter") to = [e.shiftKey ? r - 1 : r + 1, c];
    else if (e.key === "ArrowDown") to = [r + 1, c];
    else if (e.key === "ArrowUp") to = [r - 1, c];
    else if (e.key === "ArrowRight" && (!isText || atEnd || allSel)) to = [r, openCols[openCols.indexOf(c) + 1] ?? -1];
    else if (e.key === "ArrowLeft" && (!isText || atStart || allSel)) to = [r, openCols[openCols.indexOf(c) - 1] ?? -1];
    if (to && focusCell(to[0], to[1])) e.preventDefault();
  }

  /** A block copied from Excel lands from the clicked cell rightwards and down. */
  function onPaste(e: React.ClipboardEvent<HTMLInputElement>, r: number, c: number) {
    const text = e.clipboardData.getData("text/plain");
    if (!text.includes("\t") && !text.includes("\n")) return;   // one value: let the box take it
    e.preventDefault();
    const rows = text.replace(/\r/g, "").split("\n");
    if (rows.length && rows[rows.length - 1] === "") rows.pop();
    const from = openCols.indexOf(c);
    rows.forEach((line, i) => {
      line.split("\t").forEach((v, j) => {
        const col = openCols[from + j];
        if (r + i < slots.length && from >= 0 && col !== undefined) setAt(r + i, col, v.trim());
      });
    });
    setBanner(`Pasted ${rows.length} row${rows.length === 1 ? "" : "s"} — check the figures, then press Save.`);
  }

  if (!open) return null;

  const isGrid = q.data?.layout === "grid";
  const toolbarEl = (
    <>
      {/* ── toolbar ──────────────────────────────────────────────────────── */}
      <div className="px-4 py-2.5 border-b border-border-light flex items-center gap-2 flex-wrap">
        <Clock size={15} className="text-accent" />
        <span className="font-condensed font-bold text-[13px] text-navy tracking-widest uppercase">Enter Hourly Production</span>
        <div className="ml-auto flex items-center gap-2">
          {downloadError && <span className="text-[11px] text-danger">{downloadError}</span>}
          {q.data && (
            <button type="button" onClick={() => void download()} disabled={downloading}
                    title={isGrid ? "Download this day as one Excel file: a sheet for each material tab, and a summary. Built from what is saved."
                      : "Download this day as an Excel file. Built from what is saved."}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded border border-border bg-white text-[12px]
                               font-semibold text-navy hover:bg-bg-section disabled:opacity-50">
              {downloading ? <Loader2 size={13} className="animate-spin" /> : <Download size={13} />} Download Excel
            </button>
          )}
          {canManage && !isGrid && (
            <button type="button" onClick={() => setShowColumns((v) => !v)} aria-expanded={showColumns}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded border border-border bg-white text-[12px]
                               font-semibold text-navy hover:bg-bg-section">
              <Columns3 size={13} /> {showColumns ? "Hide columns" : "Columns"}
            </button>
          )}
          {q.data?.entered && (
            <button type="button" onClick={() => setShowHistory((v) => !v)} aria-expanded={showHistory}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded border border-border bg-white text-[12px]
                               font-semibold text-navy hover:bg-bg-section">
              <History size={13} /> {showHistory ? "Hide changes" : "Change history"}
            </button>
          )}
          {!inline && (
            <button onClick={onClose} aria-label="Close" className="p-1 rounded hover:bg-bg-section text-txt-muted hover:text-navy">
              <X size={16} />
            </button>
          )}
        </div>
      </div>
    </>
  );
  const historyEl = (
    <>
      {showHistory && (
        <div className="px-4 py-2.5 border-b border-border-light bg-bg-section/40">
          {hist.isLoading ? (
            <p className="text-[11px] text-txt-muted"><Loader2 size={11} className="animate-spin inline mr-1.5" />Reading the log…</p>
          ) : !hist.data?.history?.length ? (
            <p className="text-[11px] text-txt-muted">No edits recorded for this day.</p>
          ) : (
            <ul className="space-y-1 max-h-52 overflow-y-auto">
              {hist.data.history.map((h, i) => {
                const where = [h.slot_label, h.point_label ?? h.field.toLowerCase()].filter(Boolean).join(" · ");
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
    </>
  );

  if (isGrid && q.data) {
    return (
      <FormShell inline={inline} maxW="max-w-7xl" label="Enter hourly production" onClose={onClose}>
        {toolbarEl}
        {historyEl}
        <HourlyGridEntry
          data={q.data as unknown as GridDay} day={day} setDay={setDay} canEdit={canEdit} inline={inline} onClose={onClose}
          onSaved={async () => { await q.refetch(); if (showHistory) await hist.refetch(); await onSaved(); }}
        />
      </FormShell>
    );
  }

  /* ── look: Excel's gridlines, a green outline on the cell you are in ── */
  const gl = "border-r border-b border-[#d4d4d4]";
  const inp = "w-full h-full bg-transparent px-1 py-[3px] outline-none focus:bg-white focus:outline-2 focus:outline-[#217346] focus:-outline-offset-2 disabled:text-txt-secondary";
  // The sheet's header row: bold, centred, on the light blue the mine uses.
  const headCls = "sticky top-0 z-20 bg-[#9bc2e6] border-r border-b border-[#7f9db9] align-middle text-center font-bold text-[#0b2545]";

  return (
    <FormShell inline={inline} maxW="max-w-7xl" label="Enter hourly production" onClose={onClose}>
      {toolbarEl}
      {historyEl}

      {showColumns && canManage && (
        <HourlyColumnsPanel onChanged={async () => { await q.refetch(); }} />
      )}

      {banner && (
        <div className="px-4 pt-2.5">
          <p className="rounded border border-[#217346]/40 bg-[#e8f0e8] px-3 py-1.5 text-[11.5px] text-[#1e5c38]">{banner}</p>
        </div>
      )}

      {/* ── the sheet ────────────────────────────────────────────────────── */}
      <div className="p-3">
        {/* Row 1 of the workbook: date, title, total */}
        <div className="flex items-stretch border border-[#bfbfbf] bg-white text-[13px]">
          <label className="flex items-center gap-1 px-2 border-r border-[#bfbfbf] font-bold text-navy whitespace-nowrap">
            Dt:-
            <input type="date" value={day} max={today()} onChange={(e) => setDay(e.target.value)}
                   className="px-1 py-1 font-bold text-navy bg-transparent outline-none focus:outline-2 focus:outline-[#217346]" />
          </label>
          <div className="flex-1 text-center py-1.5 font-bold text-navy tracking-wide">Daily Hourly Production Reports</div>
          {closed.size > 0 && (
            <div className="px-3 py-1.5 border-l border-[#bfbfbf] text-[11.5px] text-[#595959] whitespace-nowrap"
                 title="Columns closed for this day. Click a grey strip to open one again.">
              {closed.size} column{closed.size === 1 ? "" : "s"} closed
              {q.data?.closed_from && <> · same as {new Date(q.data.closed_from + "T00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" })}</>}
            </div>
          )}
          <div className="px-3 py-1.5 border-l border-[#bfbfbf] font-mono font-bold text-navy whitespace-nowrap" title="Total trips of the day">
            {dayTotal.toLocaleString("en-IN")}
          </div>
        </div>

        <div ref={grid} className="max-h-[66vh] overflow-auto border-l border-[#bfbfbf]">
          {q.isLoading ? (
            <div className="py-10 text-center text-[12px] text-txt-muted"><Loader2 size={16} className="animate-spin inline mr-2" />Opening the sheet…</div>
          ) : q.isError ? (
            <p className="px-4 py-6 text-[12px] text-danger">The sheet could not be opened. {String((q.error as Error)?.message ?? "")}</p>
          ) : points.length === 0 ? (
            <p className="px-4 py-6 text-[12px] text-txt-muted">The sheet&apos;s columns have not been set up yet.</p>
          ) : (
            <table className="border-separate border-spacing-0 text-[12px] bg-white">
              <thead>
                <tr>
                  <th className={`${headCls} left-0 z-30 w-[118px] min-w-[118px]`} />
                  {points.map((p) => closed.has(p.point_id) ? (
                    <th key={p.point_id} className={`${headCls} !bg-[#d9d9d9] w-[22px] min-w-[22px] max-w-[22px] p-0`}>
                      <button type="button" disabled={!canEdit || toggling != null} onClick={() => void toggleColumn(p, false)}
                              title={canEdit ? `${p.label} — closed today. Click to open it.` : `${p.label} — closed today`}
                              aria-label={`Open ${p.label}`}
                              className="w-full h-full min-h-[64px] flex items-center justify-center text-[9.5px] font-semibold text-[#595959]
                                         uppercase hover:bg-[#c8c8c8] disabled:cursor-default">
                        {toggling === p.point_id ? <Loader2 size={10} className="animate-spin" />
                          : <span className="[writing-mode:vertical-rl] rotate-180 whitespace-nowrap overflow-hidden max-h-[90px]">{p.label}</span>}
                      </button>
                    </th>
                  ) : (
                    <th key={p.point_id} title={`${p.label}${identity(p) ? `\n${identity(p)}` : ""}${canEdit ? "\nDouble-click to rename" : ""}`}
                        onDoubleClick={() => { if (canEdit && toggling == null) setRenaming({ id: p.point_id, text: p.label }); }}
                        className={`${headCls} group w-[80px] min-w-[80px] max-w-[80px] px-1 py-1.5 text-[11px] leading-tight uppercase`}>
                      {renaming?.id === p.point_id ? (
                        <textarea autoFocus value={renaming.text} rows={3} aria-label={`New name for ${p.label}`}
                                  onChange={(e) => setRenaming({ id: p.point_id, text: e.target.value })}
                                  onFocus={(e) => e.target.select()}
                                  onBlur={() => void commitRename()}
                                  onKeyDown={(e) => {
                                    if (e.key === "Enter") { e.preventDefault(); void commitRename(); }
                                    if (e.key === "Escape") { e.preventDefault(); setRenaming(null); }
                                  }}
                                  className="w-full resize-none bg-white px-1 py-0.5 text-[11px] font-bold text-[#0b2545] uppercase text-center
                                             outline-2 outline-[#217346] leading-tight" />
                      ) : <>
                      {canEdit && (
                        <button type="button" disabled={toggling != null} onClick={() => void toggleColumn(p, true)}
                                title={`Not working today? Close ${p.label} for this day`} aria-label={`Close ${p.label} for this day`}
                                className="absolute top-0.5 right-0.5 w-4 h-4 rounded-sm flex items-center justify-center text-[#0b2545]/50
                                           hover:bg-[#c00000] hover:text-white">
                          {toggling === p.point_id ? <Loader2 size={9} className="animate-spin" /> : <X size={10} strokeWidth={3} />}
                        </button>
                      )}
                      {p.label}
                      </>}
                    </th>
                  ))}
                  {canEdit && (
                    <th className={`${headCls} !bg-[#e2efda] w-[30px] min-w-[30px] p-0`}>
                      <button type="button" onClick={() => setAdding(true)} title="Add a column" aria-label="Add a column"
                              className="w-full h-full min-h-[64px] flex items-center justify-center text-[#217346] hover:bg-[#c6e0b4]">
                        <Plus size={16} strokeWidth={3} />
                      </button>
                    </th>
                  )}
                  <th className={`${headCls} min-w-[300px] px-2 text-[11.5px]`}>Remarks</th>
                  <th className={`${headCls} min-w-[170px] px-2 text-[11.5px]`}>KAM</th>
                </tr>
              </thead>
              <tbody>
                {slots.map((s, r) => (
                  <tr key={s.slot_code}>
                    <td className={`sticky left-0 z-10 bg-[#f3f3f3] ${gl} px-2 py-[3px] font-semibold text-navy whitespace-nowrap`}>{s.label}</td>
                    {points.map((p, c) => {
                      if (closed.has(p.point_id)) return <td key={p.point_id} className={`${gl} bg-[#ededed]`} />;
                      const k = ck(s.slot_code, p.point_id);
                      const v = cell(s.slot_code, p.point_id);
                      const bad = v.trim() !== "" && (!isWhole(v.trim()) || Number(v) > maxTrips);
                      const moved = typed[k] !== undefined && typed[k].trim() !== (stored[k] ?? "");
                      return (
                        <td key={p.point_id} className={`${gl} p-0 ${bad ? "bg-[#fde2e2]" : moved ? "bg-[#fff8d6]" : ""}`}>
                          <input
                            data-rc={`${r}-${c}`} type="text" inputMode="numeric" value={v} disabled={!canEdit}
                            onChange={(e) => setTyped((prev) => ({ ...prev, [k]: e.target.value }))}
                            onKeyDown={(e) => onKey(e, r, c, false)} onPaste={(e) => onPaste(e, r, c)}
                            onFocus={(e) => e.target.select()}
                            aria-label={`${p.label}, ${s.label}`}
                            title={moved && stored[k] !== undefined ? `was ${stored[k]} — not saved yet` : undefined}
                            className={`${inp} text-center font-mono`}
                          />
                        </td>
                      );
                    })}
                    {canEdit && <td className={`${gl} bg-[#f7fbf4]`} />}
                    <td className={`${gl} p-0 ${typedNotes[s.slot_code]?.remarks !== undefined && note(s.slot_code, "remarks") !== (storedNotes[s.slot_code]?.remarks ?? "") ? "bg-[#fff8d6]" : ""}`}>
                      <input data-rc={`${r}-${points.length}`} type="text" value={note(s.slot_code, "remarks")} disabled={!canEdit}
                             onChange={(e) => setAt(r, points.length, e.target.value)}
                             onKeyDown={(e) => onKey(e, r, points.length, true)} onPaste={(e) => onPaste(e, r, points.length)}
                             aria-label={`Remarks, ${s.label}`} className={`${inp} text-[11.5px]`} />
                    </td>
                    <td className={`${gl} p-0 ${typedNotes[s.slot_code]?.kam !== undefined && note(s.slot_code, "kam") !== (storedNotes[s.slot_code]?.kam ?? "") ? "bg-[#fff8d6]" : ""}`}>
                      <input data-rc={`${r}-${points.length + 1}`} type="text" list="hp-kams" value={note(s.slot_code, "kam")} disabled={!canEdit}
                             onChange={(e) => setAt(r, points.length + 1, e.target.value)}
                             onKeyDown={(e) => onKey(e, r, points.length + 1, true)} onPaste={(e) => onPaste(e, r, points.length + 1)}
                             aria-label={`KAM, ${s.label}`} className={`${inp} text-[11.5px]`} />
                    </td>
                  </tr>
                ))}

                {/* The workbook's total rows, under the hours */}
                {[...groups.map((g) => ({ key: g.group, label: TOTAL_LABEL[g.group] ?? g.group, codes: g.codes })),
                  { key: "TOTAL", label: "Total", codes: slots.map((s) => s.slot_code) }].map((t) => {
                  const bg = t.key === "TOTAL" ? "bg-[#c6e0b4]" : "bg-[#fff2cc]";
                  return (
                    <tr key={t.key} className="font-bold text-navy">
                      <td className={`sticky left-0 z-10 ${bg} ${gl} px-2 py-[3px] whitespace-nowrap`}>{t.label}</td>
                      {points.map((p) => closed.has(p.point_id) ? (
                        <td key={p.point_id} className={`bg-[#d9d9d9] ${gl}`} />
                      ) : (
                        <td key={p.point_id} className={`${bg} ${gl} px-1 py-[3px] text-center font-mono`}>{colSum(t.codes, p.point_id)}</td>
                      ))}
                      {canEdit && <td className={`${bg} ${gl}`} />}
                      <td className={`${bg} ${gl} px-2 font-mono`}>
                        {t.codes.reduce((a, code) => a + points.reduce((b, p) => b + num(code, p.point_id), 0), 0)}
                      </td>
                      <td className={`${bg} ${gl}`} />
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
          <datalist id="hp-kams">{(q.data?.kam_suggestions ?? []).map((k) => <option key={k} value={k} />)}</datalist>
        </div>
        <p className="mt-1.5 text-[10.5px] text-txt-muted">
          Click a cell and type · <b>Enter</b> down · <b>Tab</b> right · arrows move · <b>Ctrl+V</b> pastes a block copied from Excel ·
          {" "}<b>Ctrl+D</b> copies the cell above · <b>Esc</b> undoes the cell · <b>Ctrl+S</b> saves.
          {canEdit && <> · <b>×</b> on a heading closes a column not working today; click the grey strip to open it ·
            {" "}<b>double-click</b> a heading to rename it · <b>+</b> adds a column.</>}
        </p>
      </div>

      {invalid.length > 0 && (
        <div className="px-4 pb-2">
          <div className="rounded border border-amber-200 bg-amber-50 px-3 py-2 flex items-start gap-2">
            <AlertTriangle size={13} className="text-amber-600 mt-0.5 shrink-0" />
            <p className="text-[11px] text-amber-900">
              Only whole numbers from 0 to {maxTrips} — check the red cells: <strong>{invalid.slice(0, 6).join("; ")}</strong>
              {invalid.length > 6 ? ` and ${invalid.length - 6} more` : ""}.
            </p>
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

      {adding && (
        <HourlyAddColumnDialog
          day={day} locations={q.data?.locations ?? []} materials={q.data?.materials ?? []} categories={q.data?.categories ?? []}
          onClose={() => setAdding(false)}
          onDone={async () => { setAdding(false); setProblems([]); await q.refetch(); if (showHistory) await hist.refetch(); }}
        />
      )}

      {/* ── footer ───────────────────────────────────────────────────────── */}
      <div className="px-4 py-3 border-t border-border-light bg-bg-soft flex items-center gap-3 flex-wrap">
        <div className="text-[11px] text-txt-muted">
          {done != null ? (
            <span className="text-success font-semibold inline-flex items-center gap-1"><Check size={12} /> {done}</span>
          ) : changes > 0 ? (
            <span className="font-semibold text-[#9c6500]">{changes} unsaved change{changes === 1 ? "" : "s"} (yellow cells)</span>
          ) : q.data?.entered ? (
            <>Saved{q.data.last_edited_at ? ` · last edited ${stamp(q.data.last_edited_at)}${q.data.last_edited_by ? ` by ${q.data.last_edited_by}` : ""}` : ""}</>
          ) : "Not entered yet"}
          {!canEdit && <span className="ml-2 text-amber-700">Read only — you may view this sheet but not change it.</span>}
        </div>
        <div className="ml-auto flex items-center gap-2">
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
