"use client";
/** I — Improve: what will change, and what it is worth. */
import { useEffect, useMemo, useState } from "react";
import { FlaskRound, ListTodo, SlidersHorizontal, TrendingUp } from "lucide-react";
import { Chip, StatBar, Td, Th } from "@/components/minehub/ui";
import type { SixSigmaResponse } from "./types";
import { AXIS_LABEL, AXIS_NAME, COL, ChartNote, EChart, Insight, NOT_SET, NoData, Panel, SPLIT, TOOLTIP, fmt, lcmGap, processSigma } from "./shared";

/** Where each slider starts. A what-if control's starting position, not a
 *  business figure: the reader moves it. */
const DEFAULT_PCT = 50;

export default function ImprovePanel({ d }: { d: SixSigmaResponse }) {
  const S = d.simulator;
  const [pct, setPct] = useState<Record<string, number>>({});
  useEffect(() => {
    if (S) setPct(Object.fromEntries(S.heads.map((h) => [h.label, DEFAULT_PCT])));
  }, [S]);

  const r = useMemo(() => {
    if (!S || !S.plan) return null;
    const rec = S.heads.reduce((a, h) => a + h.mt * ((pct[h.label] ?? DEFAULT_PCT) / 100), 0);
    const base = (S.actual / S.plan) * 100;
    const att = ((S.actual + rec) / S.plan) * 100;
    return {
      rec, base, att, value: (rec * S.rate) / 1e5,
      sigmaBase: processSigma(Math.min(base, 100) / 100, d.config), sigma: processSigma(Math.min(att, 100) / 100, d.config),
      gap: S.plan * (S.target_pct / 100) - S.actual - rec,
    };
  }, [S, pct, d.config]);

  const days = d.copq?.days ?? 30;
  const simOption = r && S ? {
    grid: { top: 18, right: 16, bottom: 8, left: 8, containLabel: true },
    tooltip: { ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" },
      formatter: (ps: { name: string; value: number }[]) => `<b>${ps[0].name}</b><br/>${fmt(ps[0].value)}% · σ ${fmt(processSigma(Math.min(ps[0].value, 100) / 100, d.config), 2)}` },
    xAxis: { type: "category", data: ["Baseline", "Scenario", "Plan"], axisLabel: { ...AXIS_LABEL, fontSize: 12 }, axisTick: { show: false } },
    yAxis: { type: "value", min: 0, max: 110, name: "Ore attainment %", nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: [{
      type: "bar", barMaxWidth: 64,
      data: [{ value: +r.base.toFixed(1), itemStyle: { color: COL.danger } }, { value: +r.att.toFixed(1), itemStyle: { color: COL.accent } },
             { value: S.target_pct, itemStyle: { color: COL.success } }].map((x) => ({ ...x, itemStyle: { ...x.itemStyle, borderRadius: [4, 4, 0, 0] } })),
      label: { show: true, position: "top", formatter: (p: { value: number }) => `${fmt(p.value)}%`, fontFamily: "IBM Plex Mono", fontSize: 11, color: COL.navy },
    }],
  } : null;

  // Controllable heads by ₹ at stake, with the owner, function and standing
  // action the LCM settings hold for each.
  const actions = d.loss_heads.filter((h) => h.controllable);
  const factors = actions.slice(0, 3);

  return (
    <div className="space-y-4">
      <div className="grid gap-4 xl:grid-cols-2">
        <Panel title="What-if simulator — controllable ore-loss reduction" icon={SlidersHorizontal}
               subtitle={S ? `Move the sliders: % of each controllable head eliminated · ₹${fmt(S.rate, 0)} / MT (IBM weighted rate)` : undefined}>
          {S && r && S.heads.length ? (
            <>
              <div className="divide-y divide-dashed divide-border-light">
                {S.heads.map((h) => {
                  const v = pct[h.label] ?? DEFAULT_PCT;
                  return (
                    <div key={h.label} className="grid grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)_44px_80px] gap-3 items-center py-1.5 text-[12.5px]">
                      <span className="text-txt-secondary truncate" title={h.label}>
                        {h.label} <span className="text-txt-light">({fmt(h.mt, 0)} MT)</span>
                      </span>
                      <input type="range" min={0} max={100} step={5} value={v} aria-label={`${h.label} reduction`}
                             onChange={(e) => setPct((p) => ({ ...p, [h.label]: +e.target.value }))}
                             className="accent-[#c8960c] w-full" />
                      <b className="text-navy font-mono text-right">{v}%</b>
                      <span className="font-mono text-[11.5px] text-txt-muted text-right">+{fmt(h.mt * v / 100, 0)} MT</span>
                    </div>
                  );
                })}
              </div>
              <div className="mt-3">
                <StatBar items={[
                  { label: "Ore recovered", value: `${fmt(r.rec, 0)} MT`, tone: "navy" },
                  { label: "Value recovered", value: `₹${fmt(r.value, 1)} L`, tone: "gold" },
                  { label: "New attainment", value: `${fmt(r.att)}%`, tone: r.att >= S.target_pct ? "emerald" : "amber" },
                  { label: "New sigma", value: `${fmt(r.sigma, 2)} σ`, tone: "indigo", hint: `from ${fmt(r.sigmaBase, 2)} σ` },
                ]} />
              </div>
              <ChartNote
                what={<>A &quot;what if&quot; calculator. Each slider is one loss the team can control; move it to imagine cutting that
                  loss by a percentage. The boxes underneath show how much ore and money that would win back, and where ore
                  attainment and sigma would land.</>}
                now={<>With the sliders as set, the mine would win back <b>{fmt(r.rec, 0)} MT</b> (₹{fmt(r.value, 1)} L) and reach{" "}
                  <b>{fmt(r.att)}%</b> of plan, up from {fmt(r.base)}%.</>}
              />
            </>
          ) : <NoData>{lcmGap(d) ?? "No controllable ore loss recorded in this period."}</NoData>}
        </Panel>

        <Panel title="Projected ore attainment & sigma" icon={TrendingUp} subtitle={d.copq?.ore_estimated
                 ? `Baseline is the LCM's actual (${fmt(S?.actual, 0)} MT, incl. ${fmt(d.copq.ore_estimated, 0)} MT estimated for days SAP has not posted), so the loss heads add up to the gap.`
                 : "Baseline vs scenario for the selected period, on the LCM's plan and actual."}>
          {simOption && r && S ? (
            <>
              <EChart option={simOption} height={280} />
              <ChartNote
                what={<>Three bars side by side: red is ore attainment today, blue is where it would be with the slider settings
                  on the left, green is the plan. The closer blue gets to green, the more of the gap the improvement closes.</>}
              />
              <Insight tone={r.gap > 0 ? "gold" : "accent"}>
                {r.gap > 0
                  ? <>Scenario closes <b>{fmt(r.rec / Math.max(S.plan - S.actual, 1) * 100, 0)}%</b> of the ore gap
                      (≈ ₹{fmt(r.value * 30 / days, 0)} L per 30 days). A further <b>{fmt(r.gap, 0)} MT</b> is needed to reach{" "}
                      plan — from non-controllable heads ({d.loss_heads.filter((h) => !h.controllable).slice(0, 3).map((h) => h.label.toLowerCase()).join(", ") || "none recorded"})
                      and higher excavator performance.</>
                  : <>Scenario reaches the plan with {fmt(-r.gap, 0)} MT to spare — worth ≈ ₹{fmt(r.value * 30 / days, 0)} L
                      per 30 days if sustained.</>}
              </Insight>
            </>
          ) : <NoData>No plan for this period.</NoData>}
        </Panel>
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <Panel title="Solution selection & implementation plan" icon={ListTodo} className="xl:col-span-2"
               subtitle="Controllable heads by ₹ at stake this period · owner, function and standing action from the LCM loss-head settings.">
          {actions.length ? (
            <div className="overflow-x-auto -mx-5 -my-4">
              <table className="w-full">
                <thead><tr><Th>#</Th><Th>X addressed</Th><Th>Standing action</Th><Th className="text-right">₹ L at stake</Th><Th className="text-right">Share</Th><Th>Owner (KAM)</Th><Th>Function</Th></tr></thead>
                <tbody>
                  {actions.map((h, i) => {
                    const tot = actions.reduce((a, x) => a + x.lakh, 0) || 1;
                    return (
                      <tr key={h.label}>
                        <Td className="font-mono">{i + 1}</Td>
                        <Td className="font-medium text-navy whitespace-nowrap">{h.label}</Td>
                        <Td className={`min-w-[260px] text-[12px] ${h.action ? "" : "text-txt-light italic"}`}>{h.action ?? "No action recorded in the LCM settings"}</Td>
                        <Td className="text-right font-mono">{fmt(h.lakh, 2)}</Td>
                        <Td className="text-right font-mono">{fmt(h.lakh / tot * 100, 0)}%</Td>
                        <Td className="whitespace-nowrap">{h.owner ?? NOT_SET}</Td>
                        <Td className="whitespace-nowrap">{h.function ?? "—"}</Td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : <NoData>{lcmGap(d) ?? "No controllable loss heads in this period."}</NoData>}
        </Panel>

        <Panel title={`Pilot design — 2${factors.length === 3 ? "³" : factors.length === 2 ? "²" : ""} full factorial (proposed)`} icon={FlaskRound}
               subtitle="Factors = this period's largest controllable loss heads · response: ore MT per excavator-shift · 2 replicates · randomised">
          {factors.length >= 2 ? (
            <>
              <table className="w-full text-center">
                <thead><tr><Th className="text-center">Run</Th>
                  {factors.map((f, j) => <Th key={f.label} className="text-center whitespace-normal">{String.fromCharCode(65 + j)}: {f.label}</Th>)}</tr></thead>
                <tbody>
                  {Array.from({ length: 2 ** factors.length }, (_, i) => (
                    <tr key={i}>
                      <Td className="text-center font-mono">{i + 1}</Td>
                      {factors.map((_, j) => {
                        const on = (i >> j) & 1;
                        return <Td key={j} className={`text-center font-mono font-bold ${on ? "text-success" : "text-txt-light"}`}>{on ? "+" : "−"}</Td>;
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
              <Insight>“−” = current practice, “+” = the standing action for that head applied. Analyse main effects and
                interactions by ANOVA; block on excavator to remove the machine-size effect.</Insight>
            </>
          ) : <NoData>Fewer than two controllable loss heads in this period.</NoData>}
        </Panel>
      </div>
    </div>
  );
}
