"use client";
import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Ban, Check, Loader2, Trash2 } from "lucide-react";
import api from "@/lib/api";

/**
 * Diversions — a machine blocked from its planned material, and the loss.
 *
 * WHY THIS TAB EXISTS RATHER THAN AN EDIT ON THE PLAN BESIDE IT. When mining
 * restriction stops ore at the face, the mine puts the ore-earmarked
 * excavator onto OB instead of leaving it standing. The reflex is to come to
 * the Excavation Plan and mark the machine OB from that day. That deletes the
 * loss rather than recording it: the ore deviation is tonnage and does not
 * shrink, so only the denominator of ore_factor does, every surviving ore
 * head is overstated, and mining restriction gets nothing at all because the
 * machine is no longer an ore machine. The plan states INTENT, and plan
 * versus actual only works while the plan stays the plan.
 *
 * So the machine stays assigned to ORE, and this tab records WHY it is not
 * digging any. The LCM keeps it in the ore group and adds the hours to the
 * named head, which carries its own owner and its own controllable /
 * non-controllable classification from the LCM KAM Selector next door.
 *
 * THE REASON IS CHOSEN, NEVER INFERRED. The first design read "diverted,
 * therefore mining restriction". True today and not for long — face
 * preparation, blasting and rain stop ore at the face just as surely. The
 * list here is the shift report's own loss heads, so a reason added there is
 * offered here without this file changing.
 *
 * NO HOURS ARE TYPED, AND THE MACHINE'S OTHER WORK IS NOT NAMED HERE. The
 * window and the reason are declared; the hours come from the Daily Shift
 * Report, and any shift where the machine moved something that is not its
 * planned material is charged. Migration 246: a blocked ore machine goes onto
 * whatever work exists, and on 15-17 December both went onto SILT, not OB —
 * naming one alternative found zero hours across nine diverted shifts. A day inside the window when it did
 * dig ore costs nothing. "What this charges" below is that calculation, shown
 * before it reaches the matrix rather than after.
 */

type Material = "ORE" | "OB";

interface Reason { column_code: string; label: string }

interface Diversion {
  diversion_id: number;
  equipment_name: string;
  nominal_material: Material;
  worked_material: Material | null;   // informational since migration 246
  reason_column: string;
  reason_label: string | null;
  from_date: string;
  to_date: string | null;
  remark: string | null;
  revision: number;
  entry_id: string;
}

interface PlanMachine { equipment_name: string; effective: Material | null }

const LBL = "block text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary mb-1";
const BOX = "w-full border border-border-light rounded px-2 py-1.5 text-[13px] bg-white";
const today = () => new Date().toISOString().slice(0, 10);

export default function EquipmentDiversionSelector({ onSaved }: { onSaved?: () => void }) {
  const [machine, setMachine] = useState("");
  const [reason, setReason] = useState("");
  const [fromDate, setFromDate] = useState(today());
  const [toDate, setToDate] = useState("");
  const [remark, setRemark] = useState("");
  const [problems, setProblems] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  const now = new Date();
  const { data: plan } = useQuery<{ machines: PlanMachine[] }>({
    queryKey: ["equipment-plan", now.getFullYear(), now.getMonth() + 1],
    queryFn: async () => (await api.get("/equipment-plan", {
      params: { year: now.getFullYear(), month: now.getMonth() + 1 } })).data,
  });

  const { data: reasonData } = useQuery<{ reasons: Reason[] }>({
    queryKey: ["diversion-reasons"],
    queryFn: async () => (await api.get("/equipment-plan/diversion/reasons")).data,
  });

  const { data: listData, refetch } = useQuery<{ diversions: Diversion[] }>({
    queryKey: ["diversions"],
    queryFn: async () => (await api.get("/equipment-plan/diversion")).data,
  });

  const machines = plan?.machines ?? [];
  const reasons = reasonData?.reasons ?? [];
  const diversions = listData?.diversions ?? [];

  /** What the plan says this machine is FOR. The diversion is away from it. */
  const nominal: Material | null = useMemo(
    () => machines.find((m) => m.equipment_name === machine)?.effective ?? null,
    [machines, machine]);

  // What the declaration would actually charge, read before it is saved.
  const { data: effect, isFetching: effectLoading } = useQuery<{
    total_charged_hours: number;
    shifts: { equipment_name: string; report_date: string; shift_code: string;
              hrs: number; moved: string; worked_qty: number; nominal_qty: number;
              charged_hrs: number }[];
  }>({
    queryKey: ["diversion-effect", fromDate, toDate],
    queryFn: async () => (await api.get("/equipment-plan/diversion/effect", {
      params: { from: fromDate, to: toDate || today() } })).data,
    enabled: diversions.length > 0 && !!fromDate,
  });

  useEffect(() => { if (saved) { const t = setTimeout(() => setSaved(false), 2500); return () => clearTimeout(t); } }, [saved]);

  async function submit() {
    setProblems([]); setSaving(true);
    try {
      await api.post("/equipment-plan/diversion", {
        equipment_name: machine,
        nominal_material: nominal,
        worked_material: null,
        reason_column: reason,
        from_date: fromDate,
        to_date: toDate || null,
        remark: remark || null,
      });
      setMachine(""); setReason(""); setToDate(""); setRemark("");
      setSaved(true); await refetch(); onSaved?.();
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: { problems?: string[]; message?: string } } } })?.response?.data?.detail;
      setProblems(d?.problems ?? [d?.message ?? "The diversion was not saved."]);
    } finally { setSaving(false); }
  }

  async function closeOne(id: number) {
    await api.post(`/equipment-plan/diversion/${id}/close`, { to_date: today() });
    await refetch(); onSaved?.();
  }

  async function removeOne(id: number) {
    await api.delete(`/equipment-plan/diversion/${id}`);
    await refetch(); onSaved?.();
  }

  const ready = machine && reason && fromDate && nominal;

  return (
    <div className="px-4 py-3 space-y-4">
      {/* The whole point of the screen, said once, where the mistake would be made. */}
      <div className="flex gap-2 text-[12px] leading-relaxed bg-amber-50 border border-amber-200 rounded p-2.5">
        <AlertTriangle size={15} className="text-amber-600 shrink-0 mt-0.5" />
        <p className="text-amber-900">
          <strong>Use this when something stopped the machine, not when the mine moved it.</strong>{" "}
          A machine genuinely redeployed because OB needs it belongs on the Excavation Plan tab —
          change its assignment there. A machine blocked from ore keeps its ore assignment and is
          declared here, so the loss reaches the right reason and the right KAM instead of
          disappearing.
        </p>
      </div>

      {/* ── declare ──────────────────────────────────────────────────── */}
      <div>
        <h3 className="text-[11px] font-condensed font-bold tracking-widest uppercase text-navy mb-2">
          Declare a diversion
        </h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          <div>
            <label htmlFor="dv-machine" className={LBL}>Machine</label>
            <select id="dv-machine" className={BOX} value={machine}
                    onChange={(e) => setMachine(e.target.value)}>
              <option value="">Choose…</option>
              {machines.map((m) => (
                <option key={m.equipment_name} value={m.equipment_name}>
                  {m.equipment_name}{m.effective ? ` · planned ${m.effective}` : " · unassigned"}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="dv-reason" className={LBL}>Why is it not on its material?</label>
            <select id="dv-reason" className={BOX} value={reason}
                    onChange={(e) => setReason(e.target.value)}>
              <option value="">Choose a reason…</option>
              {reasons.map((r) => (
                <option key={r.column_code} value={r.column_code}>{r.label}</option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="dv-from" className={LBL}>From</label>
            <input id="dv-from" type="date" className={BOX} value={fromDate} max={today()}
                   onChange={(e) => setFromDate(e.target.value)} />
          </div>
          <div>
            <label htmlFor="dv-to" className={LBL}>To (blank = still in force)</label>
            <input id="dv-to" type="date" className={BOX} value={toDate} min={fromDate}
                   onChange={(e) => setToDate(e.target.value)} />
          </div>
        </div>

        <div className="mt-3 flex items-end gap-3 flex-wrap">
          <div className="grow min-w-[220px]">
            <label htmlFor="dv-remark" className={LBL}>Remark (optional)</label>
            <input id="dv-remark" className={BOX} value={remark} maxLength={4000}
                   onChange={(e) => setRemark(e.target.value)} />
          </div>
          <div className="text-[12px] text-txt-secondary pb-2">
            {nominal
              ? <>Stays planned <strong className="text-navy">{nominal}</strong> · any work that is
                 not {nominal} counts as lost {nominal}</>
              : "Choose a machine to see what it is planned for."}
          </div>
          <button
            onClick={submit}
            disabled={!ready || saving}
            className={"px-4 py-2 rounded text-[11px] font-condensed font-bold tracking-widest "
              + "uppercase transition-colors "
              + (ready && !saving
                ? "bg-navy text-white hover:bg-navy/90"
                : "bg-bg-section text-txt-muted cursor-not-allowed")}
          >
            {saving ? <Loader2 size={13} className="inline animate-spin" /> : "Declare diversion"}
          </button>
          {saved && (
            <span className="text-[12px] text-green-700 flex items-center gap-1 pb-2">
              <Check size={14} /> Declared
            </span>
          )}
        </div>

        {problems.length > 0 && (
          <ul className="mt-2 text-[12px] text-red-700 list-disc pl-5 space-y-0.5">
            {problems.map((p, i) => <li key={i}>{p}</li>)}
          </ul>
        )}
      </div>

      {/* ── what is declared ─────────────────────────────────────────── */}
      <div>
        <h3 className="text-[11px] font-condensed font-bold tracking-widest uppercase text-navy mb-2">
          Declared diversions
        </h3>
        {diversions.length === 0 ? (
          <p className="text-[12px] text-txt-muted">
            None declared. Every machine is working the material it is planned for.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-[12px] border border-border-light">
              <thead className="bg-bg-soft">
                <tr className="text-left text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary">
                  <th className="px-2 py-1.5">Machine</th>
                  <th className="px-2 py-1.5">Planned</th>
                  <th className="px-2 py-1.5">Reason</th>
                  <th className="px-2 py-1.5">From</th>
                  <th className="px-2 py-1.5">To</th>
                  <th className="px-2 py-1.5"></th>
                </tr>
              </thead>
              <tbody>
                {diversions.map((d) => (
                  <tr key={d.diversion_id} className="border-t border-border-light">
                    <td className="px-2 py-1.5 font-medium text-navy">{d.equipment_name}</td>
                    <td className="px-2 py-1.5">{d.nominal_material}</td>
                    <td className="px-2 py-1.5">{d.reason_label ?? d.reason_column}</td>
                    <td className="px-2 py-1.5 tabular-nums">{d.from_date}</td>
                    <td className="px-2 py-1.5 tabular-nums">
                      {d.to_date ?? <span className="text-amber-700 font-medium">still in force</span>}
                    </td>
                    <td className="px-2 py-1.5 text-right whitespace-nowrap">
                      {!d.to_date && (
                        <button onClick={() => closeOne(d.diversion_id)}
                                title="The restriction has lifted — close the window today"
                                className="text-[11px] text-navy hover:underline inline-flex items-center gap-1 mr-3">
                          <Ban size={12} /> Close
                        </button>
                      )}
                      <button onClick={() => removeOne(d.diversion_id)}
                              title="Declared in error — the history keeps what it said"
                              className="text-[11px] text-red-700 hover:underline inline-flex items-center gap-1">
                        <Trash2 size={12} /> Remove
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* ── what it charges ──────────────────────────────────────────── */}
      {diversions.length > 0 && (
        <div>
          <h3 className="text-[11px] font-condensed font-bold tracking-widest uppercase text-navy mb-2">
            What this charges, {fromDate} to {toDate || today()}
          </h3>
          {effectLoading ? (
            <p className="text-[12px] text-txt-muted flex items-center gap-1">
              <Loader2 size={12} className="animate-spin" /> Reading the shift report…
            </p>
          ) : (
            <>
              <p className="text-[12px] text-txt-secondary mb-1">
                <strong className="text-navy tabular-nums">
                  {(effect?.total_charged_hours ?? 0).toFixed(2)} hours
                </strong>{" "}
                across {effect?.shifts.length ?? 0} shifts. No hours are typed — only shifts where
                the machine moved something other than its planned material are charged — overburden,
                silt, boulder, anything — and a shift that moved both is split by tonnage.
              </p>
              {(effect?.shifts.length ?? 0) > 0 && (
                <div className="max-h-56 overflow-y-auto border border-border-light rounded">
                  <table className="w-full text-[11px]">
                    <thead className="bg-bg-soft sticky top-0">
                      <tr className="text-left text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary">
                        <th className="px-2 py-1">Date</th>
                        <th className="px-2 py-1">Shift</th>
                        <th className="px-2 py-1">Machine</th>
                        <th className="px-2 py-1">Moved</th>
                        <th className="px-2 py-1 text-right">Run hrs</th>
                        <th className="px-2 py-1 text-right">Other qty</th>
                        <th className="px-2 py-1 text-right">Planned qty</th>
                        <th className="px-2 py-1 text-right">Charged</th>
                      </tr>
                    </thead>
                    <tbody>
                      {effect?.shifts.map((s, i) => (
                        <tr key={i} className="border-t border-border-light">
                          <td className="px-2 py-1 tabular-nums">{s.report_date}</td>
                          <td className="px-2 py-1">{s.shift_code}</td>
                          <td className="px-2 py-1">{s.equipment_name}</td>
                          <td className="px-2 py-1">{s.moved || "—"}</td>
                          <td className="px-2 py-1 text-right tabular-nums">{s.hrs.toFixed(2)}</td>
                          <td className="px-2 py-1 text-right tabular-nums">{s.worked_qty.toFixed(2)}</td>
                          <td className="px-2 py-1 text-right tabular-nums">
                            {s.nominal_qty > 0
                              ? <span className="text-amber-700">{s.nominal_qty.toFixed(2)}</span>
                              : "—"}
                          </td>
                          <td className="px-2 py-1 text-right tabular-nums font-medium text-navy">
                            {s.charged_hrs.toFixed(2)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
