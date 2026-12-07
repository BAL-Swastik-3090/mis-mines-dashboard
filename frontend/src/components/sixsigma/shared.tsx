"use client";
/**
 * Shared pieces for the Six Sigma page: the chart wrapper and its house theme,
 * the statistical helpers the browser needs (the what-if simulator and the
 * capability study recompute as the user types), and the small typographic
 * parts every panel repeats.
 */
import dynamic from "next/dynamic";
import { Info } from "lucide-react";
import { Card, CardHeader, Chip, type Tone } from "@/components/minehub/ui";
import type { SixSigmaResponse } from "./types";

const ReactECharts = dynamic(() => import("echarts-for-react"), { ssr: false });

/* ── House palette (tailwind.config.ts) ─────────────────────────────────── */
export const COL = {
  navy: "#1a2744", steel: "#2c4a7c", accent: "#1565c0", accentL: "#1e88e5",
  gold: "#c8960c", goldL: "#f5a623", success: "#2e7d32", danger: "#c62828",
  warning: "#e65100", teal: "#0f766e", violet: "#6d28d9", rose: "#be123c",
  muted: "#6b7ea8", light: "#8899bb", grid: "#e2e8f0", border: "#d0d9e8",
};

/** Status against the plan. The plan is the portal's target, so attainment is
 *  judged against 100% of it; no other band is invented. */
export function ragTone(att: number | null | undefined, plan = 100): Tone {
  if (att == null) return "slate";
  return att >= plan ? "emerald" : "rose";
}
export function ragColor(att: number | null | undefined, plan = 100): string {
  if (att == null) return COL.light;
  return att >= plan ? COL.success : COL.danger;
}
export function ragLabel(att: number | null | undefined, plan = 100): string {
  if (att == null) return "No plan";
  return att >= plan ? "On plan" : "Below plan";
}

/** Tone for a target status reported by the server. */
export function statusTone(s: string | null | undefined): Tone {
  return s === "on target" ? "emerald" : s === "off target" ? "rose" : "slate";
}

/** Shown wherever the portal holds no value for something. */
export const NOT_SET = "Not set in the portal";

const monthName = (iso: string | null | undefined) =>
  iso ? new Date(`${iso.slice(0, 7)}-01T00:00:00`).toLocaleDateString("en-IN", { month: "long", year: "numeric" }) : "this month";

/** Why the Lost Cost Matrix has no loss heads for this period, read from what
 *  the LCM itself reported — or null when it attributed the loss normally. */
export function lcmGap(d: SixSigmaResponse): string | null {
  const c = d.copq;
  if (!c || c.attributed) return null;
  const p = c.plan ?? {};
  if (p.status === "none")
    return `The Lost Cost Matrix cannot split the ore loss by loss head: no equipment excavation plan (which machines dig ore and which dig OB) is entered in the portal for ${monthName(p.month)}, the month this period starts in. Choose a period that starts in a month with a plan, or enter that month's plan.`;
  if (p.status === "unavailable")
    return "The Lost Cost Matrix cannot split the ore loss by loss head: the platform database holding the equipment excavation plan could not be read.";
  if (!c.shift_log_days)
    return "The Lost Cost Matrix has no shift-log hours for the planned ore machines in this period, so no loss head carries any loss.";
  return "Actual ore met the plan in this period, so the Lost Cost Matrix has no ore loss to split by loss head.";
}

/* ── Formatting ─────────────────────────────────────────────────────────── */
export const fmt = (v: number | null | undefined, dp = 1) =>
  v == null || Number.isNaN(v) ? "—"
    : Number(v).toLocaleString("en-IN", { minimumFractionDigits: dp, maximumFractionDigits: dp });

export const fmtP = (p: number | null | undefined) =>
  p == null ? "—" : p < 0.001 ? "< 0.001" : p.toFixed(3);

export const niceDate = (iso: string) =>
  new Date(iso + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });

export const dayLabel = (iso: string) =>
  new Date(iso + "T00:00:00").toLocaleDateString("en-IN", { day: "2-digit", month: "short" });

/* ── Statistics needed in the browser ───────────────────────────────────── */
/** Inverse standard normal (Acklam). */
export function invNorm(p: number): number {
  const a = [-39.6968302866538, 220.946098424521, -275.928510446969, 138.357751867269, -30.6647980661472, 2.50662827745924];
  const b = [-54.4760987982241, 161.585836858041, -155.698979859887, 66.8013118877197, -13.2806815528857];
  const c = [-0.00778489400243029, -0.322396458041136, -2.40076758290159, -2.54973253934373, 4.37466414146497, 2.93816398269878];
  const d = [0.00778469570904146, 0.32246712907004, 2.445134137143, 3.75440866190742];
  const pl = 0.02425;
  if (p < pl) {
    const q = Math.sqrt(-2 * Math.log(p));
    return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1);
  }
  if (p <= 1 - pl) {
    const q = p - 0.5, r = q * q;
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1);
  }
  const q = Math.sqrt(-2 * Math.log(1 - p));
  return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1);
}

/** Standard normal CDF (Abramowitz & Stegun 26.2.17). */
export function normCdf(z: number): number {
  const t = 1 / (1 + 0.2316419 * Math.abs(z));
  const d = 0.3989423 * Math.exp(-z * z / 2);
  const p = d * t * (0.3193815 + t * (-0.3565638 + t * (1.781478 + t * (-1.821256 + t * 1.330274))));
  return z > 0 ? 1 - p : p;
}

/** Plan-attainment sigma: Φ⁻¹(yield) + 1.5, shown as ≥ 6 at or above plan. */
/** Plan-attainment sigma with the server's shift and cap (see the reference). */
export function processSigma(yieldFrac: number, cfg: { sigma_shift: number; sigma_cap: number }): number {
  return yieldFrac >= 0.999997 ? cfg.sigma_cap : invNorm(Math.max(yieldFrac, 1e-6)) + cfg.sigma_shift;
}

/** "≥ 6.0" — the capped reading, from the server's cap. */
export const capText = (cfg: { sigma_cap: number }) => `≥ ${cfg.sigma_cap.toFixed(1)}`;

/* ── Chart wrapper with the house theme ─────────────────────────────────── */
export const AXIS_LABEL = { color: COL.muted, fontSize: 11, fontFamily: "IBM Plex Sans" };
export const AXIS_NAME = { color: COL.muted, fontSize: 11, fontFamily: "IBM Plex Sans" };
export const SPLIT = { lineStyle: { color: COL.grid } };
export const TOOLTIP = {
  backgroundColor: "#0f1c35", borderColor: "#2c4a7c", borderWidth: 1, padding: [8, 12],
  textStyle: { color: "#e8eef8", fontSize: 12, fontFamily: "IBM Plex Sans" },
  extraCssText: "border-radius:8px;",
};
export const LEGEND = {
  top: 0, itemWidth: 12, itemHeight: 8,
  textStyle: { fontSize: 11, color: COL.muted, fontFamily: "IBM Plex Sans" },
};

export function EChart({ option, height = 260 }: { option: object; height?: number }) {
  return (
    <ReactECharts
      option={{ backgroundColor: "transparent", animationDuration: 400, ...option }}
      style={{ height, width: "100%" }}
      notMerge
      opts={{ renderer: "canvas" }}
    />
  );
}

/** A horizontal reference line across a category axis, as a markLine-free series. */
export function refLine(name: string, value: number, n: number, color: string, dashed = true) {
  return {
    name, type: "line", data: Array(n).fill(value), symbol: "none", silent: true,
    lineStyle: { color, width: 1.5, type: dashed ? "dashed" : "solid" },
    tooltip: { show: false },
  };
}

/* ── Panel furniture ────────────────────────────────────────────────────── */
export function Panel({ title, subtitle, icon, tone = "indigo", actions, children, className = "" }: {
  title: string; subtitle?: string; icon?: React.ElementType; tone?: Tone;
  actions?: React.ReactNode; children: React.ReactNode; className?: string;
}) {
  return (
    <Card className={className}>
      <CardHeader title={title} subtitle={subtitle} icon={icon} tone={tone} actions={actions} />
      <div className="px-5 py-4">{children}</div>
    </Card>
  );
}

/** A statistics read-out under a chart, in the mono face the tables use for numbers. */
export function StatLine({ children }: { children: React.ReactNode }) {
  return <div className="mt-3 font-mono text-[11.5px] leading-relaxed text-txt-secondary">{children}</div>;
}

/** The interpretation of a result — what a reader should take from it. */
export function Insight({ children, tone = "accent" }: { children: React.ReactNode; tone?: "accent" | "gold" | "danger" }) {
  const bar = tone === "gold" ? "border-gold" : tone === "danger" ? "border-danger" : "border-accent";
  return (
    <div className={`mt-3 border-l-[3px] ${bar} bg-bg-light rounded-r-lg px-3 py-2 text-[12.5px] text-txt-secondary leading-relaxed`}>
      {children}
    </div>
  );
}

/**
 * The plain-language note under a chart, for a reader who is not a
 * statistician: WHAT the chart shows and how to read it, and — built from the
 * period's own figures — what it SAYS this period. Every graph on the page
 * carries one (the manager's request: anyone should understand what a chart
 * is for without asking).
 */
export function ChartNote({ what, now }: { what: React.ReactNode; now?: React.ReactNode }) {
  return (
    <div className="mt-3 flex gap-2 rounded-lg border border-border-light bg-bg-light px-3 py-2 text-[12px] leading-relaxed text-txt-secondary">
      <Info size={14} className="mt-[2px] shrink-0 text-accent" aria-hidden />
      <div>
        <p><span className="font-semibold text-navy">What this shows: </span>{what}</p>
        {now && <p className="mt-1"><span className="font-semibold text-navy">This period: </span>{now}</p>}
      </div>
    </div>
  );
}

export function SigPill({ p }: { p?: number | null }) {
  if (p == null) return null;
  return p < 0.05
    ? <Chip tone="rose">Significant</Chip>
    : <Chip tone="slate">Not significant</Chip>;
}

/** Shown in place of a chart when its source has nothing for the period. */
export function NoData({ children }: { children: React.ReactNode }) {
  return (
    <div className="py-10 text-center text-[12.5px] text-txt-light leading-relaxed max-w-[52ch] mx-auto">
      {children}
    </div>
  );
}

export function Legend({ items }: { items: { label: string; color: string; line?: boolean }[] }) {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 mb-2 text-[11.5px] text-txt-muted">
      {items.map((i) => (
        <span key={i.label} className="inline-flex items-center gap-1.5">
          <i className={i.line ? "w-3 h-[2px]" : "w-2.5 h-2.5 rounded-sm"} style={{ background: i.color }} />
          {i.label}
        </span>
      ))}
    </div>
  );
}

/** Pareto: bars as % of total, cumulative % line on the same axis, 80% guide. */
export function paretoOption(labels: string[], values: number[], colors: string[],
                             tip: (i: number) => string) {
  const tot = values.reduce((a, b) => a + b, 0) || 1;
  let cum = 0;
  const pct = values.map((v) => (v / tot) * 100);
  const cu = pct.map((v) => (cum += v));
  return {
    grid: { top: 14, right: 14, bottom: 8, left: 8, containLabel: true },
    tooltip: {
      ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" },
      formatter: (ps: { dataIndex: number }[]) => {
        const i = ps[0].dataIndex;
        return `<b>${labels[i]}</b><br/>${fmt(pct[i])}% · ${tip(i)}<br/>Cumulative ${fmt(cu[i])}%`;
      },
    },
    xAxis: {
      type: "category", data: labels,
      axisLabel: { ...AXIS_LABEL, rotate: 40, interval: 0, fontSize: 10.5 },
      axisTick: { show: false }, axisLine: { lineStyle: { color: COL.border } },
    },
    yAxis: { type: "value", max: 100, name: "% of total", nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: [
      { type: "bar", data: pct.map((v, i) => ({ value: +v.toFixed(2), itemStyle: { color: colors[i], borderRadius: [3, 3, 0, 0] } })), barMaxWidth: 34 },
      { type: "line", data: cu.map((v) => +v.toFixed(2)), symbolSize: 5, lineStyle: { color: COL.navy, width: 2 }, itemStyle: { color: COL.navy } },
      refLine("80%", 80, labels.length, COL.light),
    ],
  };
}

/** Individuals-style control chart: points (red when a rule fires) + CL, UCL, LCL. */
export function controlOption(labels: string[], x: number[], cl: number, ucl: number, lcl: number,
                              signals: Set<number>, yName: string, dp: number) {
  return {
    grid: { top: 14, right: 70, bottom: 8, left: 8, containLabel: true },
    tooltip: {
      ...TOOLTIP, trigger: "axis",
      formatter: (ps: { dataIndex: number }[]) => {
        const i = ps[0].dataIndex;
        return `<b>${labels[i]}</b><br/>${fmt(x[i], dp)}${signals.has(i) ? " · <span style='color:#ff8a80'>signal</span>" : ""}`
          + `<br/>CL ${fmt(cl, dp)} · UCL ${fmt(ucl, dp)} · LCL ${fmt(lcl, dp)}`;
      },
    },
    xAxis: { type: "category", data: labels, axisLabel: AXIS_LABEL, axisTick: { show: false }, axisLine: { lineStyle: { color: COL.border } } },
    yAxis: { type: "value", scale: true, name: yName, nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: [
      {
        type: "line", data: x.map((v, i) => ({ value: v, itemStyle: { color: signals.has(i) ? COL.danger : COL.accent }, symbolSize: signals.has(i) ? 9 : 6 })),
        lineStyle: { color: COL.accent, width: 2 }, symbol: "circle",
      },
      { ...refLine("CL", cl, labels.length, COL.success, false), endLabel: { show: true, formatter: `CL ${fmt(cl, dp)}`, color: COL.success, fontSize: 10.5 } },
      { ...refLine("UCL", ucl, labels.length, COL.danger), endLabel: { show: true, formatter: `UCL ${fmt(ucl, dp)}`, color: COL.danger, fontSize: 10.5 } },
      { ...refLine("LCL", lcl, labels.length, COL.danger), endLabel: { show: true, formatter: `LCL ${fmt(lcl, dp)}`, color: COL.danger, fontSize: 10.5 } },
    ],
  };
}
