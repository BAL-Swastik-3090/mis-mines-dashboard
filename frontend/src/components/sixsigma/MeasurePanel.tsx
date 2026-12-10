"use client";
/** M — Measure: how big the gap is, and whether the data can be trusted. */
import { BarChart3, CalendarRange, ClipboardCheck, FlaskConical, ListChecks, Sigma, Table2 } from "lucide-react";
import { Chip, Td, Th } from "@/components/minehub/ui";
import type { Breakdowns, Msa, SixSigmaResponse } from "./types";
import {
  AXIS_LABEL, AXIS_NAME, COL, ChartNote, EChart, Insight, NoData, Panel, SPLIT, SigPill, StatLine, TOOLTIP,
  capText, dayLabel, fmt, fmtP, niceDate, ragColor, ragLabel, ragTone, refLine,
} from "./shared";

/** The portal table behind each KPI key — a description of the data, not data. */
const KPI_SOURCE: Record<string, string> = {
  ore: "SAP production (plant 1200) · mines_daily_excavation_plan",
  hg: "SAP production · mines_daily_excavation_plan", mg: "SAP production · mines_daily_excavation_plan",
  lg: "SAP production · mines_daily_excavation_plan", ob: "SAP production · mines_daily_excavation_plan",
  cob: "SAP production (plant 1210) · mines_cobp_plan", despatch: "SAP outbound despatch · mines_despatch_plan",
  dewatering: "minehub.dewatering_daily_data", desilting: "minehub.desilting_plan · SAP day-wise excavation",
};

export default function MeasurePanel({ d }: { d: SixSigmaResponse }) {
  // Attainment is measured against the plan, so the target line is the plan.
  const target = d.config.plan_pct;
  const K = d.kpis.filter((k) => k.attainment != null);

  const kpiOption = {
    grid: { top: 14, right: 16, bottom: 8, left: 8, containLabel: true },
    tooltip: {
      ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" },
      formatter: (ps: { dataIndex: number }[]) => {
        const k = K[ps[0].dataIndex];
        return `<b>${k.label}</b><br/>Attainment ${fmt(k.attainment)}% (${fmt(k.actual, 0)} / ${fmt(k.plan, 0)} ${k.uom})`
          + `<br/>Sigma ${k.capped ? capText(d.config) : fmt(k.sigma, 2)} · DPMO ${fmt(k.dpmo, 0)}`;
      },
    },
    xAxis: { type: "category", data: K.map((k) => k.label), axisLabel: { ...AXIS_LABEL, interval: 0 }, axisTick: { show: false } },
    yAxis: { type: "value", max: 110, name: "Attainment %", nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: [
      {
        type: "bar", barMaxWidth: 40,
        data: K.map((k) => ({ value: Math.min(k.attainment ?? 0, 110), itemStyle: { color: ragColor(k.attainment, target), borderRadius: [3, 3, 0, 0] } })),
        label: { show: true, position: "top", formatter: (p: { value: number }) => `${fmt(p.value)}%`, fontSize: 10.5, color: COL.navy, fontFamily: "IBM Plex Mono" },
      },
      refLine(`Plan ${target}%`, target, K.length, COL.navy),
    ],
  };

  const D = d.daily;
  const dailyOption = {
    grid: { top: 14, right: 16, bottom: 8, left: 8, containLabel: true },
    tooltip: {
      ...TOOLTIP, trigger: "axis",
      formatter: (ps: { dataIndex: number }[]) => {
        const p = D[ps[0].dataIndex];
        return `<b>${dayLabel(p.date)}</b><br/>${fmt(p.actual, 0)} / ${fmt(p.plan, 0)} MT · ${fmt(p.attainment)}%`;
      },
    },
    xAxis: { type: "category", data: D.map((p) => dayLabel(p.date)), axisLabel: AXIS_LABEL, axisTick: { show: false } },
    yAxis: { type: "value", name: "Attainment %", nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: [
      {
        type: "bar", barMaxWidth: 18,
        data: D.map((p) => ({ value: p.attainment, itemStyle: { color: ragColor(p.attainment, target), borderRadius: [2, 2, 0, 0] } })),
      },
      refLine(`Plan ${target}%`, target, D.length, COL.navy),
    ],
  };
  const below = D.filter((p) => p.attainment < target).length;
  const onPlan = K.filter((k) => (k.attainment ?? 0) >= target).length;
  const kBest = K.length ? K.reduce((a, b) => ((b.attainment ?? 0) > (a.attainment ?? 0) ? b : a)) : null;
  const kWorst = K.length ? K.reduce((a, b) => ((b.attainment ?? 0) < (a.attainment ?? 0) ? b : a)) : null;
  const dBest = D.length ? D.reduce((a, b) => (b.attainment > a.attainment ? b : a)) : null;
  const dWorst = D.length ? D.reduce((a, b) => (b.attainment < a.attainment ? b : a)) : null;
  const sources = [
    ...d.kpis.map((k) => ({ metric: `${k.label} plan / actual`, source: KPI_SOURCE[k.key] ?? (k.key.startsWith("shift_") ? "minehub.shifting_plan / shifting_actual" : "—") })),
    ...(d.targets?.ctq ?? []).filter((c) => c.driver !== "Volume").map((c) => ({ metric: c.measure, source: c.source })),
    { metric: "Loss hours, ₹ by head, owner & action", source: "IMOS shift log · minehub.lcm_loss_head_setting" },
    { metric: "Breakdowns, cause, shift", source: "Why-Why register (SAP PM notifications)" },
    { metric: "Plant Cr %", source: "SAP furnace composite (in-process inspection)" },
  ];

  return (
    <div className="space-y-4">
      <div className="grid gap-4 xl:grid-cols-3">
        <Panel title="KPI baseline — plan attainment & process sigma" icon={BarChart3} className="xl:col-span-2"
               subtitle={`σ = Φ⁻¹(attainment) + ${d.config.sigma_shift} shift · DPMO = (1 − attainment) × 10⁶ · line = plan (${target}%)`}>
          {K.length ? (
            <>
              <EChart option={kpiOption} height={300} />
              <ChartNote
                what={<>Each bar is how much of its plan an activity achieved in the selected period. The dashed line is the
                  plan ({target}%): a bar that reaches it is on plan (green), a bar below it fell short (red). The shorter the
                  bar, the bigger the gap to close.</>}
                now={<>
                  <b>{onPlan} of {K.length}</b> activities met their plan.
                  {kBest && <> Closest to plan: <b>{kBest.label}</b> at {fmt(kBest.attainment)}%.</>}
                  {kWorst && kWorst !== kBest && <> Furthest behind: <b>{kWorst.label}</b> at {fmt(kWorst.attainment)}%.</>}
                </>}
              />
            </>
          ) : <NoData>No plan for this period.</NoData>}
        </Panel>

        <Panel title="Baseline sigma table" icon={Sigma} subtitle="Attainment treated as process yield.">
          <div className="overflow-x-auto -mx-5 -my-4">
            <table className="w-full">
              <thead><tr><Th>KPI</Th><Th className="text-right">Att. %</Th><Th className="text-right">DPMO</Th><Th className="text-right">σ</Th><Th>Status</Th></tr></thead>
              <tbody>
                {d.kpis.map((k) => (
                  <tr key={k.key}>
                    <Td className="font-medium text-navy">{k.label}</Td>
                    <Td className="text-right font-mono">{fmt(k.attainment)}</Td>
                    <Td className="text-right font-mono">{fmt(k.dpmo, 0)}</Td>
                    <Td className="text-right font-mono font-bold text-navy">{k.attainment == null ? "—" : k.capped ? capText(d.config) : fmt(k.sigma, 2)}</Td>
                    <Td><Chip tone={ragTone(k.attainment, target)}>{ragLabel(k.attainment, target)}</Chip></Td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <Panel title="Daily ore attainment" icon={CalendarRange} subtitle="Day-by-day actual ÷ plan. A gap that repeats every day is common-cause.">
          {D.length ? (
            <>
              <EChart option={dailyOption} height={240} />
              <ChartNote
                what={<>One bar per day: the ore actually produced as a % of that day&apos;s plan. Bars under the dashed line are
                  days the mine fell short of plan.</>}
                now={dBest && dWorst ? <>Best day <b>{dayLabel(dBest.date)}</b> at {fmt(dBest.attainment)}%; weakest day{" "}
                  <b>{dayLabel(dWorst.date)}</b> at {fmt(dWorst.attainment)}%.</> : undefined}
              />
              <Insight>
                Below plan on <b>{below} of {D.length}</b> days. A gap this repeatable is <b>common-cause</b> — built into
                how the system runs — so it needs a system fix (DMAIC), not firefighting.
              </Insight>
            </>
          ) : <NoData>No daily plan for this period.</NoData>}
        </Panel>
        {d.msa.map((m, i) => <BlandAltman key={m.name} m={m} dp={i === 0 ? 1 : 2} />)}
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <Completeness bd={d.breakdowns} />
        <Descriptive bd={d.breakdowns} />
        <Panel title="Data sources" icon={ClipboardCheck} subtitle="Where every figure on this page is read from in the portal.">
          <div className="overflow-y-auto max-h-[300px] -mx-5 -my-4">
            <table className="w-full">
              <thead className="sticky top-0"><tr><Th>Metric</Th><Th>Portal source</Th></tr></thead>
              <tbody>
                {sources.map((r) => (
                  <tr key={r.metric}><Td className="font-medium text-navy">{r.metric}</Td><Td className="text-[12px]">{r.source}</Td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      </div>
    </div>
  );
}

function BlandAltman({ m, dp }: { m: Msa; dp: number }) {
  const title = `MSA — Mines vs Plant (${m.name})`;
  if (m.n < 3 || m.bias == null || !m.loa) {
    return <Panel title={title} icon={FlaskConical}><NoData>Fewer than 3 paired lots in this period.</NoData></Panel>;
  }
  const xs = m.points.map((p) => p[0]);
  const lo = Math.min(...xs), hi = Math.max(...xs);
  const line = (name: string, y: number, color: string, type: "solid" | "dashed" | "dotted") => ({
    name, type: "line", data: [[lo, y], [hi, y]], symbol: "none", silent: true,
    lineStyle: { color, width: 1.5, type }, tooltip: { show: false },
  });
  const option = {
    grid: { top: 14, right: 16, bottom: 8, left: 8, containLabel: true },
    tooltip: { ...TOOLTIP, trigger: "item", formatter: (p: { value: [number, number] }) => `mean ${fmt(p.value[0], dp)} · diff ${fmt(p.value[1], dp + 1)}` },
    xAxis: { type: "value", scale: true, name: "Mean of mines & plant", nameLocation: "middle", nameGap: 26, nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    yAxis: { type: "value", name: "Mines − Plant", nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: [
      { type: "scatter", data: m.points, symbolSize: 8, itemStyle: { color: COL.accent, opacity: 0.85, borderColor: "#fff", borderWidth: 1 } },
      line("Bias", m.bias, COL.warning, "solid"),
      line("LoA low", m.loa[0], COL.light, "dashed"),
      line("LoA high", m.loa[1], COL.light, "dashed"),
      line("Zero", 0, COL.navy, "dotted"),
    ],
  };
  const higher = m.bias > 0;
  return (
    <Panel title={title} icon={FlaskConical} subtitle={`Bland–Altman: difference vs mean · n = ${m.n} paired despatch lots`}>
      <EChart option={option} height={220} />
      <ChartNote
        what={<>Each dot is one despatch lot tested by both the mines lab and the plant lab. Dots close to the dotted zero line
          mean the two labs agree; the orange line is the average difference between them, and the grey dashed lines are the
          range most lots fall in.</>}
        now={<>Over {m.n} lots the mines lab read on average <b>{fmt(Math.abs(m.bias), dp + 1)} {higher ? "higher" : "lower"}</b>{" "}
          than the plant; most lots differ by between {fmt(m.loa[0], dp + 1)} and {fmt(m.loa[1], dp + 1)}.
          {m.p != null && (m.p < 0.05 ? " That gap is consistent, not chance — the two labs should be reconciled."
            : " That gap is small enough to be chance.")}</>}
      />
      <StatLine>
        Bias (orange) = <b>{fmt(m.bias, dp + 1)}</b> · 95% LoA [{fmt(m.loa[0], dp + 1)}, {fmt(m.loa[1], dp + 1)}] (grey dashed)<br />
        Paired t = {fmt(m.t, 2)}, p = {fmtP(m.p)} · Wilcoxon p = {fmtP(m.wilcoxon_p)} · r = {fmt(m.r, 3)}{" "}
        <SigPill p={m.p} />
      </StatLine>
      {m.p != null && m.p < 0.05 && (
        <Insight tone="gold">
          Mines assays read systematically <b>{higher ? "higher" : "lower"}</b> than the plant.
          {m.r != null && m.r > 0.9 ? " Correlation is strong, so this is a fixed offset (sampling, moisture, preparation), not random error." : ""}
        </Insight>
      )}
    </Panel>
  );
}

function bdNote(bd: Breakdowns | null) {
  const w = bd?.window;
  if (w?.register_unreadable) return "The breakdown register could not be read, and SAP has no breakdowns in the selected period.";
  if (!w || !w.extent_from) return "The breakdown register is empty.";
  return `The breakdown register covers ${niceDate(w.extent_from)} – ${niceDate(w.extent_to!)}; there are no records in the selected period.`;
}

function Completeness({ bd }: { bd: Breakdowns | null }) {
  const rows = bd?.completeness ?? [];
  const option = {
    grid: { top: 6, right: 40, bottom: 8, left: 8, containLabel: true },
    tooltip: { ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: (v: number) => `${fmt(v)}%` },
    xAxis: { type: "value", max: 100, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    yAxis: { type: "category", data: rows.map((r) => r.field), inverse: true, axisLabel: AXIS_LABEL, axisTick: { show: false } },
    series: [{
      type: "bar", barMaxWidth: 14,
      data: rows.map((r) => ({ value: r.pct, itemStyle: { color: r.pct >= 95 ? COL.success : r.pct >= 60 ? COL.gold : COL.danger, borderRadius: [0, 3, 3, 0] } })),
      label: { show: true, position: "right", formatter: (p: { value: number }) => `${fmt(p.value)}%`, fontSize: 10.5, color: COL.muted },
    }],
  };
  return (
    <Panel title="Data-collection quality audit" icon={ListChecks} subtitle="% of breakdown records with each field filled in (higher is better).">
      {rows.length ? (
        <>
          <EChart option={option} height={260} />
          <ChartNote
            what={<>How often each detail is actually filled in when a breakdown is recorded. Green = almost always (95%+),
              amber = sometimes, red = mostly left blank. Every analysis on this page is only as good as these fields.</>}
            now={(() => {
              const full = rows.filter((r) => r.pct >= 95).length;
              const weak = [...rows].sort((a, b) => a.pct - b.pct).filter((r) => r.pct < 60).slice(0, 2);
              return <><b>{full} of {rows.length}</b> details are filled in on 95%+ of records.
                {weak.length > 0 && <> Most often missing: {weak.map((r, i) => <span key={r.field}>{i ? " and " : ""}<b>{r.field}</b> ({fmt(r.pct)}%)</span>)}.</>}</>;
            })()}
          />
        </>
      ) : <NoData>{bdNote(bd)}</NoData>}
    </Panel>
  );
}

function Descriptive({ bd }: { bd: Breakdowns | null }) {
  const D = bd?.desc;
  const rows: [string, string][] = D ? [
    ["n", fmt(D.n, 0)], ["Mean (MTTR)", fmt(D.mean, 2)], ["Median", fmt(D.median, 2)],
    ["Std deviation", fmt(D.sd, 2)], ["Min / Max", `${fmt(D.min, 2)} / ${fmt(D.max, 2)}`],
    ["Q1 / Q3", `${fmt(D.q1, 2)} / ${fmt(D.q3, 2)}`], ["Skewness", fmt(D.skew, 2)],
    ["Excess kurtosis", fmt(D.kurtosis, 2)], ["Geometric mean", fmt(D.geo_mean, 2)],
    ["Shapiro–Wilk p (raw)", fmtP(D.shapiro_p)], ["Shapiro–Wilk p (ln)", fmtP(D.shapiro_ln_p)],
    ["Anderson–Darling A² (raw / ln)", `${fmt(D.ad, 2)} / ${fmt(D.ad_ln, 2)}`],
  ] : [];
  return (
    <Panel title="Descriptive statistics — downtime per breakdown" icon={Table2}
           subtitle={bd?.n ? `${niceDate(bd.from!)} – ${niceDate(bd.to!)} · n = ${bd.n} events · hours`
             + (bd.window?.register_unreadable ? " · all from SAP (the Why-Why register could not be read)" : "") : "Breakdown register · hours"}>
      {D ? (
        <>
          <table className="w-full text-[12.5px]">
            <tbody className="divide-y divide-border-light">
              {rows.map(([k, v]) => (
                <tr key={k}><td className="py-1.5 text-txt-secondary">{k}</td><td className="py-1.5 text-right font-mono font-semibold text-navy">{v}</td></tr>
              ))}
            </tbody>
          </table>
          {D.mean > 2 * D.median && (
            <Insight>Mean ≫ median and skew ≈ {fmt(D.skew, 1)} → a few long repairs dominate MTTR. Use the median and non-parametric tests.</Insight>
          )}
        </>
      ) : <NoData>{bdNote(bd)}</NoData>}
    </Panel>
  );
}

export { bdNote };
