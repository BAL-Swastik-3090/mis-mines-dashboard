"use client";

/**
 * Enter COB Analysis — date, then shift, then the shift's three readings.
 *
 * ── WHY ONE SHIFT AT A TIME ──────────────────────────────────────────────────
 * The first build put all nine readings on screen at once, which is how the
 * table is SHAPED but not how it is FILLED. The lab finishes a shift and
 * writes up that shift; nobody holds three shifts' results at once. Nine
 * identical boxes also make a mis-keyed row easy — there is nothing on screen
 * saying which shift the box under your cursor belongs to.
 *
 * So the screen asks in the order the work happens: production date, then
 * which shift, then that shift's three streams and nothing else.
 *
 * The day's other shifts are not hidden -- the shift buttons carry their
 * state, so somebody can see at a glance that B is filed and C is not, and
 * go to C without hunting.
 *
 * ── WHY SAVING A SHIFT CANNOT DISTURB THE OTHERS ─────────────────────────────
 * Only the selected shift's three cells are sent. The service upserts exactly
 * what it is given, so a correction to B leaves A alone -- checked, not
 * assumed, before this screen was written this way.
 *
 * ── WHY THE COLUMNS DIFFER BY STREAM ─────────────────────────────────────────
 * Feed and Concentrate take FeO and moisture, and moisture is REQUIRED on
 * both. C.tailing takes neither and never has. That comes from
 * minehub.cobp_sample_stream over /cob-entry/meta, so a fourth stream appears
 * here without a release.
 *
 * ── WHY Cr:Fe IS SHOWN BUT NOT TYPED, AND BLANK IS NOT ZERO ──────────────────
 * Cr:Fe is generated in the database from Cr2O3 and FeO; it is shown live so a
 * mis-keyed FeO is visible as a wrong ratio. A blank box is "not measured" and
 * stores NULL; a typed 0 is a reading of zero, which genuinely happens on
 * tailings. The varchar table this replaces could not tell those apart.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Check, ChevronRight, Loader2 } from "lucide-react";

import api from "@/lib/api";
import FormShell from "@/components/ui/FormShell";

interface Stream {
  stream_code: string;
  label: string;
  takes_feo: boolean;
  takes_moisture: boolean;
  moisture_required: boolean;
  is_optional: boolean;
  expected: Record<string, [number, number]>;
}
interface Cell {
  cr2o3_pct: number | null;
  feo_pct: number | null;
  moisture_pct: number | null;
  crfe_ratio: number | null;
  analyst: string | null;
  remarks: string | null;
  revision: number;
}
interface DayForm {
  prod_date: string;
  shifts: string[];
  streams: Stream[];
  grid: { shift: string; stream_code: string; cell: Cell | null }[];
  filed: number;
  expected_cells: number;
  filed_optional: number;
  core_streams: number;
  complete: boolean;
}

const yesterday = () => {
  const d = new Date();
  d.setDate(d.getDate() - 1);
  return d.toISOString().slice(0, 10);
};

const key = (shift: string, code: string, field: string) => `${shift}|${code}|${field}`;

/** The metal-basis Cr:Fe, exactly as migration 235 generates it. */
function crfe(cr: string, feo: string): string {
  const c = parseFloat(cr), f = parseFloat(feo);
  if (!isFinite(c) || !isFinite(f) || f <= 0) return "";
  return ((c * 0.6843) / (f * 0.7773)).toFixed(3);
}

const FIELDS = ["cr2o3_pct", "feo_pct", "moisture_pct", "analyst", "remarks"] as const;

export default function CobAnalysisEntryModal({
  open, onClose, onSaved, inline,
}: {
  open: boolean;
  inline?: boolean;
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}) {
  const [day, setDay] = useState(yesterday);
  const [shift, setShift] = useState<string | null>(null);
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  const { data, isLoading, refetch } = useQuery<DayForm>({
    queryKey: ["cob-entry", day],
    queryFn: async () => (await api.get("/cob-entry", { params: { prod_date: day } })).data,
    enabled: open,
  });

  /* The stored day becomes the typed state, so an edit starts from what is
     filed rather than from blank — correcting one box must not blank five. */
  useEffect(() => {
    if (!data) return;
    const next: Record<string, string> = {};
    for (const g of data.grid) {
      if (!g.cell) continue;
      for (const f of FIELDS) {
        const v = g.cell[f];
        if (v !== null && v !== undefined) next[key(g.shift, g.stream_code, f)] = String(v);
      }
    }
    setTyped(next);
    setProblems([]); setWarnings([]); setError(null); setSaved(null);
  }, [data]);

  /* A new date puts the user back at step 2 rather than leaving them typing
     into a shift they chose for a different day. */
  useEffect(() => { setShift(null); }, [day]);

  const set = useCallback((code: string, field: string, v: string) => {
    if (!shift) return;
    setTyped((t) => ({ ...t, [key(shift, code, field)]: v }));
    setSaved(null);
  }, [shift]);

  /** How many of a shift's CORE streams are filed — drives the shift buttons.
   *  Feed dump and Fines tailing are offered, not expected (migration 250), so
   *  counting them would show "4 of 3 filed" on a shift that filed one. */
  const optional = useMemo(
    () => new Set((data?.streams ?? []).filter((s) => s.is_optional).map((s) => s.stream_code)),
    [data],
  );
  const shiftState = useMemo(() => {
    const out: Record<string, number> = {};
    for (const s of data?.shifts ?? []) {
      out[s] = (data?.grid ?? []).filter(
        (g) => g.shift === s && g.cell && !optional.has(g.stream_code),
      ).length;
    }
    return out;
  }, [data, optional]);

  /** One analyst per shift is how the lab works, so it is asked once. */
  const analystKey = shift && data ? key(shift, data.streams[0]?.stream_code ?? "", "analyst") : "";
  const analyst = typed[analystKey] ?? "";

  async function save() {
    if (!data || !shift) return;
    setBusy(true); setProblems([]); setWarnings([]); setError(null); setSaved(null);
    const cells = data.streams.map((s) => ({
      shift,
      stream_code: s.stream_code,
      cr2o3_pct: typed[key(shift, s.stream_code, "cr2o3_pct")] ?? "",
      feo_pct: s.takes_feo ? (typed[key(shift, s.stream_code, "feo_pct")] ?? "") : "",
      moisture_pct: s.takes_moisture ? (typed[key(shift, s.stream_code, "moisture_pct")] ?? "") : "",
      analyst,
      remarks: typed[key(shift, s.stream_code, "remarks")] ?? "",
    }));
    try {
      const r = await api.post("/cob-entry", { cells }, { params: { prod_date: day } });
      setWarnings(r.data?.warnings ?? []);
      setSaved(`Shift ${shift} saved — ${r.data?.saved ?? 0} reading(s)`
        + (r.data?.removed ? `, ${r.data.removed} removed` : ""));
      await refetch();
      await onSaved();
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: { problems?: string[]; message?: string } } } })
        ?.response?.data?.detail;
      if (d?.problems?.length) setProblems(d.problems);
      else setError(d?.message ?? "The shift could not be saved.");
    } finally {
      setBusy(false);
    }
  }

  if (!open) return null;

  const step = (n: number, label: string, done: boolean, active: boolean) => (
    <span className={`flex items-center gap-1.5 text-[11px] font-semibold
      ${active ? "text-navy" : done ? "text-emerald-600" : "text-slate-400"}`}>
      <span className={`flex h-[18px] w-[18px] items-center justify-center rounded-full text-[10px]
        ${active ? "bg-navy text-white" : done ? "bg-emerald-100 text-emerald-700" : "bg-slate-200 text-slate-500"}`}>
        {done && !active ? <Check size={11} /> : n}
      </span>
      {label}
    </span>
  );

  const selected = data?.streams ?? [];
  /** The streams a complete shift must carry. The optional two are rendered
   *  in the table below but never counted. */
  const coreCount = selected.filter((s) => !s.is_optional).length;

  return (
    <FormShell inline={inline} maxW="max-w-3xl" inlineMax="max-w-[880px]"
               label="Enter COB Analysis" onClose={onClose}>
      {/* the three steps, in the order the work happens */}
      <div className="flex items-center gap-2 border-b border-slate-200 pb-3">
        {step(1, "Production date", !!day, !shift)}
        <ChevronRight size={13} className="text-slate-300" />
        {step(2, "Shift", !!shift, !!day && !shift)}
        <ChevronRight size={13} className="text-slate-300" />
        {step(3, "Readings", false, !!shift)}
      </div>

      {/* step 1 */}
      <div className="mt-3 flex flex-wrap items-end gap-4">
        <label className="flex flex-col gap-1 text-[11px] font-semibold text-slate-600">
          Production date
          <input
            type="date" value={day} max={yesterday()}
            onChange={(e) => setDay(e.target.value)}
            className="rounded border border-slate-300 px-2 py-1 text-[13px] text-slate-800"
          />
        </label>
        {data && (
          <p className="pb-1 text-[11px] text-slate-500">
            {data.filed} of {data.expected_cells} readings filed for this day
          </p>
        )}
      </div>

      {isLoading && (
        <p className="flex items-center gap-2 py-6 text-[12px] text-slate-500">
          <Loader2 size={14} className="animate-spin" /> Loading the day…
        </p>
      )}

      {/* step 2 */}
      {data && (
        <div className="mt-4">
          <p className="mb-2 text-[11px] font-semibold text-slate-600">Shift</p>
          <div className="flex flex-wrap gap-2">
            {data.shifts.map((s) => {
              const n = shiftState[s] ?? 0;
              const active = shift === s;
              return (
                <button
                  key={s} type="button" onClick={() => { setShift(s); setSaved(null); setProblems([]); }}
                  aria-pressed={active}
                  className={`flex min-w-[116px] flex-col items-start rounded border px-3 py-2 text-left transition
                    ${active ? "border-navy bg-navy text-white"
                             : "border-slate-300 bg-white text-slate-700 hover:border-navy/50"}`}
                >
                  <span className="text-[13px] font-bold">Shift {s}</span>
                  <span className={`text-[10px] ${active ? "text-white/80"
                      : n === coreCount ? "text-emerald-600" : "text-slate-500"}`}>
                    {n === 0 ? "nothing filed"
                      : n === coreCount ? "all readings filed"
                      : `${n} of ${coreCount} filed`}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* step 3 */}
      {data && !shift && (
        <p className="mt-6 rounded border border-dashed border-slate-300 bg-slate-50 px-3 py-6
                      text-center text-[12px] text-slate-500">
          Choose a shift to enter its readings.
        </p>
      )}

      {data && shift && (
        <div className="mt-5">
          <div className="mb-2 flex flex-wrap items-end justify-between gap-3">
            <p className="text-[11px] font-semibold text-slate-600">
              Shift {shift} — {coreCount} readings
              {selected.length > coreCount && (
                <span className="font-normal text-slate-400">
                  {" "}+ {selected.length - coreCount} optional
                </span>
              )}
            </p>
            <label className="flex items-center gap-2 text-[11px] font-semibold text-slate-600">
              Analysed by
              <input
                type="text" value={analyst} placeholder="name of the analyst"
                onChange={(e) => {
                  const v = e.target.value;
                  setTyped((t) => {
                    const n = { ...t };
                    for (const s of selected) n[key(shift, s.stream_code, "analyst")] = v;
                    return n;
                  });
                  setSaved(null);
                }}
                className="w-[210px] rounded border border-slate-300 px-2 py-1 text-[12px] font-normal text-slate-800"
              />
            </label>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full min-w-[560px] border-collapse text-[12px]">
              <thead>
                <tr className="bg-slate-50 text-[10px] uppercase tracking-wide text-slate-600">
                  <th className="border border-slate-200 px-2 py-1.5 text-left">Stream</th>
                  <th className="border border-slate-200 px-2 py-1.5 text-center w-[112px]">Cr₂O₃ %</th>
                  <th className="border border-slate-200 px-2 py-1.5 text-center w-[112px]">FeO %</th>
                  <th className="border border-slate-200 px-2 py-1.5 text-center w-[86px]">Cr:Fe</th>
                  <th className="border border-slate-200 px-2 py-1.5 text-center w-[122px]">Moisture %</th>
                </tr>
              </thead>
              <tbody>
                {selected.map((s) => {
                  const cr = typed[key(shift, s.stream_code, "cr2o3_pct")] ?? "";
                  const feo = typed[key(shift, s.stream_code, "feo_pct")] ?? "";
                  const moi = typed[key(shift, s.stream_code, "moisture_pct")] ?? "";
                  const missingMoisture = s.moisture_required && cr.trim() !== "" && moi.trim() === "";
                  const box = (field: string, v: string, on: boolean, warn = false) =>
                    on ? (
                      <input
                        type="number" step="0.001" min="0" max="100" value={v}
                        onChange={(e) => set(s.stream_code, field, e.target.value)}
                        aria-label={`${s.label} ${field}`}
                        className={`w-full rounded border px-2 py-1 text-right tabular-nums
                          focus:border-navy focus:outline-none
                          ${warn ? "border-amber-400 bg-amber-50" : "border-slate-300"}`}
                      />
                    ) : (
                      <span className="block text-center text-slate-300"
                            title="Not recorded for this stream">—</span>
                    );
                  return (
                    <tr key={s.stream_code}>
                      <td className="border border-slate-200 px-2 py-1.5 font-semibold text-slate-700">
                        {s.label}
                        {s.moisture_required && (
                          <span className="ml-1 text-[10px] font-normal text-slate-400">
                            moisture required
                          </span>
                        )}
                        {s.is_optional && (
                          <span className="ml-1 text-[10px] font-normal text-slate-400"
                                title="Sampled occasionally — not counted toward the day's readings">
                            optional
                          </span>
                        )}
                      </td>
                      <td className="border border-slate-200 px-1.5 py-1.5">{box("cr2o3_pct", cr, true)}</td>
                      <td className="border border-slate-200 px-1.5 py-1.5">{box("feo_pct", feo, s.takes_feo)}</td>
                      <td className="border border-slate-200 px-2 py-1.5 text-right tabular-nums text-slate-500"
                          title="Generated from Cr₂O₃ and FeO — never typed">
                        {s.takes_feo ? (crfe(cr, feo) || "—") : "—"}
                      </td>
                      <td className="border border-slate-200 px-1.5 py-1.5">
                        {box("moisture_pct", moi, s.takes_moisture, missingMoisture)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <p className="mt-2 text-[11px] text-slate-500">
            A blank box means <strong>not measured</strong>; a typed 0 is a reading of zero.
            Clearing every box in a row removes that reading. Cr:Fe is computed, not typed.
          </p>
        </div>
      )}

      {problems.length > 0 && (
        <ul className="mt-3 space-y-1 rounded border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700">
          {problems.map((p) => <li key={p}>{p}</li>)}
        </ul>
      )}
      {warnings.length > 0 && (
        <ul className="mt-3 space-y-1 rounded border border-amber-300 bg-amber-50 px-3 py-2 text-[12px] text-amber-800">
          {warnings.map((w) => (
            <li key={w} className="flex items-start gap-2">
              <AlertTriangle size={13} className="mt-[2px] shrink-0" />{w}
            </li>
          ))}
        </ul>
      )}
      {error && (
        <p className="mt-3 rounded border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700">{error}</p>
      )}
      {saved && (
        <p className="mt-3 flex items-center gap-2 rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-[12px] text-emerald-700">
          <Check size={14} /> {saved}
        </p>
      )}

      <div className="mt-4 flex items-center justify-end gap-2 border-t border-slate-200 pt-3">
        {!inline && (
          <button type="button" onClick={onClose}
                  className="mr-auto rounded border border-slate-300 px-3 py-1.5 text-[12px] text-slate-700">
            Close
          </button>
        )}
        <button
          type="button" onClick={save} disabled={busy || isLoading || !shift}
          className="rounded bg-navy px-4 py-1.5 text-[12px] font-semibold text-white disabled:opacity-40"
        >
          {busy ? "Saving…" : shift ? `Save shift ${shift}` : "Choose a shift"}
        </button>
      </div>
    </FormShell>
  );
}
