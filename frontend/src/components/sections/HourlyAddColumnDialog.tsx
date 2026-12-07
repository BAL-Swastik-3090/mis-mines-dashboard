"use client";
import { useEffect, useMemo, useState } from "react";
import { Loader2, Plus, X } from "lucide-react";
import api from "@/lib/api";

/**
 * "+" on the hourly sheet's heading row: put a column on the day's sheet.
 *
 * Typing a heading first offers the columns that already exist (every name
 * each one has ever had counts), so the same face typed again is the same
 * column — one click, no duplicate. Only when it really is new does the
 * person pick where it is and what it moves, from the portal's own lists;
 * the heading fills itself in from those and can be edited. Migration 149.
 */

export interface Loc { location_id: number; code: string; name: string; location_type: string }
export interface Mat { material_id: number; name: string; material_category_id: number; category: string }
export interface Cat { material_category_id: number; code: string; name: string }
interface Suggestion { point_id: number; label: string; matched: string; identity: string; status: string }

const STATUS: Record<string, string> = {
  on_sheet: "already on the sheet", closed_today: "closed today — will be opened",
  retired: "not used lately — will be brought back", later: "starts on a later day — will start today",
};

function problem(e: unknown, fallback: string): string[] {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (d && typeof d === "object" && "problems" in d) return (d as { problems: string[] }).problems;
  return [typeof d === "string" ? d : fallback];
}

export default function HourlyAddColumnDialog({
  day, locations, materials, categories, onClose, onDone,
}: {
  day: string; locations: Loc[]; materials: Mat[]; categories: Cat[];
  onClose: () => void; onDone: () => void | Promise<void>;
}) {
  const [label, setLabel] = useState("");
  const [sugg, setSugg] = useState<Suggestion[]>([]);
  const [looking, setLooking] = useState(false);
  const [area, setArea] = useState("");
  const [mrl, setMrl] = useState("");
  const [mat, setMat] = useState("");          // "m:<material_id>" or "c:<category_id>"
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    const q = label.trim();
    if (q.length < 2) { setSugg([]); return; }
    let stale = false;
    setLooking(true);
    const t = setTimeout(async () => {
      try {
        const r = await api.get("/hourly-production/points/suggest", { params: { q, report_date: day } });
        if (!stale) setSugg(r.data?.suggestions ?? []);
      } catch { if (!stale) setSugg([]); }
      finally { if (!stale) setLooking(false); }
    }, 250);
    return () => { stale = true; clearTimeout(t); };
  }, [label, day]);

  const areaGroups = useMemo(() => {
    const g: Record<string, Loc[]> = {};
    for (const l of locations) (g[l.location_type] ??= []).push(l);
    return Object.entries(g);
  }, [locations]);
  const matGroups = useMemo(() => categories.map((c) => ({
    cat: c, mats: materials.filter((m) => m.material_category_id === c.material_category_id),
  })), [categories, materials]);

  // The heading the system would build, shown until something is typed.
  const autoLabel = useMemo(() => {
    const a = locations.find((l) => String(l.location_id) === area)?.name;
    const m = mat.startsWith("m:") ? materials.find((x) => `m:${x.material_id}` === mat)?.name
      : mat.startsWith("c:") ? categories.find((x) => `c:${x.material_category_id}` === mat)?.name : undefined;
    return [a, mrl.trim() ? `${mrl.trim()}MRL` : undefined, m].filter(Boolean).join(" ").toUpperCase();
  }, [area, mrl, mat, locations, materials, categories]);

  async function use(s: Suggestion) {
    setBusy(true); setProblems([]);
    try {
      await api.post(`/hourly-production/points/${s.point_id}/use`, null, { params: { report_date: day } });
      await onDone();
    } catch (e) { setProblems(problem(e, "The column could not be added.")); }
    finally { setBusy(false); }
  }

  async function addNew() {
    setBusy(true); setProblems([]);
    try {
      await api.post("/hourly-production/points", {
        label: label.trim() || null,
        location_id: area ? Number(area) : null,
        mrl: mrl.trim() || null,
        material_id: mat.startsWith("m:") ? Number(mat.slice(2)) : null,
        material_category_id: mat.startsWith("c:") ? Number(mat.slice(2)) : null,
      }, { params: { report_date: day } });
      await onDone();
    } catch (e) { setProblems(problem(e, "The column could not be added.")); }
    finally { setBusy(false); }
  }

  const field = "w-full rounded border border-[#bfbfbf] px-2 py-1.5 text-[12.5px] bg-white outline-none focus:border-[#217346] focus:ring-1 focus:ring-[#217346]";
  const strong = sugg.some((s) => s.status === "on_sheet" && s.matched.toLowerCase() === label.trim().toLowerCase());

  return (
    <div className="fixed inset-0 z-[60] flex items-start justify-center bg-black/25 pt-[10vh] px-4" onMouseDown={onClose}>
      <div role="dialog" aria-label="Add a column" onMouseDown={(e) => e.stopPropagation()}
           className="w-full max-w-lg rounded-md bg-white shadow-xl border border-[#bfbfbf]">
        <div className="px-4 py-2.5 border-b border-[#e0e0e0] flex items-center gap-2">
          <Plus size={15} className="text-[#217346]" />
          <span className="font-bold text-[13px] text-navy">Add a column</span>
          <button onClick={onClose} aria-label="Close" className="ml-auto p-1 rounded hover:bg-bg-section text-txt-muted"><X size={15} /></button>
        </div>

        <div className="p-4 space-y-3">
          <label className="block">
            <span className="text-[11.5px] font-semibold text-navy">Column heading</span>
            <input autoFocus value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. NORTH BOULDER"
                   className={`${field} mt-1 font-semibold uppercase`} />
          </label>

          {label.trim().length >= 2 && (
            <div>
              <p className="text-[11px] text-txt-muted mb-1">
                {looking ? <><Loader2 size={11} className="inline animate-spin mr-1" />Looking for this column…</>
                  : sugg.length ? "Is it one of these? Pick it so its figures stay together:" : "No column like this yet — add it below."}
              </p>
              <ul className="space-y-1 max-h-48 overflow-y-auto">
                {sugg.map((s) => (
                  <li key={s.point_id} className="flex items-center gap-2 rounded border border-[#e0e0e0] px-2 py-1.5">
                    <div className="min-w-0">
                      <div className="text-[12px] font-bold text-navy truncate">{s.label}</div>
                      <div className="text-[10.5px] text-txt-muted truncate">
                        {s.identity}{s.matched !== s.label ? ` · once called "${s.matched}"` : ""} · {STATUS[s.status] ?? s.status}
                      </div>
                    </div>
                    <button disabled={busy || s.status === "on_sheet"} onClick={() => void use(s)}
                            className="ml-auto shrink-0 px-2.5 py-1 rounded bg-[#217346] text-white text-[11.5px] font-semibold
                                       disabled:opacity-40 disabled:cursor-not-allowed hover:bg-[#1a5c38]">
                      {s.status === "on_sheet" ? "On sheet" : "Use this"}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {!strong && (
            <fieldset className="rounded border border-[#e0e0e0] p-3 space-y-2">
              <legend className="px-1 text-[11.5px] font-semibold text-navy">A new working point</legend>
              <div className="grid grid-cols-[1fr_90px] gap-2">
                <label className="block">
                  <span className="text-[11px] text-txt-secondary">Area</span>
                  <select value={area} onChange={(e) => setArea(e.target.value)} className={`${field} mt-0.5`}>
                    <option value="">— not a listed area —</option>
                    {areaGroups.map(([type, ls]) => (
                      <optgroup key={type} label={type}>
                        {ls.map((l) => <option key={l.location_id} value={l.location_id}>{l.name}</option>)}
                      </optgroup>
                    ))}
                  </select>
                </label>
                <label className="block">
                  <span className="text-[11px] text-txt-secondary">mRL</span>
                  <input value={mrl} onChange={(e) => setMrl(e.target.value)} inputMode="numeric" placeholder="e.g. 80" className={`${field} mt-0.5`} />
                </label>
              </div>
              <label className="block">
                <span className="text-[11px] text-txt-secondary">Material <span className="text-danger">*</span></span>
                <select value={mat} onChange={(e) => setMat(e.target.value)} className={`${field} mt-0.5`}>
                  <option value="">— choose —</option>
                  {matGroups.map(({ cat, mats }) => (
                    <optgroup key={cat.material_category_id} label={cat.name}>
                      <option value={`c:${cat.material_category_id}`}>{cat.name} (general)</option>
                      {mats.map((m) => <option key={m.material_id} value={`m:${m.material_id}`}>{m.name}</option>)}
                    </optgroup>
                  ))}
                </select>
              </label>
              <p className="text-[10.5px] text-txt-muted">
                Heading: <b className="text-navy">{label.trim().toUpperCase() || autoLabel || "—"}</b>
                {!label.trim() && autoLabel && " (built from the area, mRL and material)"}
                <br />Area, mRL and material are fixed once trips are entered; the heading can be renamed any time.
              </p>
              <div className="flex justify-end">
                <button disabled={busy || !mat || !(label.trim() || autoLabel)} onClick={() => void addNew()}
                        className="px-3 py-1.5 rounded bg-[#217346] text-white text-[12px] font-semibold inline-flex items-center gap-1.5
                                   disabled:opacity-40 disabled:cursor-not-allowed hover:bg-[#1a5c38]">
                  {busy ? <Loader2 size={12} className="animate-spin" /> : <Plus size={12} />} Add column
                </button>
              </div>
            </fieldset>
          )}

          {problems.length > 0 && (
            <ul className="rounded border border-danger/30 bg-danger/5 px-3 py-2 list-disc pl-6">
              {problems.map((p) => <li key={p} className="text-[11px] text-danger">{p}</li>)}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
