"use client";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { GitMerge, Loader2, Lock, Undo2 } from "lucide-react";
import api from "@/lib/api";
import type { Cat, Loc, Mat } from "./HourlyAddColumnDialog";

/**
 * The hourly sheet's columns, for whoever looks after them (hourly.manage).
 *
 * Field staff rename and add columns freely; this is where the result is
 * kept clean afterwards, without ever blocking them:
 *   · columns added lately are marked NEW;
 *   · pairs that look like one place (alike names, or the same area, mRL and
 *     material) are listed with a Merge button — the trips move to the column
 *     kept, and Undo puts them back;
 *   · a column's area, mRL and material can be filled in or corrected; once
 *     trips are filed a part already set is locked (that would re-mean old
 *     figures — it is a new column instead);
 *   · a column no longer used is retired (its history stays).
 * Migration 149; the rules are in services/hourly_production.py.
 */

interface Col {
  point_id: number; label: string; names: string[] | null;
  location_id: number | null; mrl: string | null; material_id: number | null; material_category_id: number;
  material: string; is_active: boolean; merged_into: number | null; merged_at: string | null; merged_by: string | null;
  added_by: string; added_at: string | null; first_day: string | null; last_day: string | null;
  trips: number; days_used: number; merged_rows: number; locked: boolean; is_new: boolean;
}
interface Review {
  days: number; columns: Col[]; duplicates: { a: number; b: number; score: number; reason: string }[];
  locations: Loc[]; materials: Mat[]; categories: Cat[];
}

function problem(e: unknown, fallback: string): string {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (d && typeof d === "object" && "problems" in d) return (d as { problems: string[] }).problems.join(" ");
  return typeof d === "string" ? d : fallback;
}
const day = (iso: string | null) => iso
  ? new Date(iso.length === 10 ? `${iso}T00:00` : iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "2-digit" })
  : "—";

export default function HourlyColumnsPanel({ onChanged }: { onChanged: () => void | Promise<void> }) {
  const q = useQuery<Review>({
    queryKey: ["hourly-production", "columns"],
    queryFn: async () => (await api.get("/hourly-production/columns")).data,
    staleTime: 10 * 1000,
  });
  const [busy, setBusy] = useState<number | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const cols = q.data?.columns ?? [];
  const byId = new Map(cols.map((c) => [c.point_id, c]));
  const live = cols.filter((c) => !c.merged_into);
  const merged = cols.filter((c) => c.merged_into);

  async function run(id: number, fn: () => Promise<unknown>, ok: string) {
    setBusy(id); setMsg(null);
    try {
      await fn();
      setMsg({ ok: true, text: ok });
      await q.refetch();
      await onChanged();
    } catch (e) {
      setMsg({ ok: false, text: problem(e, "That could not be done.") });
    } finally {
      setBusy(null);
    }
  }
  const patch = (c: Col, body: Record<string, unknown>, ok: string) =>
    run(c.point_id, () => api.patch(`/hourly-production/points/${c.point_id}`, body), ok);
  const merge = (from: Col, into: Col) => {
    if (!window.confirm(`Merge "${from.label}" into "${into.label}"?\n\n${from.trips} trips of "${from.label}" will be counted under "${into.label}". This can be undone.`)) return;
    void run(from.point_id, () => api.post(`/hourly-production/points/${from.point_id}/merge`, { into: into.point_id }),
      `"${from.label}" merged into "${into.label}".`);
  };

  const sel = "w-full rounded border border-[#d4d4d4] bg-white px-1 py-0.5 text-[11px] disabled:bg-[#f3f3f3] disabled:text-txt-secondary";
  const matValue = (c: Col) => c.material_id != null ? `m:${c.material_id}` : `c:${c.material_category_id}`;

  return (
    <div className="px-4 py-3 border-b border-border-light bg-bg-section/40 space-y-3">
      {q.isLoading ? (
        <p className="text-[11px] text-txt-muted"><Loader2 size={11} className="animate-spin inline mr-1.5" />Reading the columns…</p>
      ) : q.isError ? (
        <p className="text-[11px] text-danger">{problem(q.error, "The columns could not be read.")}</p>
      ) : <>
        {msg && <p className={`text-[11.5px] font-semibold ${msg.ok ? "text-success" : "text-danger"}`}>{msg.text}</p>}

        {/* Look-alike pairs */}
        <div>
          <h4 className="text-[11.5px] font-bold text-navy mb-1">Possibly the same place</h4>
          {!q.data?.duplicates.length ? (
            <p className="text-[11px] text-txt-muted">Nothing looks duplicated among the columns added in the last {q.data?.days} days.</p>
          ) : (
            <ul className="space-y-1">
              {q.data.duplicates.map((d) => {
                const a = byId.get(d.a), b = byId.get(d.b);
                if (!a || !b) return null;
                return (
                  <li key={`${d.a}-${d.b}`} className="flex items-center gap-2 flex-wrap text-[11.5px] bg-white border border-[#e0e0e0] rounded px-2 py-1.5">
                    <b className="text-navy">{a.label}</b> <span className="text-txt-muted">({a.trips} trips)</span>
                    <span className="text-txt-muted">and</span>
                    <b className="text-navy">{b.label}</b> <span className="text-txt-muted">({b.trips} trips)</span>
                    <span className="text-[10.5px] text-txt-muted">· {d.reason}</span>
                    <span className="ml-auto flex gap-1.5">
                      <button disabled={busy != null} onClick={() => merge(a, b)}
                              className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-border bg-white text-[11px] font-semibold hover:bg-bg-section disabled:opacity-40">
                        <GitMerge size={11} /> Keep “{b.label}”
                      </button>
                      <button disabled={busy != null} onClick={() => merge(b, a)}
                              className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-border bg-white text-[11px] font-semibold hover:bg-bg-section disabled:opacity-40">
                        <GitMerge size={11} /> Keep “{a.label}”
                      </button>
                    </span>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        {/* Every column */}
        <div className="overflow-x-auto max-h-[46vh] overflow-y-auto border border-[#d4d4d4] bg-white">
          <table className="w-full text-[11px] border-separate border-spacing-0">
            <thead className="sticky top-0 z-10 bg-[#9bc2e6] text-[#0b2545]">
              <tr>
                {["Heading", "Area", "mRL", "Material", "Use", "Added", "", "Merge into"].map((h, i) => (
                  <th key={i} className="px-2 py-1.5 text-left font-bold border-b border-[#7f9db9] whitespace-nowrap">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {live.map((c) => {
                const lockLoc = c.locked && c.location_id != null;
                const lockMrl = c.locked && !!c.mrl;
                const lockMat = c.locked && c.material_id != null;
                const others = (c.names ?? []).filter((n) => n !== c.label);
                return (
                  <tr key={c.point_id} className={c.is_active ? "" : "text-txt-muted bg-[#fafafa]"}>
                    <td className="px-2 py-1 border-b border-[#eee] min-w-[170px]">
                      <span className="font-bold text-navy">{c.label}</span>
                      {c.is_new && <span className="ml-1.5 px-1 rounded bg-amber-100 text-amber-800 text-[9.5px] font-bold">NEW</span>}
                      {!c.is_active && <span className="ml-1.5 px-1 rounded bg-[#e5e5e5] text-[9.5px] font-bold">RETIRED</span>}
                      {others.length > 0 && <div className="text-[10px] text-txt-muted">also called: {others.join(", ")}</div>}
                    </td>
                    <td className="px-1 py-1 border-b border-[#eee] min-w-[130px]">
                      <select value={c.location_id ?? ""} disabled={lockLoc || busy != null}
                              title={lockLoc ? "Fixed: trips are filed under this column" : undefined}
                              onChange={(e) => void patch(c, { location_id: e.target.value ? Number(e.target.value) : null }, `Area of "${c.label}" saved.`)}
                              className={sel}>
                        <option value="">—</option>
                        {(q.data?.locations ?? []).map((l) => <option key={l.location_id} value={l.location_id}>{l.name} ({l.location_type})</option>)}
                      </select>
                    </td>
                    <td className="px-1 py-1 border-b border-[#eee] w-[60px]">
                      <input defaultValue={c.mrl ?? ""} disabled={lockMrl || busy != null} key={`${c.point_id}-${c.mrl}`}
                             title={lockMrl ? "Fixed: trips are filed under this column" : undefined}
                             onBlur={(e) => { if ((e.target.value.trim() || null) !== (c.mrl || null)) void patch(c, { mrl: e.target.value }, `mRL of "${c.label}" saved.`); }}
                             className={sel} />
                    </td>
                    <td className="px-1 py-1 border-b border-[#eee] min-w-[130px]">
                      <select value={matValue(c)} disabled={lockMat || busy != null}
                              title={lockMat ? "Fixed: trips are filed under this column" : undefined}
                              onChange={(e) => {
                                const v = e.target.value;
                                void patch(c, v.startsWith("m:") ? { material_id: Number(v.slice(2)) }
                                  : { material_id: null, material_category_id: Number(v.slice(2)) }, `Material of "${c.label}" saved.`);
                              }}
                              className={sel}>
                        {(q.data?.categories ?? []).map((cat) => (
                          <optgroup key={cat.material_category_id} label={cat.name}>
                            <option value={`c:${cat.material_category_id}`}>{cat.name} (general)</option>
                            {(q.data?.materials ?? []).filter((m) => m.material_category_id === cat.material_category_id)
                              .map((m) => <option key={m.material_id} value={`m:${m.material_id}`}>{m.name}</option>)}
                          </optgroup>
                        ))}
                      </select>
                    </td>
                    <td className="px-2 py-1 border-b border-[#eee] whitespace-nowrap font-mono">
                      {c.locked && <Lock size={9} className="inline mr-1 text-txt-muted" />}
                      {c.trips} trips · {c.days_used} d{c.last_day ? ` · last ${day(c.last_day)}` : ""}
                    </td>
                    <td className="px-2 py-1 border-b border-[#eee] whitespace-nowrap text-txt-secondary">
                      {c.first_day ? `from ${day(c.first_day)}` : "from the start"}
                      {!c.added_by.startsWith("migration") && <div className="text-[10px] text-txt-muted">by {c.added_by}</div>}
                    </td>
                    <td className="px-1 py-1 border-b border-[#eee] whitespace-nowrap">
                      <button disabled={busy != null} onClick={() => void patch(c, { is_active: !c.is_active },
                                c.is_active ? `"${c.label}" retired.` : `"${c.label}" brought back.`)}
                              className="px-2 py-0.5 rounded border border-border bg-white text-[10.5px] font-semibold hover:bg-bg-section disabled:opacity-40">
                        {busy === c.point_id ? <Loader2 size={10} className="animate-spin" /> : c.is_active ? "Retire" : "Bring back"}
                      </button>
                    </td>
                    <td className="px-1 py-1 border-b border-[#eee] min-w-[150px]">
                      <select value="" disabled={busy != null}
                              onChange={(e) => { const t = byId.get(Number(e.target.value)); if (t) merge(c, t); }}
                              className={sel}>
                        <option value="">—</option>
                        {live.filter((o) => o.point_id !== c.point_id && o.material_category_id === c.material_category_id)
                          .map((o) => <option key={o.point_id} value={o.point_id}>{o.label}</option>)}
                      </select>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {/* Merges, undoable */}
        {merged.length > 0 && (
          <div>
            <h4 className="text-[11.5px] font-bold text-navy mb-1">Merged columns</h4>
            <ul className="space-y-1">
              {merged.map((c) => (
                <li key={c.point_id} className="flex items-center gap-2 text-[11.5px] bg-white border border-[#e0e0e0] rounded px-2 py-1">
                  <b className="text-navy">{c.label}</b>
                  <span className="text-txt-muted">→ counted under</span>
                  <b className="text-navy">{byId.get(c.merged_into!)?.label ?? `#${c.merged_into}`}</b>
                  <span className="text-[10.5px] text-txt-muted">· {c.merged_rows} trip rows · {day(c.merged_at)}{c.merged_by ? ` by ${c.merged_by}` : ""}</span>
                  <button disabled={busy != null}
                          onClick={() => void run(c.point_id, () => api.post(`/hourly-production/points/${c.point_id}/unmerge`), `"${c.label}" is separate again.`)}
                          className="ml-auto inline-flex items-center gap-1 px-2 py-0.5 rounded border border-border bg-white text-[11px] font-semibold hover:bg-bg-section disabled:opacity-40">
                    <Undo2 size={11} /> Undo
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
        <p className="text-[10.5px] text-txt-muted">
          <Lock size={9} className="inline mr-0.5" /> A part already set is fixed once trips are filed — if the place or material really
          changed, add a new column with + on the sheet. Every change here is in the change log.
        </p>
      </>}
    </div>
  );
}
