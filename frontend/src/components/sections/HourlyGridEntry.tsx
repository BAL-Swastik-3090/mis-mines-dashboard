"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, Check, ChevronLeft, ChevronRight, Loader2, Save } from "lucide-react";
import api from "@/lib/api";

/**
 * One day of the hourly production report on the mine's FIXED locations.
 *
 * Any of four materials can come from any location at any hour, so the day
 * is one grid per material: pick ORE / OB / SILT / LG along the top, then
 * the hours run down and the fixed locations run across, with an optional
 * mRL under each location. The "additional" locations sit folded behind a
 * button at the end of the row and open by themselves when they carry trips.
 *
 * Both lists come from the server (mines_hourly_grid_location and
 * mines_hourly_grid_material, migration 205); nothing here names a place
 * or a material.
 *
 * It behaves like the sheet it replaces: click and type, Enter goes down,
 * Tab right, arrows move, Ctrl+V pastes a block copied from Excel, Ctrl+D
 * copies the cell above, Esc puts the cell back, Ctrl+S saves. A blank cell
 * is "not reported"; 0 is "nothing moved". Only what changed is sent.
 */

export interface GridSlot { slot_code: string; label: string; shift_group: string }
export interface GridLoc { location_id: number; label: string; is_additional: boolean; location_name?: string | null }
export interface GridMat { code: string; label: string }
export interface GridDay {
  date: string; entered: boolean; last_edited_by: string | null; last_edited_at: string | null;
  slots: GridSlot[];
  grid_locations: GridLoc[]; grid_materials: GridMat[];
  grid_cells: { slot_code: string; location_id: number; material: string; trips: number }[];
  grid_mrl: { location_id: number; material: string; mrl: string }[];
  notes: { slot_code: string; remarks: string | null; kam: string | null }[];
  kam_suggestions: string[]; max_trips: number;
}

const TOTAL_LABEL: Record<string, string> = { A: "A-shift", B: "B-shift", C: "C-shift", MID: "MID DAY" };
const ck = (slot: string, loc: number, mat: string) => `${slot}|${loc}|${mat}`;
const mk = (loc: number, mat: string) => `${loc}|${mat}`;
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

export default function HourlyGridEntry({
  data, day, setDay, canEdit, inline, onClose, onSaved,
}: {
  data: GridDay;
  day: string;
  setDay: (d: string) => void;
  canEdit: boolean;
  inline?: boolean;
  onClose: () => void;
  onSaved: () => Promise<void>;
}) {
  const slots = data.slots;
  const mats = data.grid_materials;
  const maxTrips = data.max_trips ?? 999;
  const [mat, setMat] = useState<string>(mats[0]?.code ?? "");
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [typedMrl, setTypedMrl] = useState<Record<string, string>>({});
  const [typedNotes, setTypedNotes] = useState<Record<string, { remarks?: string; kam?: string }>>({});
  const [openExtra, setOpenExtra] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const [done, setDone] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  const grid = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setTyped({}); setTypedMrl({}); setTypedNotes({}); setProblems([]); setDone(null); setBanner(null); setOpenExtra(false);
  }, [day]);
  useEffect(() => { if (!mats.some((m) => m.code === mat)) setMat(mats[0]?.code ?? ""); }, [mats, mat]);

  const stored = useMemo(() => {
    const m: Record<string, string> = {};
    for (const c of data.grid_cells) m[ck(c.slot_code, c.location_id, c.material)] = String(c.trips);
    return m;
  }, [data]);
  const storedMrl = useMemo(() => {
    const m: Record<string, string> = {};
    for (const x of data.grid_mrl) m[mk(x.location_id, x.material)] = x.mrl ?? "";
    return m;
  }, [data]);
  const storedNotes = useMemo(() => {
    const m: Record<string, { remarks: string; kam: string }> = {};
    for (const n of data.notes) m[n.slot_code] = { remarks: n.remarks ?? "", kam: n.kam ?? "" };
    return m;
  }, [data]);

  const cell = useCallback((s: string, l: number, m: string) => typed[ck(s, l, m)] ?? stored[ck(s, l, m)] ?? "", [typed, stored]);
  const mrlOf = useCallback((l: number, m: string) => typedMrl[mk(l, m)] ?? storedMrl[mk(l, m)] ?? "", [typedMrl, storedMrl]);
  const note = useCallback((s: string, f: Field) => typedNotes[s]?.[f] ?? storedNotes[s]?.[f] ?? "", [typedNotes, storedNotes]);
  const num = useCallback((s: string, l: number, m: string) => {
    const v = cell(s, l, m).trim();
    return isWhole(v) ? Number(v) : 0;
  }, [cell]);

  const main = useMemo(() => data.grid_locations.filter((l) => !l.is_additional), [data]);
  const extra = useMemo(() => data.grid_locations.filter((l) => l.is_additional), [data]);
  /* An additional location with anything in it, in any material, is always shown. */
  const extraInUse = useMemo(() => extra.some((l) => mats.some((m) =>
    mrlOf(l.location_id, m.code) !== "" || slots.some((s) => cell(s.slot_code, l.location_id, m.code).trim() !== ""))),
  [extra, mats, slots, cell, mrlOf]);
  const showExtra = openExtra || extraInUse;
  const cols = useMemo(() => (showExtra ? [...main, ...extra] : main), [showExtra, main, extra]);

  const groups = useMemo(() => {
    const out: { group: string; codes: string[] }[] = [];
    for (const s of slots) {
      const g = out.find((x) => x.group === s.shift_group);
      if (g) g.codes.push(s.slot_code); else out.push({ group: s.shift_group, codes: [s.slot_code] });
    }
    return out;
  }, [slots]);
  const allCodes = useMemo(() => slots.map((s) => s.slot_code), [slots]);
  const sumOf = useCallback((codes: string[], locs: GridLoc[], m: string) =>
    codes.reduce((a, s) => a + locs.reduce((b, l) => b + num(s, l.location_id, m), 0), 0), [num]);
  const matTotal = useCallback((m: string) => sumOf(allCodes, data.grid_locations, m), [sumOf, allCodes, data]);
  const dayTotal = useMemo(() => mats.reduce((a, m) => a + matTotal(m.code), 0), [mats, matTotal]);

  const invalid = useMemo(() => {
    const bad: string[] = [];
    for (const m of mats) for (const s of slots) for (const l of data.grid_locations) {
      const v = cell(s.slot_code, l.location_id, m.code).trim();
      if (v !== "" && (!isWhole(v) || Number(v) > maxTrips)) bad.push(`${m.label} · ${l.label}, ${s.label}`);
    }
    return bad;
  }, [mats, slots, data, cell, maxTrips]);

  const cellChanges = useMemo(() => Object.keys(typed).filter((k) => typed[k].trim() !== (stored[k] ?? "")), [typed, stored]);
  const mrlChanges = useMemo(() => Object.keys(typedMrl).filter((k) => typedMrl[k].trim().toUpperCase() !== (storedMrl[k] ?? "")),
    [typedMrl, storedMrl]);
  const noteChanges = useMemo(() => Object.keys(typedNotes).filter((s) =>
    note(s, "remarks").trim() !== (storedNotes[s]?.remarks ?? "") || note(s, "kam").trim() !== (storedNotes[s]?.kam ?? "")),
  [typedNotes, note, storedNotes]);
  const changes = cellChanges.length + mrlChanges.length + noteChanges.length;
  const canSave = canEdit && !busy && invalid.length === 0 && changes > 0;
  const unsavedIn = useCallback((m: string) =>
    cellChanges.some((k) => k.endsWith(`|${m}`)) || mrlChanges.some((k) => k.endsWith(`|${m}`)), [cellChanges, mrlChanges]);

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
        const [slot_code, l, m] = k.split("|");
        const v = typed[k].trim();
        return { slot_code, location_id: Number(l), material: m, trips: v === "" ? null : Number(v) };
      });
      const mrl = mrlChanges.map((k) => {
        const [l, m] = k.split("|");
        return { location_id: Number(l), material: m, mrl: typedMrl[k].trim() || null };
      });
      const notes = noteChanges.map((s) => ({ slot_code: s, remarks: note(s, "remarks").trim() || null, kam: note(s, "kam").trim() || null }));
      const r = await api.post("/hourly-production", { layout: "grid", cells, mrl, notes }, { params: { report_date: day } });
      setDone(r.data?.action === "unchanged" ? "Nothing had changed — nothing was written."
        : `Saved — ${r.data?.changes} change${r.data?.changes === 1 ? "" : "s"}.`);
      setTyped({}); setTypedMrl({}); setTypedNotes({}); setBanner(null);
      await onSaved();
    } catch (e) {
      setProblems(apiProblem(e, "The day could not be saved."));
    } finally {
      setBusy(false);
    }
  }, [canSave, cellChanges, mrlChanges, noteChanges, typed, typedMrl, note, day, onSaved]);

  /* ── spreadsheet keys: columns are the shown locations, then Remarks, KAM ── */
  const colCount = cols.length + 2;
  const focusCell = useCallback((r: number, c: number) => {
    const el = grid.current?.querySelector<HTMLInputElement>(`[data-rc="${r}-${c}"]`);
    if (el) { el.focus(); el.select(); return true; }
    return false;
  }, []);
  const valueAt = useCallback((r: number, c: number): string => {
    const s = slots[r]?.slot_code;
    if (!s) return "";
    if (c < cols.length) return cell(s, cols[c].location_id, mat);
    return note(s, c === cols.length ? "remarks" : "kam");
  }, [slots, cols, cell, note, mat]);
  const setAt = useCallback((r: number, c: number, v: string) => {
    const s = slots[r]?.slot_code;
    if (!s || c < 0 || c >= colCount) return;
    if (c < cols.length) setTyped((p) => ({ ...p, [ck(s, cols[c].location_id, mat)]: v }));
    else {
      const f: Field = c === cols.length ? "remarks" : "kam";
      setTypedNotes((p) => ({ ...p, [s]: { ...p[s], [f]: v } }));
    }
  }, [slots, cols, colCount, mat]);

  function onKey(e: React.KeyboardEvent<HTMLInputElement>, r: number, c: number, isText: boolean) {
    const el = e.currentTarget;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); void save(); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "d") { e.preventDefault(); if (r > 0) setAt(r, c, valueAt(r - 1, c)); return; }
    if (e.key === "Escape") {
      e.preventDefault();
      const s = slots[r].slot_code;
      if (c < cols.length) setTyped((p) => { const n = { ...p }; delete n[ck(s, cols[c].location_id, mat)]; return n; });
      else {
        const f: Field = c === cols.length ? "remarks" : "kam";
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
    else if (e.key === "ArrowRight" && (!isText || atEnd || allSel)) to = [r, c + 1];
    else if (e.key === "ArrowLeft" && (!isText || atStart || allSel)) to = [r, c - 1];
    if (to && focusCell(to[0], to[1])) e.preventDefault();
  }

  function onPaste(e: React.ClipboardEvent<HTMLInputElement>, r: number, c: number) {
    const text = e.clipboardData.getData("text/plain");
    if (!text.includes("\t") && !text.includes("\n")) return;
    e.preventDefault();
    const rows = text.replace(/\r/g, "").split("\n");
    if (rows.length && rows[rows.length - 1] === "") rows.pop();
    rows.forEach((line, i) => line.split("\t").forEach((v, j) => {
      if (r + i < slots.length && c + j < colCount) setAt(r + i, c + j, v.trim());
    }));
    const m = mats.find((x) => x.code === mat)?.label ?? mat;
    setBanner(`Pasted ${rows.length} row${rows.length === 1 ? "" : "s"} into ${m} — check the figures, then press Save.`);
  }

  /* ── look: as the sheet ── */
  const gl = "border-r border-b border-[#d4d4d4]";
  const inp = "w-full h-full bg-transparent px-1 py-[3px] outline-none focus:bg-white focus:outline-2 focus:outline-[#217346] focus:-outline-offset-2 disabled:text-txt-secondary";
  const headCls = "sticky top-0 z-20 bg-[#9bc2e6] border-r border-b border-[#7f9db9] align-middle text-center font-bold text-[#0b2545]";
  const matLabel = mats.find((m) => m.code === mat)?.label ?? mat;

  return (
    <>
      {banner && (
        <div className="px-4 pt-2.5">
          <p className="rounded border border-[#217346]/40 bg-[#e8f0e8] px-3 py-1.5 text-[11.5px] text-[#1e5c38]">{banner}</p>
        </div>
      )}

      <div className="p-3">
        {/* date, title, day total */}
        <div className="flex items-stretch border border-[#bfbfbf] bg-white text-[13px]">
          <label className="flex items-center gap-1 px-2 border-r border-[#bfbfbf] font-bold text-navy whitespace-nowrap">
            Dt:-
            <input type="date" value={day} max={today()} onChange={(e) => setDay(e.target.value)}
                   className="px-1 py-1 font-bold text-navy bg-transparent outline-none focus:outline-2 focus:outline-[#217346]" />
          </label>
          <div className="flex-1 text-center py-1.5 font-bold text-navy tracking-wide">Daily Hourly Production Reports</div>
          <div className="px-3 py-1.5 border-l border-[#bfbfbf] font-mono font-bold text-navy whitespace-nowrap" title="Total trips of the day, all materials">
            {dayTotal.toLocaleString("en-IN")}
          </div>
        </div>

        {/* one tab per material, with its day total */}
        {/* overflow-x-auto: the material tabs are as many as the mine files
            and together they are wider than a phone, which pushed the whole
            PAGE sideways rather than scrolling themselves. shrink-0 keeps
            each tab its own width instead of squeezing the labels. */}
        <div role="tablist" aria-label="Material" className="flex items-end gap-0.5 border-b border-[#bfbfbf] pt-2 overflow-x-auto">
          {mats.map((m) => {
            const on = m.code === mat;
            return (
              <button key={m.code} type="button" role="tab" aria-selected={on} onClick={() => setMat(m.code)}
                      className={`px-4 py-1.5 rounded-t border border-b-0 text-[12px] font-bold tracking-wide inline-flex items-center gap-2 shrink-0
                                  ${on ? "bg-[#9bc2e6] border-[#7f9db9] text-[#0b2545]" : "bg-[#f3f3f3] border-[#d4d4d4] text-[#595959] hover:bg-[#e6eef7]"}`}>
                {m.label}
                <span className="font-mono font-semibold text-[11px]">{matTotal(m.code).toLocaleString("en-IN")}</span>
                {unsavedIn(m.code) && <span className="w-1.5 h-1.5 rounded-full bg-[#c98a00]" title="Unsaved changes" />}
              </button>
            );
          })}
        </div>

        <div ref={grid} className="max-h-[64vh] overflow-auto border-l border-[#bfbfbf]">
          <table className="border-separate border-spacing-0 text-[12px] bg-white">
            <thead>
              <tr>
                <th className={`${headCls} left-0 z-30 w-[118px] min-w-[118px] text-[11px]`}>{matLabel}</th>
                {cols.map((l) => {
                  const k = mk(l.location_id, mat);
                  const moved = typedMrl[k] !== undefined && typedMrl[k].trim().toUpperCase() !== (storedMrl[k] ?? "");
                  return (
                    <th key={l.location_id} title={l.location_name && l.location_name !== l.label ? `${l.label}\n${l.location_name}` : l.label}
                        className={`${headCls} w-[78px] min-w-[78px] max-w-[78px] p-0 text-[11px] leading-tight uppercase
                                    ${l.is_additional ? "!bg-[#c9dcef]" : ""}`}>
                      <div className="flex flex-col h-full min-h-[64px]">
                        <div className="flex-1 flex items-center justify-center px-1 pt-1.5 pb-1">{l.label}</div>
                        <input type="text" value={mrlOf(l.location_id, mat)} disabled={!canEdit} placeholder="mRL" maxLength={40}
                               onChange={(e) => setTypedMrl((p) => ({ ...p, [k]: e.target.value }))}
                               aria-label={`${l.label} ${matLabel} mRL`}
                               title="Bench (mRL) for this location and material today — optional"
                               className={`${inp} border-t border-[#7f9db9] text-center text-[10.5px] font-semibold text-[#0b2545]
                                           placeholder:text-[#7f9db9] placeholder:font-normal uppercase
                                           ${moved ? "!bg-[#fff8d6]" : "!bg-[#ddebf7]"}`} />
                      </div>
                    </th>
                  );
                })}
                {extra.length > 0 && (
                  <th className={`${headCls} !bg-[#e2efda] w-[30px] min-w-[30px] p-0`}>
                    <button type="button" disabled={extraInUse} onClick={() => setOpenExtra((v) => !v)}
                            title={extraInUse ? "Additional locations carry trips today, so they stay open"
                              : showExtra ? "Hide the additional locations" : `Show ${extra.length} additional locations`}
                            aria-label={showExtra ? "Hide additional locations" : "Show additional locations"}
                            className="w-full h-full min-h-[64px] flex flex-col items-center justify-center gap-1 text-[#217346] hover:bg-[#c6e0b4]
                                       disabled:cursor-default disabled:hover:bg-transparent">
                      {showExtra ? <ChevronLeft size={15} strokeWidth={3} /> : <ChevronRight size={15} strokeWidth={3} />}
                      {!showExtra && <span className="text-[10px] font-bold">+{extra.length}</span>}
                    </button>
                  </th>
                )}
                <th className={`${headCls} w-[60px] min-w-[60px] px-1 text-[11px]`}>Total</th>
                <th className={`${headCls} min-w-[280px] px-2 text-[11.5px]`}>Remarks</th>
                <th className={`${headCls} min-w-[160px] px-2 text-[11.5px]`}>KAM</th>
              </tr>
            </thead>
            <tbody>
              {slots.map((s, r) => (
                <tr key={s.slot_code}>
                  <td className={`sticky left-0 z-10 bg-[#f3f3f3] ${gl} px-2 py-[3px] font-semibold text-navy whitespace-nowrap`}>{s.label}</td>
                  {cols.map((l, c) => {
                    const k = ck(s.slot_code, l.location_id, mat);
                    const v = cell(s.slot_code, l.location_id, mat);
                    const bad = v.trim() !== "" && (!isWhole(v.trim()) || Number(v) > maxTrips);
                    const moved = typed[k] !== undefined && typed[k].trim() !== (stored[k] ?? "");
                    /* What the other materials already hold in this hour at this location,
                       saved or still being typed, so a later shift sees it before typing. */
                    const others = mats.filter((m) => m.code !== mat)
                      .map((m) => ({ code: m.code, name: m.label, v: cell(s.slot_code, l.location_id, m.code).trim() }))
                      .filter((o) => o.v !== "" && o.v !== "0");
                    return (
                      <td key={l.location_id} className={`relative ${gl} p-0 ${bad ? "bg-[#fde2e2]" : moved ? "bg-[#fff8d6]" : l.is_additional ? "bg-[#f7fafd]" : ""}`}>
                        {others.length > 0 && (
                          <span className="pointer-events-none absolute left-[2px] top-1/2 -translate-y-1/2 flex flex-col gap-[1px] leading-none"
>
                            {others.map((o) => (
                              <span key={o.code} className="rounded-[3px] bg-[#e4e7eb] px-[3px] py-[1px] text-[9px] font-semibold text-[#5b6470] whitespace-nowrap">
                                {o.name} {o.v}
                              </span>
                            ))}
                          </span>
                        )}
                        <input data-rc={`${r}-${c}`} type="text" inputMode="numeric" value={v} disabled={!canEdit}
                               onChange={(e) => setTyped((p) => ({ ...p, [k]: e.target.value }))}
                               onKeyDown={(e) => onKey(e, r, c, false)} onPaste={(e) => onPaste(e, r, c)}
                               onFocus={(e) => e.target.select()}
                               aria-label={`${matLabel}, ${l.label}, ${s.label}`}
                               title={moved && stored[k] !== undefined ? `was ${stored[k]} — not saved yet`
                                      : others.length ? `Already filled here: ${others.map((o) => `${o.name} ${o.v}`).join(", ")}` : undefined}
                               className={`${inp} text-center font-mono`} />
                      </td>
                    );
                  })}
                  {extra.length > 0 && <td className={`${gl} bg-[#f7fbf4]`} />}
                  <td className={`${gl} bg-[#f3f3f3] px-1 py-[3px] text-center font-mono font-semibold text-navy`}>
                    {sumOf([s.slot_code], data.grid_locations, mat) || ""}
                  </td>
                  <td className={`${gl} p-0 ${typedNotes[s.slot_code]?.remarks !== undefined && note(s.slot_code, "remarks") !== (storedNotes[s.slot_code]?.remarks ?? "") ? "bg-[#fff8d6]" : ""}`}>
                    <input data-rc={`${r}-${cols.length}`} type="text" value={note(s.slot_code, "remarks")} disabled={!canEdit}
                           onChange={(e) => setAt(r, cols.length, e.target.value)}
                           onKeyDown={(e) => onKey(e, r, cols.length, true)} onPaste={(e) => onPaste(e, r, cols.length)}
                           aria-label={`Remarks, ${s.label}`} className={`${inp} text-[11.5px]`} />
                  </td>
                  <td className={`${gl} p-0 ${typedNotes[s.slot_code]?.kam !== undefined && note(s.slot_code, "kam") !== (storedNotes[s.slot_code]?.kam ?? "") ? "bg-[#fff8d6]" : ""}`}>
                    <input data-rc={`${r}-${cols.length + 1}`} type="text" list="hp-grid-kams" value={note(s.slot_code, "kam")} disabled={!canEdit}
                           onChange={(e) => setAt(r, cols.length + 1, e.target.value)}
                           onKeyDown={(e) => onKey(e, r, cols.length + 1, true)} onPaste={(e) => onPaste(e, r, cols.length + 1)}
                           aria-label={`KAM, ${s.label}`} className={`${inp} text-[11.5px]`} />
                  </td>
                </tr>
              ))}

              {[...groups.map((g) => ({ key: g.group, label: TOTAL_LABEL[g.group] ?? g.group, codes: g.codes })),
                { key: "TOTAL", label: "Total", codes: allCodes }].map((t) => {
                const bg = t.key === "TOTAL" ? "bg-[#c6e0b4]" : "bg-[#fff2cc]";
                return (
                  <tr key={t.key} className="font-bold text-navy">
                    <td className={`sticky left-0 z-10 ${bg} ${gl} px-2 py-[3px] whitespace-nowrap`}>{t.label}</td>
                    {cols.map((l) => (
                      <td key={l.location_id} className={`${bg} ${gl} px-1 py-[3px] text-center font-mono`}>{sumOf(t.codes, [l], mat)}</td>
                    ))}
                    {extra.length > 0 && <td className={`${bg} ${gl}`} />}
                    <td className={`${bg} ${gl} px-1 text-center font-mono`}>{sumOf(t.codes, data.grid_locations, mat)}</td>
                    <td className={`${bg} ${gl}`} />
                    <td className={`${bg} ${gl}`} />
                  </tr>
                );
              })}
            </tbody>
          </table>
          <datalist id="hp-grid-kams">{(data.kam_suggestions ?? []).map((k) => <option key={k} value={k} />)}</datalist>
        </div>
        <p className="mt-1.5 text-[10.5px] text-txt-muted">
          Pick the material on the tabs · click a cell and type · <b>Enter</b> down · <b>Tab</b> right · arrows move ·
          {" "}<b>Ctrl+V</b> pastes a block copied from Excel · <b>Ctrl+D</b> copies the cell above · <b>Esc</b> undoes the cell ·
          {" "}<b>Ctrl+S</b> saves. The mRL under a location is optional and kept for that material on this day.
          {extra.length > 0 && <> The <b>+{extra.length}</b> button shows the additional locations.</>}
          {" "}Remarks and KAM are for the hour, the same on every tab.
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

      <div className="px-4 py-3 border-t border-border-light bg-bg-soft flex items-center gap-3 flex-wrap">
        <div className="text-[11px] text-txt-muted">
          {done != null ? (
            <span className="text-success font-semibold inline-flex items-center gap-1"><Check size={12} /> {done}</span>
          ) : changes > 0 ? (
            <span className="font-semibold text-[#9c6500]">{changes} unsaved change{changes === 1 ? "" : "s"} (yellow cells)</span>
          ) : data.entered ? (
            <>Saved{data.last_edited_at ? ` · last edited ${stamp(data.last_edited_at)}${data.last_edited_by ? ` by ${data.last_edited_by}` : ""}` : ""}</>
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
    </>
  );
}
