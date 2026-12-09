"use client";
/**
 * Six Sigma Analysis — the KCM DMAIC project, live.
 *
 * Built from the IMS department's static DMAIC report, with every figure now
 * computed from the platform's own data for whatever period the date filter
 * holds: Define (problem and cost), Measure (baseline sigma, measurement
 * system), Analyze (Pareto, hypothesis tests, distribution, FMEA), Improve
 * (what-if simulator, solutions, pilot design), Control (SPC, capability,
 * control plan).
 *
 * All the statistics are worked out on the server (services/six_sigma.py);
 * the browser only recomputes the two things a person changes by hand — the
 * simulator sliders and the capability spec limits.
 */
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Info, Loader2, Sigma } from "lucide-react";
import api from "@/lib/api";
import { useDateFilter } from "@/contexts/useDateFilter";
import { Alert, Chip, PageHeader, Tabs } from "@/components/minehub/ui";
import type { SixSigmaResponse } from "@/components/sixsigma/types";
import { capText, fmt, lcmGap, niceDate } from "@/components/sixsigma/shared";
import DefinePanel from "@/components/sixsigma/DefinePanel";
import MeasurePanel from "@/components/sixsigma/MeasurePanel";
import AnalyzePanel from "@/components/sixsigma/AnalyzePanel";
import ImprovePanel from "@/components/sixsigma/ImprovePanel";
import ControlPanel from "@/components/sixsigma/ControlPanel";
import FormulaReference from "@/components/sixsigma/FormulaReference";

type Phase = "define" | "measure" | "analyze" | "improve" | "control";

/** A letter badge in the tab, the way the DMAIC report marks its phases. */
function letter(l: string) {
  const Badge = ({ className = "" }: { className?: string }) => (
    <span className={`inline-flex w-4 h-4 items-center justify-center rounded-full bg-current text-[9.5px] font-bold ${className}`}>
      <span className="text-white">{l}</span>
    </span>
  );
  return Badge;
}

const PHASES: { id: Phase; label: string; icon: React.ElementType; q: string }[] = [
  { id: "define", label: "Define", icon: letter("D"), q: "What is the problem, what does it cost, and what is the goal?" },
  { id: "measure", label: "Measure", icon: letter("M"), q: "How big is the gap, and can we trust the data?" },
  { id: "analyze", label: "Analyze", icon: letter("A"), q: "Which Xs drive Y, and are the differences statistically real?" },
  { id: "improve", label: "Improve", icon: letter("I"), q: "What will we change, and what is it worth?" },
  { id: "control", label: "Control", icon: letter("C"), q: "Is the process stable and capable — and how do we keep the gains?" },
];

export default function SixSigmaSection() {
  const from = useDateFilter((x) => x.apiFrom);
  const to = useDateFilter((x) => x.apiTo);
  const [phase, setPhase] = useState<Phase>("define");
  // The plant for the Cr % charts. Unset, the server picks the plant with the
  // most Cr % days in the period — from the data, not a fixed code.
  const [plant, setPlant] = useState<string | undefined>(undefined);
  const [showFormulae, setShowFormulae] = useState(false);

  const q = useQuery<SixSigmaResponse>({
    queryKey: ["six-sigma", from, to, plant ?? ""],
    // The server computes LCM, OEE and the full statistics set; a cold period
    // takes ~20 s, so allow more than the global 60 s on a busy server.
    queryFn: async () =>
      (await api.get("/six-sigma", { params: { from_date: from, to_date: to, plant }, timeout: 120000 })).data,
    staleTime: 5 * 60 * 1000,
    placeholderData: (prev) => prev,
  });

  const d = q.data;
  // While a new period loads, the previous period's figures stay on screen so
  // the page does not go blank — so say plainly that they are being replaced.
  const switching = q.isFetching && q.isPlaceholderData;   // new dates or plant
  const refreshing = q.isFetching && !q.isPlaceholderData && !q.isLoading;   // same dates, refresh
  const current = PHASES.find((p) => p.id === phase)!;
  const ore = d?.kpis.find((k) => k.key === "ore");
  const w = d?.breakdowns?.window;

  return (
    <div className="space-y-4">
      <PageHeader
        lead="Six Sigma" rest="Analysis" icon={Sigma} tone="indigo"
        subtitle="DMAIC — closing the ore plan-attainment gap and reducing controllable loss (COPQ). Every figure is computed live for the selected period."
        actions={d && (
          <div className="flex flex-wrap items-center gap-2">
            {switching || refreshing ? (
              <Chip tone="amber" dot={false}>
                <Loader2 className="w-3 h-3 animate-spin" />
                Updating {niceDate(from)} – {niceDate(to)}…
              </Chip>
            ) : (
              <Chip tone="slate">{niceDate(d.from_date)} – {niceDate(d.to_date)}</Chip>
            )}
            {ore?.attainment != null && !switching && (
              <Chip tone="indigo">Ore {fmt(ore.attainment)}% · {ore.capped ? capText(d.config) : fmt(ore.sigma, 2)} σ</Chip>
            )}
            {/* Every formula on the page, the same way the OEE / LCM page offers its own. */}
            <button
              type="button"
              onClick={() => setShowFormulae(true)}
              title="View all Six Sigma formulae"
              aria-label="View all Six Sigma formulae"
              className="w-6 h-6 rounded-full border border-[#9fa8da] bg-[#e8eaf6] text-[#3949ab]
                         flex items-center justify-center hover:bg-[#c5cae9] transition-colors shrink-0"
            >
              <Info size={13} />
            </button>
          </div>
        )}
      />
      <FormulaReference open={showFormulae} onClose={() => setShowFormulae(false)} config={d?.config} />

      <div className="flex flex-wrap items-center justify-between gap-3">
        <Tabs tabs={PHASES.map((p) => ({ id: p.id, label: p.label, icon: p.icon, tone: "indigo" as const }))}
              value={phase} onChange={setPhase} />
        <p className="text-[12.5px] text-txt-muted italic">{current.q}</p>
      </div>

      {q.isLoading ? (
        <div className="py-24 flex flex-col items-center gap-3 text-txt-muted">
          <Loader2 className="w-6 h-6 animate-spin text-gold" />
          <p className="text-[13px]">Computing the DMAIC statistics for this period…</p>
          <p className="text-[11.5px] text-txt-light">LCM, OEE, quality and the breakdown register are read together — this can take about 20 seconds.</p>
        </div>
      ) : q.isError || !d ? (
        <Alert tone="error">Could not load the Six Sigma analysis. {String((q.error as Error)?.message ?? "")}</Alert>
      ) : (
        <>
          {switching && (
            <div role="status" aria-live="polite"
                 className="sticky top-2 z-20 overflow-hidden rounded-lg border border-amber-ring bg-amber-bg shadow-sm">
              <div className="flex items-center gap-2.5 px-4 py-2.5 text-[12.5px] text-amber">
                <Loader2 className="w-4 h-4 animate-spin shrink-0" />
                <span>
                  <b>Updating to {niceDate(from)} – {niceDate(to)}.</b> The figures below are still for{" "}
                  {niceDate(d.from_date)} – {niceDate(d.to_date)} and will be replaced in a few seconds.
                </span>
              </div>
              <div className="h-0.5 w-full bg-amber animate-pulse" />
            </div>
          )}
          {/* The old period, faded and inert, until the new one arrives. */}
          <div className={`space-y-4 transition-opacity duration-200 ${switching ? "opacity-40 pointer-events-none select-none" : ""}`}
               aria-busy={switching}>
          {d.errors.length > 0 && (
            <Alert tone="warning">Some sources could not be read, so their panels are empty: {d.errors.join("; ")}</Alert>
          )}
          {lcmGap(d) && <Alert tone="info">{lcmGap(d)}</Alert>}
          {w?.no_overlap && phase !== "define" && (
            <Alert tone="info">
              The breakdown register covers {niceDate(w.extent_from!)} – {niceDate(w.extent_to!)}, so breakdown panels are empty for
              this period. Pick dates inside that range to see them.
            </Alert>
          )}
          {w?.sources?.some((s) => s.source === "sap") && phase !== "define" && (
            <Alert tone="info">
              Breakdown panels: {w.sources.map((s) => `${niceDate(s.from)} – ${niceDate(s.to)} from ${s.source === "sap"
                ? "SAP maintenance notifications (IW29 · M2), root cause = SAP's RCFA code"
                : "the Why-Why register, with its root-cause analysis"} (${s.n} breakdowns)`).join("; ")}.
              {w.extent_to && <> The Why-Why register has entries up to {niceDate(w.extent_to)}; later breakdowns are read from SAP until their Why-Why is filed.</>}
            </Alert>
          )}
          {w?.clamped && !w.no_overlap && (
            <Alert tone="info">Breakdown panels use the register&apos;s overlap with this period: {niceDate(w.from!)} – {niceDate(w.to!)}.</Alert>
          )}

          {phase === "define" && <DefinePanel d={d} />}
          {phase === "measure" && <MeasurePanel d={d} />}
          {phase === "analyze" && <AnalyzePanel d={d} />}
          {phase === "improve" && <ImprovePanel d={d} />}
          {phase === "control" && <ControlPanel d={d} onPlant={setPlant} />}

          <p className="pt-2 text-[11.5px] text-txt-light leading-relaxed border-t border-border-light">
            <b className="text-txt-muted">Method notes.</b> Every target, owner, action and list on this page is read from the portal;
            where the portal holds none the page says &ldquo;not set in the portal&rdquo;. Attainment is measured against the plan (plan = 100%).
            Process sigma is a <i>plan-attainment</i> sigma: σ = Φ⁻¹(attainment) + {d.config.sigma_shift}, capped at ≥ {d.config.sigma_cap} σ at
            or above plan — a management indicator, not a defect-based one. Control limits: I-MR (d₂ = {d.config.d2}, D₄ = {d.config.d4}), c-chart
            (Poisson), u-chart (variable n, ū from the whole fleet, machines with ≥ {d.config.min_uchart_hours} h). Root causes with fewer
            than {d.config.min_cause_events} events are excluded from the tests. LCM valuation is planned ore × IBM weighted rate — revenue
            at risk, not margin.
          </p>
          </div>
        </>
      )}
    </div>
  );
}
