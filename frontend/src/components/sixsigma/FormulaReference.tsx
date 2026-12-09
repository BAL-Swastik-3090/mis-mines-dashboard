"use client";
/**
 * Every formula used anywhere on the Six Sigma Analysis page, in one place —
 * the same pattern as the OEE / LCM calculation reference (FormulaModal.tsx),
 * so a reviewer validating a figure has exactly one place to look.
 *
 * NOTHING HERE IS RE-TYPED. Every method constant (sigma shift and cap, SPC
 * constants, FMEA score bands, minimum group sizes, histogram edges) is read
 * from the `config` the server computed with, so this reference cannot
 * describe a constant the server is not using.
 */
import { useEffect } from "react";
import { Calculator, X } from "lucide-react";
import type { SixSigmaConfig } from "./types";

type Row = { label: string; formula: string; note?: string };

const n = (v: number) => (Number.isInteger(v) ? String(v) : String(v));

function bands(cfg: SixSigmaConfig) {
  const sev = cfg.severity_bands.map(([edge, score], i) => {
    const lo = i === 0 ? null : cfg.severity_bands[i - 1][0];
    return edge == null ? `≥ ${lo} h → ${score}` : lo == null ? `< ${edge} h → ${score}` : `${lo}–${edge} h → ${score}`;
  }).join("  ·  ");
  const occ = cfg.occurrence_bands.map(([edge, score]) => `≥ ${edge}/month → ${score}`).join("  ·  ");
  const det = Object.entries(cfg.detect).map(([k, v]) => `${k} → ${v}`).join("  ·  ");
  return { sev, occ, det };
}

function groups(cfg: SixSigmaConfig) {
  const { sev, occ, det } = bands(cfg);
  const SIGMA: Row[] = [
    { label: "Attainment %", formula: "Actual ÷ Plan × 100",
      note: `Actual is SAP-posted; plan is the IMOS daily plan. The plan is the target, i.e. ${n(cfg.plan_pct)}%. Used for every KPI in the Measure table (ore, grades, OB, COB, despatch, dewatering, de-silting, shifting)` },
    { label: "DPMO", formula: "max(0, 1 − Attainment) × 1,000,000",
      note: "Shortfall against plan expressed per million — a period at or above plan has 0" },
    { label: "Process sigma", formula: `Φ⁻¹(Attainment) + ${n(cfg.sigma_shift)}`,
      note: `A plan-attainment sigma, not a defect-based one. ${n(cfg.sigma_shift)} is the conventional long-term shift; at or above plan it reads ≥ ${cfg.sigma_cap.toFixed(1)} σ (capped)` },
    { label: "Daily attainment", formula: "Day actual ÷ Day plan × 100",
      note: "Only days carrying both a plan and an actual; these days sum back to the period totals" },
    { label: "Excavator breakdown time %", formula: "Σ Breakdown hrs ÷ Σ God hrs × 100",
      note: "Fleet figures from the OEE page (God hrs = days × 24 per machine); compared with the TPM target in sop_kpi_master" },
    { label: "Goal — target attainment", formula: `⌈max(Best month, Baseline + ${n(cfg.goal_gap_close * 100)}% × (${n(cfg.plan_pct)} − Baseline))⌉, capped at ${n(cfg.plan_pct)}%`,
      note: `Best month = highest monthly ore attainment over the last ${cfg.goal_history_months} complete months (a month counts when ≥ ${n(cfg.goal_month_coverage * 100)}% of its days carry plan and actual). Target sigma uses the sigma formula above` },
    { label: "Goal — controllable loss", formula: `Controllable COPQ × (1 − ${n(cfg.goal_loss_cut * 100)}%)   (same number of days)`,
      note: "Shown only when the LCM could value the period's ore deviation" },
    { label: "Goal — time-bound", formula: `End of the ${cfg.goal_months_ahead}th month after the period's last day · sustained ${cfg.goal_sustain_months} consecutive months`,
      note: "A proposed goal for the project team to confirm — the portal stores no attainment target of its own" },
  ];
  const COPQ: Row[] = [
    { label: "COPQ", formula: "LCM ore loss (₹) + LCM for COB loss (₹)",
      note: "Exactly the LCM page's root total (KAM Wise Loss Tree) for the same dates" },
    { label: "Controllable COPQ", formula: "Σ ₹ of Controllable loss heads + COB loss",
      note: "The LCM page's Controllable figure plus COB — COB has no controllability split in LCM for COB and the project charter treats plant loss as controllable" },
    { label: "Controllable share", formula: "Controllable COPQ ÷ COPQ × 100" },
    { label: "Ore lost to plan", formula: "max(LCM Plan Ore − LCM Actual Ore, 0)   (MT)",
      note: "The LCM's actual adds an estimate for days SAP has not posted yet, so on an open period it can exceed the SAP-only actual that Attainment uses" },
    { label: "Machine share", formula: "Ore Deviation × Capacity[m] ÷ Σ Capacity",
      note: "Per-equipment LCM: only machines that lost hours carry a share, on the month's equipment excavation plan (the month the period starts in)" },
    { label: "Machine factor", formula: "Share[m] ÷ Σ Loss hrs[m]      (MT/hr)" },
    { label: "Loss head MT", formula: "Σₘ Head hrs[m] × Factor[m]",
      note: "Sums back to the Ore Deviation by construction" },
    { label: "Loss head ₹", formula: "Loss head MT × Weighted IBM rate",
      note: "Weighted rate = Σ(Plan Qty[grade] × IBM rate[grade]) ÷ Σ Plan Qty — the LCM page's costing basis" },
    { label: "COPQ by KAM", formula: "Σ Loss head ₹ by owning node, split by loss type",
      note: "Nodes and owners from the LCM settings in force on the first day of the period, as the LCM page reads them" },
  ];
  const MSA: Row[] = [
    { label: "Difference", formula: "dᵢ = Mines value − Plant value      (per matched lot)",
      note: "Cr₂O₃ % and Cr:Fe from the quality end-to-end source, where both sides are recorded" },
    { label: "Bias", formula: "d̄ = Σ dᵢ ÷ n" },
    { label: "Limits of agreement", formula: "d̄ ± 1.96 × SD(d)      (SD with n − 1)",
      note: "Bland–Altman: 95% of mine-vs-plant differences are expected inside these" },
    { label: "Paired tests", formula: "t = d̄ ÷ (SD(d) ÷ √n)   ·   Wilcoxon signed-rank on dᵢ",
      note: "p < 0.05 means the bias is statistically real; Pearson r shows how closely the two track" },
    { label: "Data completeness", formula: "Records with the field filled ÷ All records × 100",
      note: "Breakdown register fields; ore shift-log days ÷ days in period" },
  ];
  const ANALYZE: Row[] = [
    { label: "Pareto", formula: "Share = Item ÷ Σ Items × 100   ·   Cumulative = running Σ Share",
      note: "Items sorted largest first; the dashed line marks 80%" },
    { label: "Breakdowns by shift — χ²", formula: "χ² = Σ (O − E)² ÷ E,   E = n ÷ k,   df = k − 1",
      note: "Goodness of fit against an even split across the k shifts the register uses" },
    { label: "Root cause × shift — χ²", formula: "χ² = Σ (O − E)² ÷ E,   E = Row × Col ÷ N,   df = (r − 1)(c − 1)",
      note: `Test of independence; only causes with ≥ ${cfg.min_cause_events} events take part, smaller ones are listed as excluded` },
    { label: "Kruskal–Wallis", formula: "H on breakdown hours grouped by root cause",
      note: `Rank-based (no normality needed); same ≥ ${cfg.min_cause_events}-event rule` },
    { label: "Descriptives & normality", formula: "Mean, median, SD (n − 1), skew, excess kurtosis · Shapiro–Wilk, Anderson–Darling",
      note: "On repair hours and on ln(hours); p < 0.05 means not normal" },
    { label: "Histogram", formula: `Bins (h): ${cfg.hist_edges.slice(0, -1).join(" · ")} · ${cfg.hist_edges[cfg.hist_edges.length - 1]}+`,
      note: `The last bin stretches to the longest repair; the note quotes events longer than ${cfg.long_repair_hrs} h` },
    { label: "Weibull (2-parameter)", formula: "MLE fit of β (shape), η (scale), location = 0   ·   MTTR = η × Γ(1 + 1/β)",
      note: "Probability plot uses Benard's median rank F = (i − 0.3) ÷ (n + 0.4)" },
    { label: "FMEA — Severity", formula: `Mean repair hours: ${sev}` },
    { label: "FMEA — Occurrence", formula: `Events per month (days ÷ ${cfg.days_per_month}): ${occ}` },
    { label: "FMEA — Detection", formula: `Dominant root cause: ${det} · other → ${cfg.detect_default}` },
    { label: "RPN", formula: "Severity × Occurrence × Detection",
      note: "Failure families from the register; 'Other' is not one mode and is left out" },
    { label: "Rain vs attainment", formula: "Spearman ρ between daily rainfall (mm) and daily attainment %",
      note: "Needs at least 5 days with rain readings that vary" },
    { label: "Tipper fleet", formula: "Welch t · Mann–Whitney U · Levene   ·   Trips = a + b × Util %   ·   Pearson r matrix",
      note: "Make vs make on trips per active day; regression and correlation on machines with telematics. Trips/day = trips ÷ active days, trips/engine-hr = trips ÷ engine hours" },
  ];
  const IMPROVE: Row[] = [
    { label: "Ore recovered", formula: "Σ Controllable head MT × Slider %" },
    { label: "New attainment", formula: "(LCM Actual + Recovered) ÷ LCM Plan × 100",
      note: "On the LCM's plan and actual so the heads add up to the gap; new sigma uses the same sigma formula" },
    { label: "Value recovered", formula: "Recovered MT × Weighted IBM rate      (₹ L)",
      note: "Per 30 days = Value × 30 ÷ days in period" },
    { label: "Solution table", formula: "Controllable heads by ₹ at stake · Share = Head ₹ ÷ Σ Controllable ₹",
      note: "Owner, function and standing action from the LCM loss-head settings" },
    { label: "Pilot design", formula: "2ᵏ full factorial, k = largest controllable heads (up to 3)" },
  ];
  const CONTROL: Row[] = [
    { label: "Daily plant Cr %", formula: "Σ(Cr % × Yield t) ÷ Σ Yield t      (per day)",
      note: `Plant with the most Cr % days (at least ${cfg.min_plant_days}) unless one is picked` },
    { label: "I chart", formula: `CL = x̄   ·   UCL / LCL = x̄ ± ${cfg.e2} × MR̄`,
      note: `MRᵢ = |xᵢ − xᵢ₋₁|; ${cfg.e2} = 3 ÷ d₂ with d₂ = ${cfg.d2} (subgroup of 2)` },
    { label: "MR chart", formula: `UCL = ${cfg.d4} × MR̄   ·   LCL = 0` },
    { label: "σ within / overall", formula: `σw = MR̄ ÷ ${cfg.d2}   ·   σo = SD(x) with n − 1` },
    { label: "Capability", formula: "Cp = (USL − LSL) ÷ 6σw   ·   Cpk = min(USL − x̄, x̄ − LSL) ÷ 3σw",
      note: "Pp, Ppk the same with σo. No Cr spec is stored in the portal — the limits are typed on the page" },
    { label: "PPM & Z", formula: "PPM = [Φ((LSL − x̄)/σo) + 1 − Φ((USL − x̄)/σo)] × 10⁶   ·   Z = −Φ⁻¹(PPM ÷ 10⁶)" },
    { label: "c chart", formula: "c̄ = Σ breakdowns ÷ days   ·   UCL = c̄ + 3√c̄   ·   LCL = max(0, c̄ − 3√c̄)" },
    { label: "u chart", formula: "u = n ÷ (Hours ÷ 100)   ·   ū = Σ n ÷ Σ Hours × 100   ·   ū ± 3√(ū ÷ (Hours ÷ 100))",
      note: `Breakdowns per 100 engine hours; every machine with ≥ ${cfg.min_uchart_hours} h, including those with none. MTBF = Hours ÷ n` },
    { label: "Run chart", formula: "Runs about the median of daily downtime   ·   Expected ≈ days ÷ 2 + 1" },
    { label: "Signal rules", formula: "Beyond 3σ  ·  8 in a row on one side of CL  ·  6-point trend",
      note: "Western Electric rules 1–3, applied to the I, MR and c charts" },
  ];
  return { SIGMA, COPQ, MSA, ANALYZE, IMPROVE, CONTROL };
}

function Group({ title, rows, accent }: { title: string; rows: Row[]; accent: string }) {
  return (
    <div>
      <div className="font-condensed font-bold text-[11px] tracking-widest uppercase mb-2" style={{ color: accent }}>
        {title}
      </div>
      <div className="space-y-2.5">
        {rows.map((r) => (
          <div key={r.label} className="border-l-2 pl-3" style={{ borderLeftColor: accent }}>
            <div className="font-condensed font-bold text-[11.5px] text-navy">{r.label}</div>
            <div className="font-mono text-[11px] text-navy leading-relaxed whitespace-pre-wrap break-words">{r.formula}</div>
            {r.note && <div className="text-[9.5px] text-txt-muted leading-snug mt-0.5">{r.note}</div>}
          </div>
        ))}
      </div>
    </div>
  );
}

export default function FormulaReference({ open, onClose, config }: {
  open: boolean; onClose: () => void; config: SixSigmaConfig | undefined;
}) {
  // Esc to close, and stop the page behind from scrolling while open.
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prev;
    };
  }, [open, onClose]);

  if (!open || !config) return null;
  const g = groups(config);

  return (
    <div className="fixed inset-0 z-50 flex items-start sm:items-center justify-center p-3 sm:p-6 bg-black/45"
         onClick={onClose} role="dialog" aria-modal="true" aria-label="Six Sigma formula reference">
      <div className="bg-white rounded-lg shadow-xl border border-border w-full max-w-5xl max-h-[88vh] flex flex-col"
           onClick={(e) => e.stopPropagation()}>
        <div className="px-4 py-3 border-b border-border-light flex items-center gap-2 shrink-0">
          <Calculator size={15} className="text-[#3949ab]" />
          <span className="font-condensed font-bold text-[13px] text-navy tracking-widest uppercase">
            Calculation Reference — Six Sigma Analysis
          </span>
          <button onClick={onClose} aria-label="Close"
                  className="ml-auto p-1 rounded hover:bg-bg-section text-txt-muted hover:text-navy transition-colors">
            <X size={16} />
          </button>
        </div>

        <div className="p-4 overflow-y-auto space-y-5">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            <Group title="Define & Measure — attainment and sigma" rows={g.SIGMA} accent="#1565c0" />
            <Group title="Define — cost of poor quality (from the LCM)" rows={g.COPQ} accent="#ad1457" />
          </div>
          <div className="border-t border-border-light pt-4 grid grid-cols-1 lg:grid-cols-2 gap-5">
            <Group title="Measure — measurement system (mines vs plant)" rows={g.MSA} accent="#00838f" />
            <Group title="Improve — simulator and solutions" rows={g.IMPROVE} accent="#2e7d32" />
          </div>
          <div className="border-t border-border-light pt-4 grid grid-cols-1 lg:grid-cols-2 gap-5">
            <Group title="Analyze — causes, tests, distribution, FMEA" rows={g.ANALYZE} accent="#c8960c" />
            <Group title="Control — SPC, capability, stability" rows={g.CONTROL} accent="#3949ab" />
          </div>
        </div>

        <div className="px-4 py-2 border-t border-border-light bg-bg-section/40 shrink-0">
          <p className="text-[9px] font-mono text-txt-muted leading-tight">
            Sources: production plan and SAP actuals (MIS), the Lost Cost Matrix and LCM for COB (LCM page), OEE per machine
            (OEE page), quality end-to-end, plant output, the breakdown register (Why-Why), telematics engine hours, dewatering,
            de-silting and shifting plans (MineHub), SOP KPI master. Statistics are computed on the server with SciPy; only the
            simulator sliders and the capability limits are recomputed in the browser, with the same formulas.
          </p>
        </div>
      </div>
    </div>
  );
}
