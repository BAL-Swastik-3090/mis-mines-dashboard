"use client";
/** D — Define: what the problem is, what it costs, who owns it, and what is critical to quality.
 *  Every line is read from the portal: the charter from production and LCM, the
 *  team from the LCM accountability tree, SIPOC from the vendor, fleet, operator,
 *  activity and plant registers, and the CTQs from the stored plans and SOP limits. */
import { AlertTriangle, ClipboardList, IndianRupee, Network, Target, Workflow } from "lucide-react";
import { Chip, StatBar, Td, Th, type Stat } from "@/components/minehub/ui";
import type { Goal, SixSigmaResponse } from "./types";
import {
  AXIS_LABEL, AXIS_NAME, COL, ChartNote, EChart, LEGEND, NOT_SET, NoData, Panel, SPLIT, TOOLTIP, capText, fmt, lcmGap, niceDate, ragTone, statusTone,
} from "./shared";

export default function DefinePanel({ d }: { d: SixSigmaResponse }) {
  const ore = d.kpis.find((k) => k.key === "ore");
  const c = d.copq;
  const g = d.goal;
  const bd = d.breakdowns;
  const fleet = d.oee?.fleet;
  const bdTarget = d.targets?.bd_time_target;
  const roles = d.context?.roles ?? [];
  const sipoc = d.context?.sipoc;
  const ctq = d.targets?.ctq ?? [];
  const ctrlHeads = d.loss_heads.filter((h) => h.controllable);
  const nonHeads = d.loss_heads.filter((h) => !h.controllable);
  const gap = lcmGap(d);

  const stats: Stat[] = [
    {
      label: "Ore plan attainment", tone: ragTone(ore?.attainment), icon: Target,
      value: ore?.attainment != null ? `${fmt(ore.attainment)}%` : "—",
      hint: ore ? `${fmt(ore.actual, 0)} / ${fmt(ore.plan, 0)} MT · ${ore.capped ? capText(d.config) : fmt(ore.sigma, 2)} σ` : undefined,
    },
    {
      label: "Cost of poor quality", tone: "navy", icon: IndianRupee,
      value: c ? `₹${fmt(c.total_lakh, 1)} L` : "—",
      hint: c ? (gap ? `COB ₹${fmt(c.cob_loss_lakh, 1)} L only — ore loss not split by the LCM` : `LCM ore ₹${fmt(c.ore_loss_lakh, 1)} L + COB ₹${fmt(c.cob_loss_lakh, 1)} L`) : undefined,
    },
    {
      label: "Controllable COPQ", tone: "rose", icon: AlertTriangle,
      value: c ? `₹${fmt(c.controllable_lakh, 1)} L` : "—",
      hint: c?.controllable_pct != null ? `${fmt(c.controllable_pct)}% of total — the project target` : undefined,
    },
    {
      label: "Ore lost to plan", tone: "navy",
      value: c ? `${fmt(c.ore_lost_mt, 0)} MT` : "—",
      hint: c ? (gap ? "Not split by loss head — see the note above" : `${fmt(c.ore_loss_hours, 1)} ore loss-hrs · ${c.loss_heads} loss heads` + (c.ore_estimated ? ` · LCM incl. ${fmt(c.ore_estimated, 0)} MT estimated` : "")) : undefined,
    },
    {
      label: "Excavator fleet OEE", tone: "indigo",
      value: fleet ? `${fmt(fleet.oee)}%` : "—",
      hint: fleet ? `Avail ${fmt(fleet.availability)}% · Perf ${fmt(fleet.performance)}%` : undefined,
    },
    {
      label: "Excavator breakdown time", icon: AlertTriangle,
      tone: fleet?.bd_time_pct == null || bdTarget == null ? "slate" : fleet.bd_time_pct <= bdTarget ? "emerald" : "rose",
      value: fleet?.bd_time_pct != null ? `${fmt(fleet.bd_time_pct, 1)}%` : "—",
      hint: bdTarget != null ? `TPM target < ${bdTarget}%` + (bd?.n ? ` · ${bd.n} register BDs` : "") : NOT_SET,
    },
  ];

  const kam = c?.kam ?? [];
  const kamOption = {
    grid: { top: 26, right: 16, bottom: 8, left: 8, containLabel: true },
    legend: { ...LEGEND, data: ["Controllable", "Non-controllable"] },
    tooltip: {
      ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" },
      formatter: (ps: { dataIndex: number; seriesName: string; value: number }[]) => {
        const k = kam[ps[0].dataIndex];
        return `<b>${k.name}</b>${k.owner ? ` · ${k.owner}` : ""}<br/>` + ps.map((p) => `${p.seriesName}: ₹${fmt(p.value, 2)} L`).join("<br/>");
      },
    },
    xAxis: { type: "value", name: "₹ Lakh", nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    yAxis: { type: "category", data: kam.map((k) => k.name), inverse: true, axisLabel: { ...AXIS_LABEL, fontSize: 11.5 }, axisTick: { show: false } },
    series: [
      { name: "Controllable", type: "bar", stack: "k", data: kam.map((k) => k.controllable), itemStyle: { color: COL.accent }, barMaxWidth: 22 },
      { name: "Non-controllable", type: "bar", stack: "k", data: kam.map((k) => k.non_controllable), itemStyle: { color: COL.goldL, borderRadius: [0, 3, 3, 0] }, barMaxWidth: 22 },
    ],
  };

  const chief = roles.find((r) => !r.parent);
  const heads = roles.filter((r) => r.parent === chief?.code && r.owner);

  return (
    <div className="space-y-4">
      <StatBar items={stats} />

      <div className="grid gap-4 xl:grid-cols-3">
        <Panel title="Project charter" icon={ClipboardList} className="xl:col-span-2"
               subtitle="Built from the selected period: production, the Lost Cost Matrix and the LCM accountability tree.">
          <table className="w-full text-[12.5px]">
            <tbody className="divide-y divide-border-light">
              <Row label="Problem statement">
                {ore && c ? (
                  <>From {niceDate(d.from_date)} to {niceDate(d.to_date)}, {d.mines_plant?.name ?? "the mine"} produced{" "}
                    <b className="text-navy">{fmt(ore.actual, 0)} MT</b> ore against a plan of{" "}
                    <b className="text-navy">{fmt(ore.plan, 0)} MT</b> ({fmt(ore.attainment)}% attainment;{" "}
                    {ore.capped ? capText(d.config) : fmt(ore.sigma, 2)} σ).{" "}
                    {gap ? (
                      <>The Lost Cost Matrix could not value the {fmt(c.ore_lost_mt, 0)} MT ore deviation for this period
                        (see the note above), so COPQ here is the COB concentrate loss alone —{" "}
                        <b className="text-navy">₹{fmt(c.cob_loss_lakh, 2)} L</b>.</>
                    ) : (
                      <>The Lost Cost Matrix values the{" "}
                        {fmt(c.ore_lost_mt, 0)} MT ore deviation at <b className="text-navy">₹{fmt(c.ore_loss_lakh, 2)} L</b>{" "}
                        plus ₹{fmt(c.cob_loss_lakh, 2)} L COB concentrate loss — <b className="text-navy">₹{fmt(c.total_lakh, 2)} L COPQ</b>,
                        of which <b className="text-danger">₹{fmt(c.controllable_lakh, 2)} L ({fmt(c.controllable_pct)}%) is controllable</b>.</>
                    )}
                    </>
                ) : "Not enough data for the selected period."}
              </Row>
              <Row label="Goal (SMART, proposed)">
                {g ? (
                  <span title={goalBasis(g)}>
                    Raise ore plan attainment from {fmt(g.baseline_pct)}% to <b className="text-navy">≥ {g.target_pct}%</b>{" "}
                    (≈ {g.target_capped ? capText(d.config) : fmt(g.target_sigma, 1)} σ)
                    {g.loss ? (
                      <> and cut controllable loss by <b className="text-navy">≥ {fmt(d.config.goal_loss_cut * 100, 0)}%</b>{" "}
                        (₹{fmt(g.loss.from_lakh, 0)} L → ≤ ₹{fmt(g.loss.to_lakh, 0)} L per {g.loss.days}-day window)</>
                    ) : null}{" "}
                    by <b className="text-navy">{niceDate(g.deadline)}</b>, sustained for {g.sustain_months} consecutive months.
                    <span className="block mt-1 text-[11.5px] text-txt-muted">{goalBasis(g)}</span>
                  </span>
                ) : NOT_SET}
              </Row>
              <Row label="Primary metric (Y)">Ore plan attainment % — SAP actual ÷ daily plan; the plan is the target (100%).</Row>
              <Row label="Guard-rails">
                {ctq.filter((x) => x.driver !== "Volume").map((x) => x.measure).join(" · ") || NOT_SET}
              </Row>
              <Row label="In scope (controllable)">
                {ctrlHeads.map((h) => h.label).join(" · ") || "—"}
              </Row>
              <Row label="Out of scope (non-controllable)">
                {nonHeads.map((h) => h.label).join(" · ") || "—"}
              </Row>
              <Row label="Team">
                {chief ? <>Champion: <b className="text-navy">{chief.owner ?? NOT_SET}</b> ({chief.title}) · </> : null}
                Process owners: {heads.map((r) => `${r.owner} (${r.title.replace("Head ", "")})`).join(" · ") || NOT_SET}
              </Row>
              <Row label="Y = f(x)">
                Ore attainment = f({d.loss_heads.slice(0, 6).map((h) => h.label.toLowerCase()).join(", ") || "loss heads"}
                {d.oee ? ", excavator performance" : ""}{d.context?.rain.total_mm ? ", rainfall" : ""}).
              </Row>
            </tbody>
          </table>
        </Panel>

        <Panel title="COPQ by KAM" icon={IndianRupee}
               subtitle="Controllable vs non-controllable loss, ₹ Lakh, from the Lost Cost Matrix KAM tree.">
          {kam.length && !gap ? (
            <>
              <EChart option={kamOption} height={250} />
              <ChartNote
                what={<>The money lost (₹ lakh) in each manager&apos;s area (KAM). Blue is loss the team can control, gold is loss
                  outside its control. The longest blue bars are where improvement effort pays back most.</>}
                now={(() => {
                  const top = kam.reduce((a, b) => (b.controllable > a.controllable ? b : a));
                  return top.controllable > 0
                    ? <>Most controllable loss: <b>{top.name}</b>{top.owner ? ` (${top.owner})` : ""} — ₹{fmt(top.controllable, 2)} L.</>
                    : <>No controllable loss recorded in this period.</>;
                })()}
              />
            </>
          ) : <NoData>{gap ?? "No LCM data for this period."}</NoData>}
        </Panel>
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel title="SIPOC — ore production value stream" icon={Workflow}
               subtitle="Vendors, fleet, operators, activities and customers as registered in the portal.">
          {sipoc ? (
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
              {([["Suppliers", sipoc.suppliers], ["Inputs", sipoc.inputs], ["Process", sipoc.process],
                 ["Outputs", sipoc.outputs], ["Customers", sipoc.customers]] as [string, string[]][]).map(([h, items]) => (
                <div key={h} className="bg-bg-light rounded-lg border border-border-light px-3 py-2.5">
                  <div className="font-condensed font-bold text-[11px] uppercase tracking-[.14em] text-steel mb-1.5">{h}</div>
                  <ul className="space-y-1 text-[11.5px] text-txt-secondary leading-snug">
                    {items.length ? items.map((i) => <li key={i}>{i}</li>) : <li className="text-txt-light">{NOT_SET}</li>}
                  </ul>
                </div>
              ))}
            </div>
          ) : <NoData>The portal registers could not be read.</NoData>}
          {sipoc && (
            <ChartNote
              what={<>The ore production process on one line, left to right: who supplies it, what goes in, the main steps, what
                comes out, and who receives it. It fixes the boundaries of the project — what is inside the problem and what is not.</>}
            />
          )}
        </Panel>

        <Panel title="VOC → CTQ — critical-to-quality characteristics" icon={Network}
               subtitle="Each target is the portal's own: the daily plan, the monthly grade plan, the COB plan or an SOP limit.">
          {ctq.length ? (
            <div className="overflow-x-auto -mx-5 -my-4">
              <table className="w-full">
                <thead><tr><Th>Driver</Th><Th>CTQ</Th><Th>Target</Th><Th className="text-right">Actual</Th><Th>Status</Th></tr></thead>
                <tbody>
                  {ctq.map((x) => (
                    <tr key={x.measure} title={`Source: ${x.source}`}>
                      <Td className="font-condensed font-bold uppercase tracking-[.1em] text-[10.5px] text-steel">{x.driver}</Td>
                      <Td className="font-medium text-navy">{x.measure}</Td>
                      <Td className={x.target ? "" : "text-txt-light italic"}>{x.target ?? NOT_SET}</Td>
                      <Td className="text-right font-mono">
                        {x.actual_text ?? (typeof x.actual === "number" ? `${fmt(x.actual, 2)}${x.unit === "%" ? "%" : ""}` : "—")}
                      </Td>
                      <Td><Chip tone={statusTone(x.status)}>{x.status}</Chip></Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <NoData>No targets found in the portal for this period.</NoData>}
        </Panel>
      </div>
    </div>
  );
}

/** Where the proposed target comes from, in one line. */
function goalBasis(g: Goal): string {
  const month = (m: string) => new Date(m + "-01T00:00:00").toLocaleDateString("en-IN", { month: "short", year: "numeric" });
  const best = g.best_month ? `best month in the last ${g.months_considered}: ${month(g.best_month.month)}, ${fmt(g.best_month.attainment)}%` : null;
  const lead = g.basis === "best_month" && best
    ? `Target = ${best} (already achieved once).`
    : `Target = baseline + half the gap to plan (${fmt(g.gap_close_pct)}%)${best ? `, above the ${best}` : ""}.`;
  const chronic = g.months_considered ? ` ${g.months_below_plan} of ${g.months_considered} complete months were below plan (median ${fmt(g.median_month_pct)}%).` : "";
  return lead + chronic;
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <tr>
      <td className="py-2 pr-4 align-top w-[190px] font-semibold text-navy">{label}</td>
      <td className="py-2 text-txt-secondary leading-relaxed">{children}</td>
    </tr>
  );
}
