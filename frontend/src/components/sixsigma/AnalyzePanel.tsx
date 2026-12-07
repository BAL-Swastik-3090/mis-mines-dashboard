"use client";
/** A — Analyze: which Xs drive Y, and whether the differences are statistically real. */
import { BarChart2, Boxes, Fish, Gauge, Grid3x3, LineChart, ShieldAlert, Sigma } from "lucide-react";
import { Chip, Td, Th } from "@/components/minehub/ui";
import type { Breakdowns, SixSigmaResponse } from "./types";
import { bdNote } from "./MeasurePanel";
import ProjectTrendPanel from "./ProjectTrendPanel";
import {
  AXIS_LABEL, AXIS_NAME, COL, ChartNote, EChart, Insight, LEGEND, Legend, NoData, Panel, SPLIT, SigPill, StatLine,
  TOOLTIP, fmt, fmtP, lcmGap, paretoOption, refLine,
} from "./shared";

/** Colours for however many root-cause groups the register yields. */
const CAUSE_COL = [COL.accent, COL.warning, COL.teal, COL.violet, COL.rose, COL.gold];

function ExcludedNote({ ex }: { ex?: { name: string; n: number }[] }) {
  if (!ex?.length) return null;
  return <><br />Excluded (too few events to test): {ex.map((e) => `${e.name} (${e.n})`).join(", ")}.</>;
}

export default function AnalyzePanel({ d }: { d: SixSigmaResponse }) {
  const bd = d.breakdowns;
  const has = !!bd && bd.n >= 3;
  return (
    <div className="space-y-4">
      <ProjectTrendPanel toDate={d.to_date} />
      <div className="grid gap-4 xl:grid-cols-2">
        <LcmPareto d={d} />
        <Panel title="Pareto — breakdown failure modes" icon={BarChart2}
               subtitle="% of events by failure family · line = cumulative %">
          {has && bd.families ? (
            <>
              <EChart height={300} option={paretoOption(
                bd.families.map((f) => f.name), bd.families.map((f) => f.n), bd.families.map(() => COL.accent),
                (i) => `${bd.families![i].n} events · ${fmt(bd.families![i].hours)} h downtime`)} />
              <ChartNote
                what={<>Each bar is a type of equipment failure, sized by how many breakdowns it caused, most frequent first. The
                  line adds them up: the few bars before it crosses 80% cause most of the breakdowns — fix those first.</>}
                now={<>Most frequent: <b>{bd.families[0].name}</b> — {bd.families[0].n} of {bd.n} breakdowns.</>}
              />
              <FamilyInsight bd={bd} />
            </>
          ) : <NoData>{bdNote(bd)}</NoData>}
        </Panel>
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <Panel title="Fishbone (Ishikawa) — why the ore plan is missed" icon={Fish} className="xl:col-span-2"
               subtitle="Each cause is filled from LCM, OEE, quality and breakdown data for the selected period.">
          <Fishbone d={d} />
          <ChartNote
            what={<>A cause-and-effect map. The box on the right is the result — how much of the ore plan was achieved. Each
              branch is one family of causes (people, machines, methods, material, measurement, environment) and lists what this
              period&apos;s data shows pulling that result down. A branch with nothing under it had nothing recorded in the portal.</>}
          />
        </Panel>
        <ShiftChi bd={bd} />
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Contingency bd={bd} />
        <Histogram bd={bd} longHrs={d.config.long_repair_hrs} />
        <Weibull bd={bd} />
        <KruskalBox bd={bd} />
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <ExcavatorOee d={d} />
        <Fmea bd={bd} />
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <TipperRegression d={d} />
        <TipperTests d={d} />
        <TipperCorrelation d={d} />
      </div>
    </div>
  );
}

/* ── Tipper fleet ───────────────────────────────────────────────────────── */
function TipperRegression({ d }: { d: SixSigmaResponse }) {
  const R = d.tippers?.regression;
  if (!R) return <Panel title="Regression — what drives tipper trips?" icon={LineChart}><NoData>Fewer than 3 tippers with telematics and trips in this period.</NoData></Panel>;
  const xs = R.points.map((p) => p[0]);
  const lo = Math.min(...xs), hi = Math.max(...xs);
  const option = {
    grid: { top: 14, right: 16, bottom: 20, left: 8, containLabel: true },
    tooltip: { ...TOOLTIP, trigger: "item",
      formatter: (p: { seriesIndex: number; data: [number, number, string] }) => p.seriesIndex ? "" :
        `${p.data[2]}: util ${fmt(p.data[0])}%, ${fmt(p.data[1], 0)} trips` },
    xAxis: { type: "value", scale: true, name: R.x, nameLocation: "middle", nameGap: 26, nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    yAxis: { type: "value", name: R.y, nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: [
      { type: "scatter", data: R.points, symbolSize: 9, itemStyle: { color: COL.accent, borderColor: "#fff", borderWidth: 1 } },
      { type: "line", data: [lo, hi].map((x) => [x, R.intercept + R.slope * x]), symbol: "none", lineStyle: { color: COL.navy, type: "dashed" }, tooltip: { show: false } },
    ],
  };
  return (
    <Panel title="Regression — what drives tipper trips?" icon={LineChart}
           subtitle={`Tippers with telematics (n = ${R.n}) · trips vs utilisation · fitted line`}>
      <EChart option={option} height={230} />
      <ChartNote
        what={<>Each dot is one tipper: how much it was used (across) against how many trips it made (up). The dashed line is
          the trend — the steeper it is, the more extra trips each extra bit of use brings.</>}
        now={<>Every 10 points more use gives about <b>{fmt(R.slope * 10, 0)} more trips</b> per tipper; use explains{" "}
          {fmt(R.r2 * 100, 0)}% of the difference in trips between tippers
          {R.p < 0.05 ? "." : " — but with this few tippers the link may be chance."}</>}
      />
      <StatLine>
        Trips = {fmt(R.intercept, 1)} + {fmt(R.slope, 2)} × Util% · R² = {fmt(R.r2 * 100, 1)}% · p = {fmtP(R.p)} <SigPill p={R.p} /><br />
        → +10 pts utilisation ≈ <b>+{fmt(R.slope * 10, 0)} trips</b> per tipper over the period.
      </StatLine>
    </Panel>
  );
}

function TipperTests({ d }: { d: SixSigmaResponse }) {
  const T = d.tippers;
  const tests = T?.tests ?? [];
  return (
    <Panel title={`Hypothesis tests — ${T?.makes.join(" vs ") || "tipper makes"}`} icon={Sigma}
           subtitle="Welch two-sample t · Mann–Whitney U · Levene (variance) · α = 0.05 · make from the equipment master">
      {tests.length ? (
        <div className="overflow-x-auto -mx-5 -my-4">
          <table className="w-full">
            <thead><tr><Th>Metric</Th><Th className="text-right">{tests[0].a} x̄ (s)</Th><Th className="text-right">{tests[0].b} x̄ (s)</Th>
              <Th className="text-right">Welch t</Th><Th className="text-right">p</Th><Th className="text-right">M-W p</Th><Th className="text-right">Levene p</Th></tr></thead>
            <tbody>
              {tests.map((t) => (
                <tr key={t.metric}>
                  <Td className="font-medium text-navy">{t.metric}</Td>
                  <Td className="text-right font-mono">{fmt(t.a_mean)} ({fmt(t.a_sd)})</Td>
                  <Td className="text-right font-mono">{fmt(t.b_mean)} ({fmt(t.b_sd)})</Td>
                  <Td className="text-right font-mono">{fmt(t.t, 2)}</Td>
                  <Td className={`text-right font-mono font-bold ${t.p < 0.05 ? "text-danger" : ""}`}>{fmtP(t.p)}</Td>
                  <Td className="text-right font-mono">{fmtP(t.mw_p)}</Td>
                  <Td className="text-right font-mono">{fmtP(t.levene_p)}</Td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <NoData>Fewer than 3 tippers of each make with trips in this period.</NoData>}
      {T && T.makes.length >= 2 && (
        <Insight>Telematics and SAP breakdowns are wired for <b>{T.machines.filter((m) => m.eng_hr != null).map((m) => m.make).filter((v, i, a) => a.indexOf(v) === i).join(", ") || "no make"}</b> only;
          makes without them are compared on trips, which every tipper has.</Insight>
      )}
    </Panel>
  );
}

function TipperCorrelation({ d }: { d: SixSigmaResponse }) {
  const C = d.tippers?.correlation;
  if (!C) return <Panel title="Correlation matrix — tipper metrics" icon={Grid3x3}><NoData>Fewer than 4 tippers with a full set of metrics.</NoData></Panel>;
  const neg = [198, 40, 40], pos = [21, 101, 192], mid = [245, 247, 251];
  // The strongest link between two different measures, for the note.
  const pairs = C.m.flatMap((row, i) => row.map((r, j) => ({ a: C.labels[i], b: C.labels[j], r, up: j > i }))).filter((x) => x.up);
  const strongest = pairs.length ? pairs.reduce((x, y) => (Math.abs(y.r) > Math.abs(x.r) ? y : x)) : null;
  const col = (v: number) => {
    const t = Math.min(Math.abs(v), 1), e = v < 0 ? neg : pos;
    return `rgb(${mid.map((m, i) => Math.round(m + (e[i] - m) * t)).join(",")})`;
  };
  return (
    <Panel title="Correlation matrix — tipper metrics" icon={Grid3x3} subtitle={`Pearson r, n = ${C.n} · blue = positive, red = negative`}>
      <div className="overflow-x-auto">
        <table className="text-[11px] mx-auto border-separate border-spacing-[2px]">
          <thead><tr><th />{C.labels.map((l) => <th key={l} className="px-1 font-condensed font-bold text-[10.5px] text-navy uppercase tracking-wide">{l}</th>)}</tr></thead>
          <tbody>
            {C.m.map((row, i) => (
              <tr key={C.labels[i]}>
                <th className="pr-2 text-right font-condensed font-bold text-[10.5px] text-navy uppercase tracking-wide whitespace-nowrap">{C.labels[i]}</th>
                {row.map((v, j) => (
                  <td key={j} title={`${C.labels[i]} × ${C.labels[j]}: r = ${v}`}
                      className="w-11 h-8 text-center font-mono font-semibold rounded"
                      style={{ background: col(v), color: Math.abs(v) > 0.6 ? "#fff" : COL.navy }}>{fmt(v, 2)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ChartNote
        what={<>How strongly each pair of tipper measures move together, from −1 to +1. Dark blue = they rise together, dark red =
          one rises as the other falls, pale = little or no link. The diagonal is always 1 (a measure against itself).</>}
        now={strongest ? <>Strongest link: <b>{strongest.a}</b> and <b>{strongest.b}</b> (r = {fmt(strongest.r, 2)},{" "}
          {strongest.r > 0 ? "they rise together" : "they move opposite ways"}).</> : undefined}
      />
    </Panel>
  );
}

/* ── Pareto: Lost Cost Matrix ───────────────────────────────────────────── */
function LcmPareto({ d }: { d: SixSigmaResponse }) {
  const H = d.loss_heads;
  if (!H.length) return <Panel title="Pareto — Lost Cost Matrix by loss head" icon={BarChart2}><NoData>{lcmGap(d) ?? "No LCM data for this period."}</NoData></Panel>;
  const tot = H.reduce((a, h) => a + h.lakh, 0);
  let cum = 0, vital = 0;
  for (const h of H) { if (cum >= 80) break; cum += (h.lakh / tot) * 100; vital++; }
  const ctrl = H.filter((h) => h.controllable);
  const ctrlTot = ctrl.reduce((a, h) => a + h.lakh, 0);
  const top3 = ctrl.slice(0, 3);
  const idle = ctrl.filter((h) => /idle/i.test(h.label)).reduce((a, h) => a + h.lakh, 0);
  return (
    <Panel title="Pareto — Lost Cost Matrix by loss head" icon={BarChart2}
           subtitle={`% of total loss value (₹${fmt(tot, 2)} L) · bars = share, line = cumulative %`}>
      <Legend items={[{ label: "Controllable", color: COL.accent }, { label: "Non-controllable", color: COL.goldL }, { label: "Cumulative %", color: COL.navy, line: true }]} />
      <EChart height={300} option={paretoOption(
        H.map((h) => h.label), H.map((h) => h.lakh), H.map((h) => (h.controllable ? COL.accent : COL.goldL)),
        (i) => `₹${fmt(H[i].lakh, 2)} L (${H[i].controllable ? "controllable" : "non-controllable"})`)} />
      <ChartNote
        what={<>Each bar is one reason ore production was lost (a loss head), sized by its rupee value, biggest first. Blue ones
          the team can control, gold ones it cannot. The line adds them up: the bars before it crosses 80% are where most of the
          money goes.</>}
        now={<>Biggest single loss: <b>{H[0].label}</b> — ₹{fmt(H[0].lakh, 2)} L, {fmt(H[0].lakh / (tot || 1) * 100, 0)}% of the total.</>}
      />
      <Insight>
        <b>Vital few:</b> {vital} heads ({H.slice(0, vital).map((h) => h.label).join(", ")}) carry <b>{fmt(cum)}%</b> of loss value.
        {ctrlTot > 0 && <> The top 3 controllable heads ({top3.map((h) => h.label).join(", ")}) are{" "}
          <b>{fmt(top3.reduce((a, h) => a + h.lakh, 0) / ctrlTot * 100)}%</b> of controllable loss
          {idle > 0 && <>, and <b>{fmt(idle / ctrlTot * 100, 0)}% of controllable loss is idle time</b> — a planning / readiness issue, not equipment</>}.</>}
      </Insight>
    </Panel>
  );
}

function FamilyInsight({ bd }: { bd: Breakdowns }) {
  const F = bd.families!, n = bd.n, h = bd.hours ?? 1;
  const byCount = F[0];
  const byHours = [...F].sort((a, b) => b.hours - a.hours)[0];
  if (byCount.name === byHours.name) {
    return <Insight><b>{byCount.name}</b> leads on both count ({fmt(byCount.n / n * 100)}% of events) and downtime ({fmt(byCount.hours / h * 100)}%).</Insight>;
  }
  return (
    <Insight>
      <b>Count vs. impact disagree:</b> {byCount.name.toLowerCase()} is {fmt(byCount.n / n * 100)}% of events but only{" "}
      {fmt(byCount.hours / h * 100)}% of downtime; {byHours.name.toLowerCase()} is {fmt(byHours.n / n * 100)}% of events but{" "}
      <b>{fmt(byHours.hours / h * 100)}% of downtime</b> ({fmt(byHours.hours, 0)} h). Prioritise by downtime for availability,
      by count for maintenance workload.
    </Insight>
  );
}

/* ── Fishbone ───────────────────────────────────────────────────────────── */
function Fishbone({ d }: { d: SixSigmaResponse }) {
  const H = d.loss_heads, bd = d.breakdowns;
  const head = (re: RegExp) => H.find((h) => re.test(h.label));
  const money = (re: RegExp, name: string) => { const h = head(re); return h ? `${name} ₹${fmt(h.lakh, 1)} L` : null; };
  const cause = (name: string) => bd?.causes?.find((c) => c.name === name);
  const kpi = (k: string) => d.kpis.find((x) => x.key === k);
  const comp = (f: string) => bd?.completeness?.find((c) => c.field === f);
  const fam = (f: string) => bd?.families?.find((x) => x.name === f);
  const topHrs = bd?.families ? [...bd.families].sort((a, b) => b.hours - a.hours)[0] : null;
  const ore = kpi("ore");
  const msa = d.msa[0];

  const bones: [string, boolean, (string | null)[]][] = [
    ["Man", true, [money(/operator/i, "Operator absence"),
      cause("Operator Error") ? `Operator error: ${cause("Operator Error")!.n} BDs` : null, money(/tiffin/i, "Tiffin")]],
    ["Machine", true, [money(/^breakdown/i, "Breakdown"),
      cause("Deterioration") && bd?.n ? `Deterioration: ${cause("Deterioration")!.n} of ${bd.n} BDs` : null,
      topHrs ? `${topHrs.name}: ${fmt(topHrs.hours, 0)} h` : null]],
    ["Method", true, [money(/basic/i, "Idle – basic reqmt"), money(/job alloc/i, "Job allocation"),
      comp("Why-Why raised") ? `Why-Why on only ${fmt(comp("Why-Why raised")!.pct, 0)}% BDs` : null]],
    ["Material", false, [kpi("lg")?.attainment != null ? `LG ore at ${fmt(kpi("lg")!.attainment, 0)}% of plan` : null,
      kpi("cob")?.attainment != null ? `COB at ${fmt(kpi("cob")!.attainment, 0)}% of plan` : null,
      kpi("despatch")?.attainment != null ? `Despatch at ${fmt(kpi("despatch")!.attainment, 0)}% of plan` : null]],
    ["Measurement", false, [d.copq?.days ? `Shift log: ${d.copq.shift_log_days} of ${d.copq.days} days` : null,
      msa?.bias != null ? `Mines–plant bias ${msa.bias > 0 ? "+" : ""}${fmt(msa.bias, 2)}%` : null,
      comp("Operator named") ? `Operator named on ${fmt(comp("Operator named")!.pct, 0)}% BDs` : null]],
    ["Environment", false, [money(/rain/i, "Rain / slippery"),
      d.context?.rain.total_mm ? `Rainfall ${fmt(d.context.rain.total_mm, 0)} mm on ${d.context.rain.days_with_rain} day(s)` : money(/safety concern/i, "Safety stoppages"),
      d.context?.safety?.n ? `${d.context.safety.n} safety observations` :
        fam("Tyre / wheel") ? `Haul road → ${fam("Tyre / wheel")!.n} tyre BDs` : null]],
  ];

  const spineY = 165;
  return (
    <svg viewBox="0 0 680 330" className="w-full h-auto" role="img" aria-label="Fishbone diagram of causes">
      <line x1="10" y1={spineY} x2="575" y2={spineY} stroke={COL.navy} strokeWidth="3" />
      <polygon points={`575,${spineY - 10} 592,${spineY} 575,${spineY + 10}`} fill={COL.navy} />
      <rect x="592" y={spineY - 30} width="82" height="60" rx="8" fill={COL.navy} />
      <text x="633" y={spineY - 5} fill="#fff" fontSize="11.5" fontWeight="700" textAnchor="middle" fontFamily="Barlow Condensed">ORE PLAN</text>
      <text x="633" y={spineY + 14} fill={COL.goldL} fontSize="15" fontWeight="800" textAnchor="middle" fontFamily="Barlow Condensed">
        {ore?.attainment != null ? `${fmt(ore.attainment)}%` : "—"}
      </text>
      {bones.map(([name, top, items], bi) => {
        const x = [100, 290, 480][bi % 3], y0 = top ? 28 : 302, xs = x - 55;
        return (
          <g key={name}>
            <line x1={xs} y1={y0} x2={x} y2={spineY} stroke={COL.light} strokeWidth="1.5" />
            <text x={xs} y={top ? y0 - 10 : y0 + 18} fontSize="12.5" fontWeight="800" fill={COL.steel} textAnchor="middle"
                  fontFamily="Barlow Condensed" letterSpacing="1.5">{name.toUpperCase()}</text>
            {items.filter(Boolean).map((t, i) => {
              const yy = top ? 54 + i * 32 : 276 - i * 32;
              const xx = xs + ((yy - y0) / (spineY - y0)) * 55;
              return (
                <g key={i}>
                  <line x1={xx} y1={yy} x2={xx + 8} y2={yy} stroke={COL.light} />
                  <text x={xx + 11} y={yy + 3.5} fontSize="10.5" fill={COL.navy} fontFamily="IBM Plex Sans">{t}</text>
                </g>
              );
            })}
          </g>
        );
      })}
    </svg>
  );
}

/* ── Chi-square: breakdowns by shift ────────────────────────────────────── */
function ShiftChi({ bd }: { bd: Breakdowns | null }) {
  const s = bd?.shift;
  if (!bd || bd.n < 3 || !s) return <Panel title="Chi-square — breakdowns by shift" icon={Sigma}><NoData>{bdNote(bd)}</NoData></Panel>;
  const tot = s.observed.reduce((a, b) => a + b, 0) || 1;
  const top = s.observed.indexOf(Math.max(...s.observed));
  const option = {
    grid: { top: 14, right: 16, bottom: 8, left: 8, containLabel: true },
    tooltip: { ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" },
      formatter: (ps: { dataIndex: number }[]) => { const i = ps[0].dataIndex; return `Shift ${s.labels[i]}: ${s.observed[i]} events (${fmt(s.observed[i] / tot * 100)}%) · expected ${fmt(s.expected)}`; } },
    xAxis: { type: "category", data: s.labels.map((l) => `Shift ${l}`), axisLabel: AXIS_LABEL, axisTick: { show: false } },
    yAxis: { type: "value", name: "Breakdowns", nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: [
      { type: "bar", data: s.observed, barMaxWidth: 48, itemStyle: { color: COL.accent, borderRadius: [3, 3, 0, 0] } },
      refLine("Expected", s.expected ?? 0, 3, COL.navy),
    ],
  };
  return (
    <Panel title="Chi-square — breakdowns by shift" icon={Sigma} subtitle="Goodness-of-fit against an equal split across shifts.">
      <EChart option={option} height={200} />
      <ChartNote
        what={<>How many breakdowns were recorded in each shift. If breakdowns happened at random, every shift would sit near the
          dashed line; a bar far above it points to something about that shift.</>}
        now={<>Shift <b>{s.labels[top]}</b> recorded the most — {s.observed[top]} of {tot} ({fmt(s.observed[top] / tot * 100, 0)}%).{" "}
          {s.p != null && (s.p < 0.05 ? "The difference between shifts is too large to be chance." : "The difference between shifts is small enough to be chance.")}</>}
      />
      <StatLine>χ² = {fmt(s.chi, 2)}, df = {s.df}, p = {fmtP(s.p)} <SigPill p={s.p} /> · dashed = expected</StatLine>
      {s.p != null && s.p < 0.05 && (
        <Insight>
          Shift {s.labels[top]} logs <b>{fmt(s.observed[top] / tot * 100, 0)}%</b> of breakdowns. Likely cause: faults found at
          start-of-shift inspection, or carried over from the previous shift unreported. <b>Action:</b> mandatory end-of-shift defect hand-over.
        </Insight>
      )}
    </Panel>
  );
}

function Contingency({ bd }: { bd: Breakdowns | null }) {
  const X = bd?.xtab;
  if (!bd || bd.n < 3 || !X) return <Panel title="Contingency — root cause × shift" icon={Grid3x3}><NoData>{bdNote(bd)}</NoData></Panel>;
  const rowTot = X.table.map((r) => r.reduce((a, b) => a + b, 0));
  const topCause = X.rows[rowTot.indexOf(Math.max(...rowTot))];
  const option = {
    grid: { top: 30, right: 16, bottom: 8, left: 8, containLabel: true },
    legend: { ...LEGEND },
    tooltip: { ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" } },
    xAxis: { type: "category", data: X.cols.map((c) => `Shift ${c}`), axisLabel: AXIS_LABEL, axisTick: { show: false } },
    yAxis: { type: "value", name: "Breakdowns", nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: X.rows.map((r, i) => ({ name: r, type: "bar", stack: "x", data: X.table[i], barMaxWidth: 48, itemStyle: { color: CAUSE_COL[i] } })),
  };
  return (
    <Panel title="Contingency — root cause × shift" icon={Grid3x3} subtitle="χ² test of independence across the register's recorded causes and shifts.">
      <EChart option={option} height={220} />
      <ChartNote
        what={<>Breakdowns in each shift, split by their recorded root cause (one colour per cause). It shows whether some causes
          turn up more in one shift than another.</>}
        now={<>Most common cause overall: <b>{topCause}</b>.{" "}
          {X.p != null && (X.p < 0.05 ? "The mix of causes differs between shifts — worth looking at how each shift works."
            : "The mix of causes is about the same in every shift.")}</>}
      />
      <StatLine>
        χ² = {fmt(X.chi, 2)}, df = {X.dof}, p = {fmtP(X.p)} <SigPill p={X.p} /> · min expected = {fmt(X.min_expected, 2)}
        {X.min_expected != null && X.min_expected < 5 && <><br />Some expected counts are below 5 — read the p-value as indicative.</>}
        <ExcludedNote ex={X.excluded} />
      </StatLine>
    </Panel>
  );
}

function Histogram({ bd, longHrs }: { bd: Breakdowns | null; longHrs: number }) {
  const H = bd?.hist, D = bd?.desc;
  if (!bd || bd.n < 3 || !H || !D) return <Panel title="Distribution — downtime per breakdown" icon={BarChart2}><NoData>{bdNote(bd)}</NoData></Panel>;
  const labels = H.bins.slice(0, -1).map((b, i) => `${b}–${H.bins[i + 1]}`);
  const option = {
    grid: { top: 14, right: 16, bottom: 20, left: 8, containLabel: true },
    tooltip: { ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: (v: number) => `${v} events` },
    xAxis: { type: "category", data: labels, name: "Downtime per event (h)", nameLocation: "middle", nameGap: 28, nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, axisTick: { show: false } },
    yAxis: { type: "value", name: "Events", nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: [{ type: "bar", data: H.counts, barCategoryGap: "4%", itemStyle: { color: COL.accent } }],
  };
  return (
    <Panel title="Distribution — downtime per breakdown" icon={BarChart2} subtitle="Histogram, unequal bins (hours).">
      <EChart option={option} height={230} />
      <ChartNote
        what={<>How long breakdowns lasted. Each bar counts the breakdowns that took that many hours to fix; tall bars on the left
          mean most repairs are quick, bars far to the right are the long ones.</>}
        now={<><b>{fmt(H.le5_pct, 0)}%</b> of breakdowns were fixed within 5 hours, but the {H.over50_n} that took over {longHrs} hours
          caused <b>{fmt(H.over50_share, 0)}% of all downtime</b>.</>}
      />
      <StatLine>
        Shapiro–Wilk p = {fmtP(D.shapiro_p)} → <b>{D.shapiro_p < 0.05 ? "not normal" : "normal"}</b>. Log-normal parameters:
        μ<sub>ln</sub> = {fmt(D.ln_mu, 2)}, σ<sub>ln</sub> = {fmt(D.ln_sd, 2)}. {fmt(H.le5_pct, 0)}% of events take ≤ 5 h;{" "}
        {H.over50_n} events &gt; {longHrs} h hold {fmt(H.over50_share, 0)}% of all downtime.
      </StatLine>
    </Panel>
  );
}

function Weibull({ bd }: { bd: Breakdowns | null }) {
  const W = bd?.weibull;
  if (!bd || bd.n < 3 || !W) return <Panel title="Weibull probability plot — repair time" icon={LineChart}><NoData>{bdNote(bd)}</NoData></Panel>;
  const xs = W.points.map((p) => p[0]);
  const lo = Math.min(...xs), hi = Math.max(...xs);
  const fit = [lo, hi].map((x) => [x, W.beta * (x - Math.log(W.eta))]);
  const option = {
    grid: { top: 14, right: 16, bottom: 20, left: 8, containLabel: true },
    tooltip: { ...TOOLTIP, trigger: "item",
      formatter: (p: { seriesIndex: number; value: [number, number] }) => p.seriesIndex ? "" :
        `${fmt(Math.exp(p.value[0]), 1)} h · F = ${fmt((1 - Math.exp(-Math.exp(p.value[1]))) * 100)}%` },
    xAxis: { type: "value", name: "ln(downtime h)", nameLocation: "middle", nameGap: 26, nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    yAxis: { type: "value", name: "ln(−ln(1−F))", nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: [
      { type: "scatter", data: W.points, symbolSize: 6, itemStyle: { color: COL.accent, opacity: 0.8 } },
      { type: "line", data: fit, symbol: "none", lineStyle: { color: COL.warning, width: 2 }, tooltip: { show: false } },
    ],
  };
  return (
    <Panel title="Weibull probability plot — repair time" icon={LineChart}
           subtitle="2-parameter MLE fit · x = ln(hours), y = ln(−ln(1−F)) (median ranks)">
      <EChart option={option} height={230} />
      <ChartNote
        what={<>A reliability chart of repair times. Dots close to the orange line mean repair times follow a predictable pattern.
          Its slope (β) says what kind: below 1, most repairs are short and a few drag on for a long time; above 1, repairs are
          more alike in length.</>}
        now={<>β = <b>{fmt(W.beta, 2)}</b> — {W.beta < 1 ? "most repairs are quick, but a few run very long (often waiting for spares)"
          : "repair times are fairly consistent"}; a typical repair takes about {fmt(W.mttr, 1)} hours.</>}
      />
      <StatLine>Shape β = <b>{fmt(W.beta, 2)}</b> · scale η = {fmt(W.eta, 1)} h · Weibull MTTR = {fmt(W.mttr, 1)} h</StatLine>
      {W.beta < 1 && (
        <Insight>β &lt; 1 → repair time is dominated by a long tail: most jobs are short, a few run for days (typically waiting
          for spares). <b>Critical-spares stocking</b> attacks the tail.</Insight>
      )}
    </Panel>
  );
}

function KruskalBox({ bd }: { bd: Breakdowns | null }) {
  const K = bd?.kw;
  if (!bd || bd.n < 3 || !K || !Object.keys(K.box).length) return <Panel title="Kruskal–Wallis — downtime by root cause" icon={Boxes}><NoData>{bdNote(bd)}</NoData></Panel>;
  const keys = Object.keys(K.box);
  const option = {
    grid: { top: 14, right: 24, bottom: 20, left: 8, containLabel: true },
    tooltip: { ...TOOLTIP, trigger: "item",
      formatter: (p: { name: string; dataIndex: number }) => {
        const q = K.box[keys[p.dataIndex]];
        return `<b>${keys[p.dataIndex]}</b> (n = ${K.n[keys[p.dataIndex]]})<br/>min ${fmt(q[0], 1)} · Q1 ${fmt(q[1], 1)} · median <b>${fmt(q[2], 1)}</b> · Q3 ${fmt(q[3], 1)} · max ${fmt(q[4], 1)} h`;
      } },
    xAxis: { type: "log", min: 0.1, name: "hours (log scale)", nameLocation: "middle", nameGap: 26, nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    yAxis: { type: "category", data: keys.map((k) => k.replace("Poor Operating Condition", "Poor op. cond.")), inverse: true, axisLabel: AXIS_LABEL, axisTick: { show: false } },
    series: [{
      type: "boxplot", boxWidth: [14, 30],
      data: keys.map((k, i) => ({ value: K.box[k].map((v) => Math.max(v, 0.1)), itemStyle: { color: CAUSE_COL[i] + "33", borderColor: CAUSE_COL[i], borderWidth: 1.5 } })),
    }],
  };
  const med = keys.map((k) => K.box[k][2]);
  const hiI = med.indexOf(Math.max(...med)), loI = med.indexOf(Math.min(...med));
  return (
    <Panel title="Kruskal–Wallis — downtime by root cause" icon={Boxes} subtitle="Box plot (min · Q1 · median · Q3 · max), log scale hours.">
      <EChart option={option} height={230} />
      <ChartNote
        what={<>For each root cause, the box shows the usual range of repair times and the line inside it the typical (middle)
          repair. Boxes further to the right take longer to fix; the hours scale grows ×10 at each step.</>}
        now={<>Slowest to fix: <b>{keys[hiI]}</b> (typically {fmt(med[hiI], 1)} h); quickest: <b>{keys[loI]}</b> ({fmt(med[loI], 1)} h).{" "}
          {K.p != null && (K.p < 0.05 ? "The difference is real, not chance." : "The difference may be chance.")}</>}
      />
      <StatLine>Kruskal–Wallis H = {fmt(K.H, 2)}, df = {keys.length - 1}, p = {fmtP(K.p)} <SigPill p={K.p} /><ExcludedNote ex={K.excluded} /></StatLine>
      {K.p != null && K.p < 0.05 && med[loI] > 0 && (
        <Insight>{keys[hiI]} failures last <b>{fmt(med[hiI] / med[loI], 0)}× longer</b> (median {fmt(med[hiI], 1)} h) than{" "}
          {keys[loI].toLowerCase()} failures ({fmt(med[loI], 1)} h).</Insight>
      )}
    </Panel>
  );
}

/* ── Excavator OEE decomposition ────────────────────────────────────────── */
function ExcavatorOee({ d }: { d: SixSigmaResponse }) {
  const O = d.oee;
  if (!O?.machines.length) return <Panel title="Excavator OEE decomposition" icon={Gauge}><NoData>No OEE data for this period.</NoData></Panel>;
  const M = O.machines;
  const option = {
    grid: { top: 30, right: 16, bottom: 8, left: 8, containLabel: true },
    legend: { ...LEGEND },
    tooltip: { ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: (v: number) => `${fmt(v, 2)}%` },
    xAxis: { type: "category", data: M.map((m) => m.machine + (m.hired ? " ·H" : "")), axisLabel: { ...AXIS_LABEL, rotate: 30, interval: 0, fontSize: 10.5 }, axisTick: { show: false } },
    yAxis: { type: "value", max: 100, name: "%", nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: ([["Availability %", "availability", COL.accent], ["Performance %", "performance", COL.teal], ["OEE %", "oee", COL.violet]] as const)
      .map(([n, k, c]) => ({ name: n, type: "bar", data: M.map((m) => m[k]), barMaxWidth: 12, itemStyle: { color: c, borderRadius: [2, 2, 0, 0] } })),
  };
  const idle = M.filter((m) => m.oee < 10);
  const best = M.reduce((a, b) => (b.oee > a.oee ? b : a));
  const worst = M.reduce((a, b) => (b.oee < a.oee ? b : a));
  return (
    <Panel title="Excavator OEE decomposition" icon={Gauge} subtitle="Availability × Performance × Quality (Quality = 100%) · ·H = hired">
      <EChart option={option} height={260} />
      <ChartNote
        what={<>Three bars per excavator: blue = share of time it was available (not broken down), teal = how well it used that
          time (performance), purple = overall effectiveness (OEE = availability × performance). A tall blue bar with a short
          purple one means the machine was ready but not digging.</>}
        now={<>Most effective: <b>{best.machine}</b> ({fmt(best.oee)}% OEE); least effective: <b>{worst.machine}</b> ({fmt(worst.oee)}%).</>}
      />
      <Insight>
        Fleet availability {fmt(O.fleet.availability)}% yet OEE is only <b>{fmt(O.fleet.oee)}%</b>. The loss is in{" "}
        <b>performance ({fmt(O.fleet.performance)}%)</b>: machines are available but not digging — deviation is{" "}
        {fmt(O.fleet.deviation_pct)}% of shift time.
        {idle.length > 0 && <> {idle.map((m) => `${m.machine} (${fmt(m.oee)}%)`).join(", ")} {idle.length > 1 ? "are" : "is"} effectively idle capacity.</>}
      </Insight>
    </Panel>
  );
}

/* ── FMEA ───────────────────────────────────────────────────────────────── */
function Fmea({ bd }: { bd: Breakdowns | null }) {
  const F = bd?.fmea ?? [];
  return (
    <Panel title="FMEA — top breakdown failure modes" icon={ShieldAlert}
           subtitle="S from avg downtime/event, O from events per month, D from the dominant recorded cause · RPN = S × O × D · sub-cause and action as recorded in the register">
      {F.length ? (
        <div className="overflow-x-auto -mx-5 -my-4 max-h-[380px]">
          <table className="w-full">
            <thead className="sticky top-0"><tr>
              <Th>Failure mode</Th><Th className="text-right">n</Th><Th className="text-right">Hrs</Th>
              <Th className="text-center">S</Th><Th className="text-center">O</Th><Th className="text-center">D</Th>
              <Th className="text-center">RPN</Th><Th>Recorded sub-cause / action</Th>
            </tr></thead>
            <tbody>
              {F.map((r) => (
                <tr key={r.mode}>
                  <Td><div className="font-medium text-navy">{r.mode}</div><div className="text-[11px] text-txt-light">{r.cause}</div></Td>
                  <Td className="text-right font-mono">{r.n}</Td>
                  <Td className="text-right font-mono">{fmt(r.hours, 0)}</Td>
                  <Td className="text-center font-mono">{r.S}</Td>
                  <Td className="text-center font-mono">{r.O}</Td>
                  <Td className="text-center font-mono">{r.D}</Td>
                  <Td className="text-center"><Chip tone={r.rpn >= 200 ? "rose" : r.rpn >= 100 ? "amber" : "emerald"} dot={false}>{r.rpn}</Chip></Td>
                  <Td className="text-[11.5px] min-w-[220px]">
                    {r.sub_cause ?? <span className="text-txt-light italic">No sub-cause recorded</span>}
                    {r.action && <div className="text-txt-muted">Action: {r.action}</div>}
                  </Td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <NoData>{bdNote(bd)}</NoData>}
    </Panel>
  );
}
