"use client";
/** C — Control: is the process stable and capable, and how are the gains kept. */
import { useMemo, useState } from "react";
import { Activity, BellRing, ClipboardList, Crosshair, LineChart, ShieldCheck, TrendingUp, Wrench } from "lucide-react";
import { Chip, Td, Th, inputClass } from "@/components/minehub/ui";
import type { Breakdowns, PlantCr, SixSigmaResponse } from "./types";
import { bdNote } from "./MeasurePanel";
import {
  AXIS_LABEL, AXIS_NAME, COL, ChartNote, EChart, Insight, NOT_SET, NoData, Panel, SPLIT, StatLine, TOOLTIP,
  controlOption, dayLabel, fmt, fmtP, invNorm, normCdf, refLine, statusTone,
} from "./shared";

/** The SPC method suited to each kind of characteristic — a statistics choice,
 *  not a business figure. */
const METHOD: Record<string, string> = {
  Volume: "p-chart of daily attainment; MTD trend",
  Chemistry: "I-MR on lot grade",
  Measurement: "Bland–Altman, paired t",
  Equipment: "u-chart by machine; trend",
  "COB feed": "I-MR on daily feed and grade",
};

export default function ControlPanel({ d, onPlant }: { d: SixSigmaResponse; onPlant?: (code: string) => void }) {
  const P = d.plant_cr, bd = d.breakdowns;
  const ctq = d.targets?.ctq ?? [];
  const sop = d.targets?.sop ?? [];
  const hasP = !!P && P.n >= 3 && P.xbar != null;
  const hasB = !!bd && bd.n >= 3;

  const summary: [string, number | null][] = [
    [`I-chart · plant Cr %`, hasP ? new Set(P!.signals_i!.map((s) => s.i)).size : null],
    [`MR-chart · plant Cr %`, hasP ? new Set(P!.signals_mr!.map((s) => s.i)).size : null],
    ["c-chart · breakdowns / day", hasB && bd!.cchart ? new Set(bd!.cchart.signals.map((s) => s.i)).size : null],
    ["u-chart · BD / 100 op-h", hasB && bd!.uchart ? bd!.uchart.signals.length : null],
  ];

  return (
    <div className="space-y-4">
      <div className="grid gap-4 xl:grid-cols-2">
        <Panel title={`I-chart — plant output Cr % (daily${P?.plant ? `, ${P.plant}` : ""})`} icon={LineChart}
               subtitle="Individuals chart, yield-weighted daily composite · limits = X̄ ± 2.66 × MR̄"
               actions={P?.plants && P.plants.length > 1 && onPlant ? (
                 <select value={P.plant_key ?? ""} onChange={(e) => onPlant(e.target.value)}
                         className="text-[12px] border border-border rounded-md px-2 py-1 bg-white text-navy" aria-label="Plant">
                   {P.plants.map((p) => <option key={p.key} value={p.key} disabled={p.days < d.config.min_plant_days}>{p.label} ({p.days} days)</option>)}
                 </select>
               ) : undefined}>
          {hasP ? (
            <>
              <EChart height={250} option={controlOption(P!.dates.map(dayLabel), P!.x, P!.xbar!, P!.ucl!, P!.lcl!,
                new Set(P!.signals_i!.map((s) => s.i)), "Cr %", 2)} />
              <ChartNote
                what={<>The plant&apos;s output Cr % day by day. The green line is the average; the red dashed lines are the normal
                  limits of day-to-day variation. A red dot is a day outside normal behaviour — something changed and is worth
                  investigating.</>}
                now={(() => {
                  const k = new Set(P!.signals_i!.map((s) => s.i)).size;
                  return <>Average <b>{fmt(P!.xbar, 2)}%</b> over {P!.n} days; {k ? <b className="text-danger">{k} day{k === 1 ? "" : "s"} flagged</b>
                    : "every day within the normal limits"}.</>;
                })()}
              />
            </>
          ) : <NoData>Fewer than 3 days of plant Cr % in this period.</NoData>}
        </Panel>
        <Panel title="MR-chart — plant output Cr %" icon={Activity} subtitle={`Moving range · UCL = ${d.config.d4} × MR̄`}>
          {hasP ? (
            <>
              <EChart height={250} option={controlOption(P!.dates.slice(1).map(dayLabel), P!.mr!, P!.mrbar!, P!.mrucl!, 0,
                new Set(P!.signals_mr!.map((s) => s.i)), "Moving range", 3)} />
              <ChartNote
                what={<>How much the plant Cr % changed from one day to the next. Points above the red line are unusually big jumps
                  between two days — a sign the process was disturbed.</>}
                now={(() => {
                  const k = new Set(P!.signals_mr!.map((s) => s.i)).size;
                  return <>A typical day-to-day change is <b>{fmt(P!.mrbar, 2)}</b> points of Cr %;{" "}
                    {k ? <b className="text-danger">{k} unusual jump{k === 1 ? "" : "s"}</b> : "no unusual jumps"}.</>;
                })()}
              />
              <StatLine>
                X̄ = {fmt(P!.xbar, 2)}% (yield-weighted {fmt(P!.weighted_avg, 2)}%) · MR̄ = {fmt(P!.mrbar, 3)} · σ<sub>within</sub> = {fmt(P!.sigma_within, 3)} ·
                σ<sub>overall</sub> = {fmt(P!.sigma_overall, 3)}<br />
                Shapiro–Wilk p = {fmtP(P!.shapiro_p)} {P!.shapiro_p! >= 0.05 ? "(normal ✓)" : "(not normal)"} ·{" "}
                {P!.signals_i!.length + P!.signals_mr!.length
                  ? <b className="text-danger">{new Set(P!.signals_i!.map((s) => s.i)).size} I / {new Set(P!.signals_mr!.map((s) => s.i)).size} MR points signal</b>
                  : <b className="text-success">No rule violations — process in statistical control</b>}
              </StatLine>
            </>
          ) : <NoData>Fewer than 3 days of plant Cr % in this period.</NoData>}
        </Panel>
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <CChart bd={bd} />
        <UChart bd={bd} />
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <Capability P={hasP ? P! : null} />
        <RunChart bd={bd} />
        <Panel title="Control-chart signal summary" icon={BellRing} subtitle="Rules: beyond 3σ · 8 in a row on one side · 6-point trend.">
          <table className="w-full">
            <thead><tr><Th>Chart</Th><Th className="text-right">Signals</Th><Th>Status</Th></tr></thead>
            <tbody>
              {summary.map(([name, n]) => (
                <tr key={name}>
                  <Td className="font-medium text-navy">{name}</Td>
                  <Td className="text-right font-mono">{n ?? "—"}</Td>
                  <Td>{n == null ? <Chip tone="slate">No data</Chip> : n ? <Chip tone="rose">Investigate</Chip> : <Chip tone="emerald">In control</Chip>}</Td>
                </tr>
              ))}
            </tbody>
          </table>
          <Insight>“In control” means stable, not good: a breakdown rate can be stable at a high level — only a system change (TPM) will move it.</Insight>
        </Panel>
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel title="Control plan" icon={ClipboardList}
               subtitle="One row per CTQ: the portal's target, this period's actual, where it is measured and the SPC method that watches it.">
          {ctq.length ? (
            <div className="overflow-x-auto -mx-5 -my-4">
              <table className="w-full">
                <thead><tr>{["Characteristic", "Target", "Actual", "Status", "Measurement & source", "Control method"].map((h) => <Th key={h}>{h}</Th>)}</tr></thead>
                <tbody>
                  {ctq.map((x) => (
                    <tr key={x.measure}>
                      <Td className="font-medium text-navy whitespace-nowrap">{x.measure}</Td>
                      <Td className={`text-[12px] ${x.target ? "" : "text-txt-light italic"}`}>{x.target ?? NOT_SET}</Td>
                      <Td className="text-[12px] font-mono">{x.actual_text ?? (typeof x.actual === "number" ? fmt(x.actual, 2) : "—")}</Td>
                      <Td><Chip tone={statusTone(x.status)}>{x.status}</Chip></Td>
                      <Td className="text-[12px] min-w-[200px]">{x.source}</Td>
                      <Td className="text-[12px] min-w-[180px]">{METHOD[x.driver] ?? "Trend"}</Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <NoData>No targets found in the portal for this period.</NoData>}
        </Panel>

        <Panel title={`Guard-rails — SOP KPIs${d.mines_plant ? ` (${d.mines_plant.name})` : ""}`} icon={ShieldCheck}
               subtitle="TPM, safety and people KPIs with the target, limits and KAM held in the SOP KPI master, and the latest recorded actual.">
          {sop.length ? (
            <div className="overflow-auto max-h-[420px] -mx-5 -my-4">
              <table className="w-full">
                <thead className="sticky top-0"><tr><Th>Pillar</Th><Th>KPI</Th><Th>Target</Th><Th>Latest actual</Th><Th>Status</Th><Th>KAM</Th></tr></thead>
                <tbody>
                  {sop.map((s, i) => (
                    <tr key={`${s.pillar}-${s.name}-${i}`} title={s.definition ?? undefined}>
                      <Td className="text-[11.5px] text-txt-muted whitespace-nowrap">{s.pillar}</Td>
                      <Td className="font-medium text-navy">{s.name ?? "—"}</Td>
                      <Td className="text-[12px] whitespace-nowrap">{s.target ?? NOT_SET}</Td>
                      <Td className="text-[12px] font-mono whitespace-nowrap">{s.actual ?? "—"}{s.as_of && <span className="text-txt-light"> · {dayLabel(s.as_of)}</span>}</Td>
                      <Td><Chip tone={statusTone(s.status)}>{s.status}</Chip></Td>
                      <Td className="text-[12px] whitespace-nowrap">{s.kam ?? "—"}</Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <NoData>No SOP KPIs registered for the mines plant.</NoData>}
        </Panel>
      </div>
    </div>
  );
}

function CChart({ bd }: { bd: Breakdowns | null }) {
  const C = bd?.cchart;
  if (!bd || bd.n < 3 || !C) return <Panel title="c-chart — breakdowns per day" icon={Wrench}><NoData>{bdNote(bd)}</NoData></Panel>;
  const sig = new Set(C.signals.map((s) => s.i));
  return (
    <Panel title="c-chart — breakdowns per day" icon={Wrench} subtitle="Poisson limits c̄ ± 3√c̄ · red points = out of control">
      <EChart height={250} option={controlOption(C.days.map(dayLabel), C.c, C.cbar, C.ucl, C.lcl, sig, "Breakdowns / day", 2)} />
      <ChartNote
        what={<>The number of breakdowns each day. The green line is the daily average; a red dot is a day with unusually many
          breakdowns compared with normal — check what happened that day.</>}
        now={<>On average <b>{fmt(C.cbar, 1)}</b> breakdowns a day;{" "}
          {sig.size ? <b className="text-danger">{sig.size} day{sig.size === 1 ? "" : "s"} out of the ordinary</b> : "no day out of the ordinary"}.</>}
      />
      <StatLine>
        c̄ = {fmt(C.cbar, 2)} / day · UCL = {fmt(C.ucl, 2)} · LCL = {fmt(C.lcl, 2)}<br />
        {C.signals.length
          ? C.signals.map((s) => `${dayLabel(C.days[s.i])}: ${s.rule} (${C.c[s.i]} events)`).join("; ") + " → investigate as special cause."
          : "No signals."}
      </StatLine>
    </Panel>
  );
}

function UChart({ bd }: { bd: Breakdowns | null }) {
  const U = bd?.uchart;
  if (!bd || bd.n < 3 || !U || !U.rows.length || U.ubar == null) {
    return <Panel title="u-chart — breakdowns per 100 operating hours" icon={Crosshair}><NoData>{bdNote(bd)}</NoData></Panel>;
  }
  const R = U.rows.filter((r) => r.n > 0).slice(0, 18);
  const option = {
    grid: { top: 14, right: 16, bottom: 8, left: 8, containLabel: true },
    tooltip: { ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" },
      formatter: (ps: { dataIndex: number }[]) => {
        const r = R[ps[0].dataIndex];
        return `<b>${r.machine}</b><br/>${fmt(r.u, 2)} per 100 h (${r.n} BD / ${fmt(r.hours, 1)} op-h)<br/>UCL ${fmt(r.ucl, 2)} · ū ${fmt(U.ubar, 2)} · MTBF ${fmt(r.mtbf, 1)} h`;
      } },
    xAxis: { type: "category", data: R.map((r) => r.machine), axisLabel: { ...AXIS_LABEL, rotate: 45, interval: 0, fontSize: 10.5 }, axisTick: { show: false } },
    yAxis: { type: "value", name: "BD per 100 op-hrs", nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: [
      { type: "bar", barMaxWidth: 24, data: R.map((r) => ({ value: r.u, itemStyle: { color: r.u > r.ucl ? COL.danger : COL.accent, borderRadius: [3, 3, 0, 0] } })) },
      { type: "line", step: "middle", data: R.map((r) => r.ucl), symbol: "none", lineStyle: { color: COL.danger, type: "dashed", width: 1.5 }, tooltip: { show: false } },
      refLine("ū", U.ubar, R.length, COL.success, false),
    ],
  };
  const out = U.signals;
  const worstU = R.reduce((a, b) => (b.u > a.u ? b : a), R[0]);
  return (
    <Panel title="u-chart — breakdowns per 100 operating hours" icon={Crosshair}
           subtitle="Variable limits per machine: ū ± 3√(ū / n), n = op-hrs / 100 · ū from the whole fleet">
      <EChart height={250} option={option} />
      <ChartNote
        what={<>Breakdowns per 100 hours of operation for each machine, so heavily and lightly used machines compare fairly. The
          green line is the fleet average; a red bar crosses that machine&apos;s limit — it breaks down more than the fleet norm.</>}
        now={<>Highest rate: <b>{worstU.machine}</b> with {fmt(worstU.u, 2)} breakdowns per 100 hours (fleet average {fmt(U.ubar, 2)}).</>}
      />
      <StatLine>
        ū = {fmt(U.ubar, 2)} BD / 100 op-h across the whole fleet (green) · UCL per machine (red dashed)<br />
        {out.length
          ? <><b className="text-danger">{out.join(", ")}</b> {out.length > 1 ? "are" : "is"} beyond the limit — a machine-specific (special) cause; investigate first.</>
          : <>No machine is beyond its UCL → the failure rate is a fleet-wide common cause.</>}
      </StatLine>
    </Panel>
  );
}

function Capability({ P }: { P: PlantCr | null }) {
  // No ferrochrome Cr % specification is held in the portal, so the limits
  // start empty and the reader enters the contract spec.
  const [lsl, setLsl] = useState("");
  const [usl, setUsl] = useState("");
  const res = useMemo(() => {
    if (!P || P.xbar == null || !P.sigma_within || !P.sigma_overall) return null;
    const L = parseFloat(lsl), U = parseFloat(usl), m = P.xbar, sw = P.sigma_within, so = P.sigma_overall;
    const hasL = !Number.isNaN(L), hasU = !Number.isNaN(U);
    const cpk = [hasL ? (m - L) / (3 * sw) : null, hasU ? (U - m) / (3 * sw) : null].filter((v): v is number => v != null);
    const ppk = [hasL ? (m - L) / (3 * so) : null, hasU ? (U - m) / (3 * so) : null].filter((v): v is number => v != null);
    let ppm = 0;
    if (hasL) ppm += normCdf((L - m) / so) * 1e6;
    if (hasU) ppm += (1 - normCdf((U - m) / so)) * 1e6;
    return {
      L: hasL ? L : null, U: hasU ? U : null,
      cp: hasL && hasU ? (U - L) / (6 * sw) : null, pp: hasL && hasU ? (U - L) / (6 * so) : null,
      cpk: cpk.length ? Math.min(...cpk) : null, ppk: ppk.length ? Math.min(...ppk) : null,
      ppm, z: -invNorm(Math.max(ppm / 1e6, 1e-9)),
    };
  }, [P, lsl, usl]);

  if (!P || !res) return <Panel title="Process capability — plant Cr %" icon={ShieldCheck}><NoData>Fewer than 3 days of plant Cr % in this period.</NoData></Panel>;

  const x = P.x, m = P.xbar!, so = P.sigma_overall!;
  const lo = Math.floor(Math.min(...x, res.L ?? Infinity) * 4) / 4 - 0.25;
  const hi = Math.ceil(Math.max(...x, res.U ?? -Infinity) * 4) / 4 + 0.25;
  const w = 0.25, edges: number[] = [];
  for (let e = lo; e <= hi + 1e-9; e += w) edges.push(+e.toFixed(2));
  const mids = edges.slice(0, -1).map((e) => e + w / 2);
  const cnt = edges.slice(0, -1).map((e, i) => x.filter((v) => v >= e && v < edges[i + 1]).length);
  const curve = mids.map((v) => (x.length * w * Math.exp(-((v - m) ** 2) / (2 * so * so))) / (so * Math.sqrt(2 * Math.PI)));
  const marks = [res.L != null && { xAxis: res.L, name: "LSL" }, res.U != null && { xAxis: res.U, name: "USL" }].filter(Boolean);
  const option = {
    grid: { top: 22, right: 16, bottom: 20, left: 8, containLabel: true },
    tooltip: { ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" } },
    xAxis: { type: "value", min: lo, max: hi, name: "Cr %", nameLocation: "middle", nameGap: 24, nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: { show: false } },
    yAxis: { type: "value", name: "Days", minInterval: 1, nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: [
      { type: "bar", data: mids.map((v, i) => [v, cnt[i]]), barWidth: "92%", itemStyle: { color: COL.accent },
        markLine: { symbol: "none", lineStyle: { color: COL.danger, type: "dashed", width: 1.5 },
          label: { formatter: (p: { name: string; value: number }) => `${p.name} ${p.value}`, color: COL.danger, fontSize: 10.5 }, data: marks } },
      { type: "line", data: mids.map((v, i) => [v, +curve[i].toFixed(3)]), smooth: true, symbol: "none", lineStyle: { color: COL.warning, width: 2 }, tooltip: { show: false } },
    ],
  };
  const v = res.cpk;
  return (
    <Panel title={`Process capability — plant Cr %${P.plant ? ` (${P.plant})` : ""}`} icon={ShieldCheck}
           subtitle="No Cr % specification is stored in the portal — enter the contract LSL / USL to compute Cp, Cpk and PPM.">
      <div className="flex items-center gap-3 mb-2 text-[12.5px] text-txt-secondary">
        <label className="flex items-center gap-1.5">LSL <input type="number" step="0.1" value={lsl} onChange={(e) => setLsl(e.target.value)} className={`${inputClass} !w-20 !py-1`} /></label>
        <label className="flex items-center gap-1.5">USL <input type="number" step="0.1" value={usl} placeholder="none" onChange={(e) => setUsl(e.target.value)} className={`${inputClass} !w-20 !py-1`} /></label>
      </div>
      <EChart height={200} option={option} />
      <ChartNote
        what={<>How the plant&apos;s daily Cr % is spread, against the contract limits you type in above (red lines). If nearly all
          bars and the orange curve sit well inside the limits, the plant can reliably meet the specification.</>}
        now={v != null ? <>Cpk = <b>{fmt(v, 2)}</b> — {v >= 1.33 ? "the plant comfortably meets the specification"
          : v >= 1 ? "it meets the specification, but with little margin" : "it will regularly fall outside the specification"}.</>
          : <>Type the contract limit(s) above to see whether the plant meets them.</>}
      />
      <StatLine>
        {res.cp != null && <>Cp = {fmt(res.cp, 2)} · Pp = {fmt(res.pp, 2)}<br /></>}
        {v != null ? <>
          <b>Cpk = {fmt(v, 2)}</b> · Ppk = {fmt(res.ppk, 2)}<br />
          Expected out-of-spec ≈ {fmt(res.ppm, 0)} PPM (overall) · Z<sub>bench</sub> = {fmt(res.z, 2)}<br />
          <Chip tone={v >= 1.33 ? "emerald" : v >= 1 ? "amber" : "rose"}>{v >= 1.33 ? "Capable (≥ 1.33)" : v >= 1 ? "Marginal (1.00–1.33)" : "Not capable (< 1.00)"}</Chip>
          {P.n < 25 && <span className="ml-2">n = {P.n} days, indicative — confirm with ≥ 25 points.</span>}
        </> : "Enter the contract spec limit (LSL and/or USL) above."}
      </StatLine>
    </Panel>
  );
}

function RunChart({ bd }: { bd: Breakdowns | null }) {
  const R = bd?.run, C = bd?.cchart;
  if (!bd || bd.n < 3 || !R || !C) return <Panel title="Daily downtime hours — run chart" icon={TrendingUp}><NoData>{bdNote(bd)}</NoData></Panel>;
  const labels = C.days.map(dayLabel);
  const option = {
    grid: { top: 14, right: 16, bottom: 8, left: 8, containLabel: true },
    tooltip: { ...TOOLTIP, trigger: "axis", formatter: (ps: { dataIndex: number }[]) => `<b>${labels[ps[0].dataIndex]}</b><br/>${fmt(R.hours[ps[0].dataIndex], 1)} h (median ${fmt(R.median, 1)} h)` },
    xAxis: { type: "category", data: labels, axisLabel: AXIS_LABEL, axisTick: { show: false } },
    yAxis: { type: "value", name: "Downtime h", nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: [
      { type: "line", data: R.hours, symbolSize: 5, lineStyle: { color: COL.accent, width: 2 }, itemStyle: { color: COL.accent } },
      refLine("Median", R.median, labels.length, COL.success, false),
    ],
  };
  const clustered = Math.abs(R.runs - R.expected) > Math.sqrt(R.expected) * 2;
  return (
    <Panel title="Daily downtime hours — run chart" icon={TrendingUp} subtitle="Sum of breakdown hours by day · median line">
      <EChart height={200} option={option} />
      <ChartNote
        what={<>Total breakdown hours lost each day, with the middle (median) day as the green line. Long stretches above or below
          the line would mean things are steadily getting worse or better; sharp single spikes are one-off long repairs.</>}
        now={(() => {
          const i = R.hours.indexOf(Math.max(...R.hours));
          return <>A typical day loses <b>{fmt(R.median, 1)} h</b>; the worst day was <b>{labels[i]}</b> with {fmt(R.hours[i], 1)} h.</>;
        })()}
      />
      <StatLine>
        Median ={fmt(R.median, 1)} h/day · {R.runs} runs about the median (expected ≈ {fmt(R.expected, 0)}) →{" "}
        {clustered ? <b>runs differ from expectation — check for clustering or a trend</b> : "no evidence of clustering or trend; downtime is driven by a few long single events."}
      </StatLine>
    </Panel>
  );
}
