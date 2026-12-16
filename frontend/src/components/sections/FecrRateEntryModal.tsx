"use client";
/**
 * The contribution rate AMIRA prices lost chromium at.
 *
 * ── WHAT THIS IS NOT ─────────────────────────────────────────────────────────
 * Every other form in this hub records something that HAPPENED — a day's
 * tonnage, a month's plan, a survey's statement. This one sets a price, and a
 * price applies to a span of time rather than to a date. So the screen is a
 * list of PERIODS, and filing a new rate means adding one, never overwriting
 * the last.
 *
 * That is the whole reason the table is dated. One editable "current NSR"
 * would mean typing December's price silently repriced every report ever run,
 * including the June figures somebody read out in a meeting. A report uses the
 * period in force in the month it ends in, so a past month reproduces.
 *
 * ── WHY THE DATE IS A MONTH AND NOT A DAY ────────────────────────────────────
 * Because the read is monthly: services/fecr_rates.py matches the period on
 * the first of the month a report ENDS in. A rate filed as the 14th would be
 * stored honestly and then match nothing between the 1st and the 13th — it
 * would look like the save had failed. The server normalises to the first of
 * the month; the form only ever offers a month, so the two agree.
 *
 * ── THE CHROMIUM CONTENT IS TYPED AS A PERCENTAGE, STORED AS A FRACTION ──────
 * The table holds 0.6000 because that is how the formula divides by it. A box
 * labelled "0–1" is an invitation to type 60 and be out by a factor of a
 * hundred, so the box says % and this file divides. The server still refuses
 * anything above 1, which is the backstop for everything that is not this
 * form.
 *
 * ── WHAT IS DELIBERATELY NOT HERE ────────────────────────────────────────────
 * The 104/152 that turns Cr2O3 into Cr. It is stoichiometry, not policy, and a
 * box offering to change it would let somebody move every Net Chromium figure
 * on the AMIRA screen with nothing to show it had been touched. It is stated
 * on this screen as a constant so that its absence reads as a decision rather
 * than an omission.
 */
import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  IndianRupee, Loader2, CheckCircle2, AlertTriangle, Trash2, Info, Lock,
} from "lucide-react";
import api from "@/lib/api";
import FormShell from "@/components/ui/FormShell";

const MONTHS = ["January", "February", "March", "April", "May", "June", "July",
  "August", "September", "October", "November", "December"];

interface Period {
  rate_id: number;
  effective_from: string;
  nsr_per_mt: number;
  variable_cost_per_mt: number;
  /** Rs per tonne of Cr2O3 — the only term AMIRA now prices a loss with. */
  cr2o3_value_per_t: number;
  contribution_per_mt: number;
  fecr_cr_content: number;
  lacs_per_mt_chromium: number;
  note: string | null;
  entered_by: string;
  entered_at: string | null;
  updated_by: string | null;
  updated_at: string | null;
}

interface PeriodList {
  periods: Period[];
  may_edit: boolean;
}

const rupee = (v: number | null | undefined) =>
  v == null ? "—" : "₹" + v.toLocaleString("en-IN", {
    maximumFractionDigits: 2,
  });

const n = (v: number | null | undefined, dp = 2) =>
  v == null ? "—" : v.toLocaleString("en-IN", {
    minimumFractionDigits: dp, maximumFractionDigits: dp,
  });

/** "November 2026" from "2026-11-01". Never `new Date(iso)` — that reads a
 *  bare date as UTC midnight and shows the month before in any zone behind
 *  it, which is how a period would appear to start a month early. */
function monthOf(iso: string): string {
  const [y, m] = iso.split("-");
  const i = Number(m) - 1;
  return MONTHS[i] ? `${MONTHS[i]} ${y}` : iso;
}

export default function FecrRateEntryModal({
  open, onClose, onSaved, inline,
}: {
  open: boolean;
  /** True on its own screen under Daily Entry Hub. See FormShell. */
  inline?: boolean;
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}) {
  const now = new Date();
  const [year, setYear] = useState(now.getFullYear());
  const [month, setMonth] = useState(now.getMonth() + 1);
  const [nsr, setNsr] = useState("");
  const [vcost, setVcost] = useState("");
  const [crPct, setCrPct] = useState("");
  const [oxide, setOxide] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  /* Escape and the scroll lock are dialog behaviours and both would be bugs
     inline: there is nothing covered to put back, and the lock is held on the
     body the form itself sits on. Same reasoning as every other form here. */
  useEffect(() => {
    if (!open || inline) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, inline, onClose]);

  const list = useQuery<PeriodList>({
    queryKey: ["fecr-rates"],
    queryFn: async () => (await api.get("/fecr-rates")).data,
    enabled: open,
    staleTime: 10 * 1000,
  });

  const periods = useMemo(() => list.data?.periods ?? [], [list.data]);
  const mayEdit = list.data?.may_edit ?? false;

  const effective = `${year}-${String(month).padStart(2, "0")}-01`;

  /* The period this month would REPLACE, if any. Found here rather than asked
     of the server: the list is already loaded and the key is the date, so a
     round trip would only tell us what is on screen. */
  const existing = periods.find((p) => p.effective_from === effective) ?? null;

  /* What AMIRA uses today. The newest period that has already started — the
     same "latest effective on or before" rule the service applies, over a
     list that is already sorted newest first. */
  const inForce = useMemo(() => {
    const today = new Date().toISOString().slice(0, 10);
    return periods.find((p) => p.effective_from <= today) ?? null;
  }, [periods]);

  /* ── the live preview ──────────────────────────────────────────────────
     Computed from what is in the boxes, with the SAME arithmetic the service
     runs, so the figure somebody checks before saving is the figure that will
     appear on AMIRA. A rate typed with a digit missing is visible here; found
     on the dashboard a month later it is not obviously a typo at all. */
  const fNsr = Number(nsr);
  const fVar = Number(vcost);
  const fCr = Number(crPct) / 100;
  const fOxide = Number(oxide);
  const filled = nsr !== "" && vcost !== "" && crPct !== "" && oxide !== "";
  const numeric = filled && [fNsr, fVar, fCr, fOxide].every(Number.isFinite);
  const contribution = numeric ? fNsr - fVar : null;
  /* WHAT A LOST TONNE OF CHROMIUM COSTS, by the formula AMIRA actually runs:
     back to the oxide (x 152/104) and priced there. The FeCr terms above are
     still filed, but they no longer produce this number — so this preview
     must not be computed from them, or the screen would promise a figure the
     report does not produce. */
  const perMtCr = numeric && fOxide > 0
    ? (fOxide * (152 / 104)) / 100000 : null;
  const badOxide = oxide !== "" && !(fOxide > 0);
  const lossMaking = numeric && fVar > fNsr;
  const badCr = crPct !== "" && (!(fCr > 0) || fCr > 1);

  function prefill(p: Period) {
    const [y, m] = p.effective_from.split("-");
    setYear(Number(y));
    setMonth(Number(m));
    setNsr(String(p.nsr_per_mt));
    setVcost(String(p.variable_cost_per_mt));
    setCrPct(String(p.fecr_cr_content * 100));
    setOxide(String(p.cr2o3_value_per_t));
    setError(null);
    setDone(null);
  }

  async function submit() {
    setBusy(true);
    setError(null);
    setDone(null);
    try {
      const { data } = await api.post("/fecr-rates", {
        effective_from: effective,
        nsr_per_mt: fNsr,
        variable_cost_per_mt: fVar,
        // The server wants the fraction; the box asked for a percentage.
        fecr_cr_content: fCr,
        cr2o3_value_per_t: fOxide,
      });
      setDone(
        (data.replaced ? "Corrected " : "Filed ") + monthOf(effective) +
        " — " + rupee(data.cr2o3_value_per_t) + "/t Cr\u2082O\u2083." +
        (data.warning ? " " + data.warning : ""));
      await list.refetch();
      await onSaved();
    } catch (e) {
      const d = (e as { response?: { data?: { detail?: string } } })
        .response?.data?.detail;
      setError(d || "Could not save that rate.");
    } finally {
      setBusy(false);
    }
  }

  async function remove(p: Period) {
    const m = monthOf(p.effective_from);
    if (!window.confirm(
      `Remove the period starting ${m}?\n\n` +
      `Every AMIRA report from ${m} onwards — up to the next period — will ` +
      `be repriced on whichever period comes before it. If there is none, ` +
      `those months will show no Monetary Chromium Loss at all.`)) return;
    setBusy(true);
    setError(null);
    try {
      await api.delete(`/fecr-rates/${p.effective_from}`);
      setDone(`Removed the period starting ${m}.`);
      await list.refetch();
      await onSaved();
    } catch (e) {
      const d = (e as { response?: { data?: { detail?: string } } })
        .response?.data?.detail;
      setError(d || "Could not remove that period.");
    } finally {
      setBusy(false);
    }
  }

  if (!open) return null;

  const canSave = mayEdit && numeric && !badCr && !badOxide
                  && fNsr > 0 && fVar >= 0 && !busy;

  return (
    <FormShell
      inline={inline}
      maxW="max-w-3xl"
      inlineMax="max-w-[1120px]"
      label="Contribution rate"
      onClose={onClose}
    >
      {/* ── 1 · what this prices ─────────────────────────────────────────── */}
      <div className="px-4 py-3 border-b border-border-light flex items-start gap-3">
        <IndianRupee size={18} className="text-accent mt-0.5 shrink-0" />
        <div className="min-w-0">
          <h2 className="font-condensed text-[15px] font-extrabold text-navy uppercase tracking-wide">
            Contribution Rate
          </h2>
          <p className="text-[11px] text-txt-muted leading-relaxed mt-0.5">
            What a tonne of lost chromium is worth, as the Cr₂O₃ it was weighed
            and assayed as. Every Monetary Chromium Loss figure on AMIRA is
            calculated from the period in force for the month being reported.
            The ferro-chrome terms are still recorded here, but no longer price
            anything.
          </p>
        </div>
      </div>

      {/* What the dashboard is using right now, so the first thing on the
          screen answers the question somebody opened it with. */}
      {!list.isLoading && (
        <div className="px-4 py-2 bg-bg-section/60 border-b border-border-light">
          {inForce ? (
            <p className="text-[11px] text-txt-secondary leading-relaxed">
              <strong className="text-navy">In force now</strong> — the period
              from {monthOf(inForce.effective_from)}:{" "}
              <strong>{rupee(inForce.cr2o3_value_per_t)}</strong> per tonne of
              Cr₂O₃, which makes one MT of lost chromium worth{" "}
              <strong>{n(inForce.lacs_per_mt_chromium, 4)} Rs. Lacs</strong>.
              {" "}Also on record: NSR {rupee(inForce.nsr_per_mt)} − variable
              cost {rupee(inForce.variable_cost_per_mt)} ={" "}
              {rupee(inForce.contribution_per_mt)} per MT FeCr at{" "}
              {n(inForce.fecr_cr_content * 100, 2)}% Cr.
            </p>
          ) : (
            <p className="text-[11px] text-amber-900 leading-relaxed flex items-start gap-1.5">
              <AlertTriangle size={12} className="text-amber-600 mt-0.5 shrink-0" />
              <span>
                <strong>No rate has been filed.</strong> Until one is, AMIRA
                shows the chromium losses but no Monetary Chromium Loss at all —
                deliberately, because a rupee figure priced at a number nobody
                can point at is worse than a blank one.
              </span>
            </p>
          )}
        </div>
      )}

      {/* ── 2 · the period being filed ───────────────────────────────────── */}
      <div className="px-4 py-3">
        <div className="flex flex-wrap items-end gap-3">
          <div>
            <label className="block text-[10px] font-bold uppercase tracking-wide text-txt-light mb-1">
              Applies from
            </label>
            <div className="flex gap-2">
              <select
                value={month}
                onChange={(e) => { setMonth(Number(e.target.value)); setDone(null); }}
                disabled={!mayEdit}
                className="px-2 py-1.5 rounded border border-border text-[12px] bg-white
                           disabled:bg-bg-section disabled:text-txt-muted"
              >
                {MONTHS.map((m, i) => (
                  <option key={m} value={i + 1}>{m}</option>
                ))}
              </select>
              <input
                type="number"
                value={year}
                onChange={(e) => { setYear(Number(e.target.value)); setDone(null); }}
                disabled={!mayEdit}
                className="w-[86px] px-2 py-1.5 rounded border border-border text-[12px]
                           disabled:bg-bg-section disabled:text-txt-muted"
              />
            </div>
          </div>

          <Field label="NSR" unit="₹ / MT FeCr" value={nsr}
                 onChange={setNsr} disabled={!mayEdit} />
          <Field label="Variable cost" unit="₹ / MT FeCr" value={vcost}
                 onChange={setVcost} disabled={!mayEdit} />
          <Field label="FeCr chromium" unit="% Cr" value={crPct}
                 onChange={setCrPct} disabled={!mayEdit} step="0.01" />
          {/* THE ONE BOX THAT MOVES AMIRA'S MONEY. The three above are filed
              for the record; this is what every Monetary Chromium Loss on the
              screen is calculated from. */}
          <Field label="Cr₂O₃ value" unit="₹ / tonne Cr₂O₃" value={oxide}
                 onChange={setOxide} disabled={!mayEdit} />
        </div>

        {/* ── 3 · what it will do ──────────────────────────────────────────
            The arithmetic, before it is saved rather than after. A figure
            with a digit missing is obvious here and invisible on a
            dashboard a month later. */}
        {numeric && !badCr && !badOxide && (
          <div className="mt-3 rounded border border-border-light bg-bg-section/40 px-3 py-2">
            {/* THE FIGURE THAT ACTUALLY REACHES AMIRA IS STATED FIRST, and
                it comes only from the Cr2O3 value. The FeCr line below is
                kept because the period still records it, but it is labelled
                as a record rather than left to read like the working behind
                the number above it — which is what it used to be. */}
            <p className="text-[11px] text-txt-secondary leading-relaxed">
              One MT of lost chromium is{" "}
              <strong>{n((152 / 104), 4)} t of Cr₂O₃</strong> at{" "}
              {rupee(fOxide)}/t
              {perMtCr != null && (
                <> — worth{" "}
                  <strong className="text-navy">{n(perMtCr, 4)} Rs. Lacs</strong>{" "}
                  on every Monetary Chromium Loss cell in AMIRA.</>
              )}
            </p>
            <p className="text-[11px] text-txt-light mt-1 leading-relaxed">
              Also recorded, and no longer used to price a loss: contribution{" "}
              <strong>{rupee(contribution)}</strong> per MT FeCr
              ({rupee(fNsr)} − {rupee(fVar)}), at {n(Number(crPct), 2)}% Cr.
            </p>
            {existing && (
              <p className="text-[11px] text-amber-900 mt-1.5 leading-relaxed">
                <strong>{monthOf(effective)} already has a period</strong> —
                NSR {rupee(existing.nsr_per_mt)}, variable cost{" "}
                {rupee(existing.variable_cost_per_mt)},{" "}
                {n(existing.fecr_cr_content * 100, 2)}% Cr,{" "}
                {rupee(existing.cr2o3_value_per_t)}/t Cr₂O₃. Saving corrects
                it rather than adding another.
              </p>
            )}
            {lossMaking && (
              <p className="text-[11px] text-amber-900 mt-1.5 leading-relaxed flex items-start gap-1.5">
                <AlertTriangle size={12} className="text-amber-600 mt-0.5 shrink-0" />
                <span>
                  Variable cost is above NSR, so contribution is negative.
                  That is allowed — it is what a bad market looks like — and
                  AMIRA will show those months&rsquo; loss cells in brackets.
                </span>
              </p>
            )}
          </div>
        )}

        {badCr && (
          <p className="mt-2 text-[11px] text-danger">
            Chromium content is a percentage of the ferro-chrome — 60 means
            60%. It has to be above 0 and not more than 100.
          </p>
        )}

        {/* The one number on this screen that is NOT editable, stated rather
            than left out, so its absence reads as a decision. */}
        <p className="mt-2 text-[10.5px] text-txt-light leading-relaxed flex items-start gap-1.5">
          <Info size={11} className="mt-0.5 shrink-0" />
          <span>
            Net Chromium also multiplies by 104/152 = 0.68421, converting
            Cr<sub>2</sub>O<sub>3</sub> to chromium metal. That is the
            molecular weight of the two, so it is not editable here and never
            changes.
          </span>
        </p>

        {error && <p className="mt-3 text-[11px] text-danger">{error}</p>}
        {done && (
          <p className="mt-3 text-[11px] text-success font-semibold inline-flex items-start gap-1.5">
            <CheckCircle2 size={13} className="mt-0.5 shrink-0" /> {done}
          </p>
        )}
      </div>

      {/* ── 4 · the history ──────────────────────────────────────────────── */}
      <div className="px-4 pb-3">
        <h3 className="text-[10px] font-bold uppercase tracking-wide text-txt-light mb-1.5">
          Every period, newest first
        </h3>
        {list.isLoading ? (
          <p className="text-[11px] text-txt-muted">Loading…</p>
        ) : periods.length === 0 ? (
          <p className="text-[11px] text-txt-muted">Nothing filed yet.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-[11px]">
              <thead>
                <tr className="text-txt-light uppercase tracking-wide text-[9.5px]">
                  <th className="text-left font-bold py-1 pr-3">From</th>
                  <th className="text-right font-bold py-1 pr-3">NSR</th>
                  <th className="text-right font-bold py-1 pr-3">Var cost</th>
                  <th className="text-right font-bold py-1 pr-3">Contribution</th>
                  <th className="text-right font-bold py-1 pr-3">% Cr</th>
                  <th className="text-right font-bold py-1 pr-3">₹ / t Cr₂O₃</th>
                  <th className="text-right font-bold py-1 pr-3">Rs. Lacs / MT Cr</th>
                  <th className="w-8" />
                </tr>
              </thead>
              <tbody className="divide-y divide-border-light/70">
                {periods.map((p) => (
                  <tr
                    key={p.rate_id}
                    className={`hover:bg-bg-section/40 ${
                      inForce && p.rate_id === inForce.rate_id
                        ? "bg-bg-section/50" : ""}`}
                  >
                    <td className="py-1.5 pr-3 font-semibold text-navy whitespace-nowrap">
                      {monthOf(p.effective_from)}
                      {inForce && p.rate_id === inForce.rate_id && (
                        <span className="ml-1.5 text-[9px] font-bold uppercase text-accent">
                          in force
                        </span>
                      )}
                    </td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{rupee(p.nsr_per_mt)}</td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{rupee(p.variable_cost_per_mt)}</td>
                    <td className={`py-1.5 pr-3 text-right tabular-nums font-semibold ${
                      p.contribution_per_mt < 0 ? "text-danger" : "text-navy"}`}>
                      {rupee(p.contribution_per_mt)}
                    </td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">
                      {n(p.fecr_cr_content * 100, 2)}
                    </td>
                    <td className="py-1.5 pr-3 text-right tabular-nums font-semibold text-navy">
                      {rupee(p.cr2o3_value_per_t)}
                    </td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">
                      {n(p.lacs_per_mt_chromium, 4)}
                    </td>
                    <td className="py-1.5 text-right">
                      {mayEdit && (
                        <div className="flex items-center justify-end gap-1">
                          <button
                            onClick={() => prefill(p)}
                            className="px-1.5 py-0.5 rounded text-[10px] font-semibold
                                       text-txt-secondary hover:bg-bg-section"
                            title="Load this period into the form above"
                          >
                            Edit
                          </button>
                          <button
                            onClick={() => remove(p)}
                            disabled={busy}
                            className="p-1 rounded text-txt-light hover:text-danger
                                       hover:bg-danger/10 disabled:opacity-40"
                            title="Remove this period"
                          >
                            <Trash2 size={12} />
                          </button>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* ── 5 · footer ───────────────────────────────────────────────────── */}
      <div className="px-4 py-3 border-t border-border-light bg-bg-soft flex items-center gap-2">
        {!mayEdit && !list.isLoading && (
          <p className="text-[11px] text-txt-muted inline-flex items-center gap-1.5">
            <Lock size={12} /> You may read these rates but not set them.
          </p>
        )}
        <div className="ml-auto flex items-center gap-2">
          <button
            onClick={onClose}
            className="px-3 py-1.5 rounded border border-border text-[12px] font-semibold
                       text-txt-secondary hover:bg-bg-section transition-colors"
          >
            {inline ? "Cancel" : "Close"}
          </button>
          <button
            onClick={submit}
            disabled={!canSave}
            className="px-4 py-1.5 rounded bg-navy text-white text-[12px] font-semibold
                       disabled:opacity-40 disabled:cursor-not-allowed hover:bg-navy/90
                       transition-colors inline-flex items-center gap-1.5"
          >
            {busy && <Loader2 size={12} className="animate-spin" />}
            {existing ? "Correct this period" : "File this period"}
          </button>
        </div>
      </div>
    </FormShell>
  );
}

/** One figure box. Its own component because the three are identical apart
 *  from their words, and three copies is where the fourth one drifts. */
function Field({
  label, unit, value, onChange, disabled, step = "0.01",
}: {
  label: string;
  unit: string;
  value: string;
  onChange: (v: string) => void;
  disabled?: boolean;
  step?: string;
}) {
  return (
    <div>
      <label className="block text-[10px] font-bold uppercase tracking-wide text-txt-light mb-1">
        {label} <span className="font-normal normal-case text-txt-light/70">{unit}</span>
      </label>
      <input
        type="number"
        step={step}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        disabled={disabled}
        className="w-[140px] px-2 py-1.5 rounded border border-border text-[12px]
                   text-right tabular-nums disabled:bg-bg-section disabled:text-txt-muted"
      />
    </div>
  );
}
