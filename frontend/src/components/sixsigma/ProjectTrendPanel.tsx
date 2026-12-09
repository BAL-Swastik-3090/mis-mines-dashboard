"use client";
/**
 * Six Sigma project portfolio — the mines' version of the plant's project
 * trend table. BAL-AI picks which measured gaps deserve a project, the belt
 * and the leading KAM; every figure on a row (baseline, targets, trend, gain,
 * status) is computed on the server from portal data. See
 * backend/app/services/six_sigma_projects.py.
 *
 * The server builds twelve months of the Lost Cost Matrix in the background,
 * so the first request answers "building" and this panel polls until ready.
 */
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Coins, FolderKanban, Loader2, RefreshCw, Sparkles } from "lucide-react";
import api from "@/lib/api";
import { useAppPage } from "@/contexts/useAppPage";
import { Chip, StatBar, Td, Th } from "@/components/minehub/ui";
import type { Tone } from "@/components/minehub/ui";
import ProfitPyramid, { firstKey, secondKey } from "./ProfitPyramid";
import type { PyramidFocus } from "./ProfitPyramid";
import { AXIS_LABEL, COL, ChartNote, EChart, LEGEND, NoData, Panel, SPLIT, TOOLTIP, fmt } from "./shared";

export interface PortfolioProject {
  sn: string; title: string; belt: string; phase: string;
  leader: string | null; leader_role: string | null; vacant: boolean;
  champion: string | null; champion_role: string | null; leader_source: string | null;
  constraint: string | null; why: string | null;
  key: string; family: string; label: string; uom: string; dir: "Higher" | "Lower";
  values: (number | null)[]; baseline: number; bob: number;
  target_st: number; target_lt: number; target_basis: string;
  last: number | null; current: number | null; latest: number | null;
  status: "On target" | "Off target" | "No data";
  gain_lakh_month: number | null; gap_pct: number | null; worsening: boolean | null;
  owner: string | null; function: string | null; action: string | null; controllable: boolean | null;
  /** Savings step by step, ₹ L / month (null where the Y has no rupee value). */
  savings: { identified: number; committed: number; realised: number | null; sustained: number; held_months: number } | null;
  value_source: string | null; overlaps: boolean; chain?: string;
  /** One of the controllable LCM loss heads always kept in the portfolio. */
  lcm_vital_few?: boolean;
  kam_first: { name: string | null; title: string; vacant: boolean } | null;
  kam_second: { name: string | null; title: string | null; vacant: boolean; source: string } | null;
  champion_root: string | null; champion_root_role: string | null;
}

type Step = "identified" | "committed" | "realised" | "sustained";
interface Savings {
  steps: Step[]; sustain_months: number;
  by_source: ({ source: string } & Record<Step, number>)[];
  total: Record<Step, number>;
  /** Every Lost Cost Matrix loss head, project or not (₹ L / month). */
  lcm?: {
    heads: number; months: string[]; baseline: number; controllable_baseline: number;
    identified: number; committed: number; controllable_committed: number;
    in_portfolio: number; in_portfolio_committed: number; pareto: number;
  };
}

interface PortfolioReady {
  status: "ready"; to_date: string; months: string[]; projects: PortfolioProject[];
  /** A newer list is being built; this one is shown meanwhile. */
  refreshing?: boolean;
  candidates: { key: string; label: string; family: string; status: string; score: number }[];
  ai: { used: boolean; model?: string; tokens?: number | null; error?: string; pending?: boolean };
  unattributed_months: string[]; errors: string[]; generated_at: string; status_month: string;
  config: { trend_months: number; gap_close: number; loss_cut: number; min_months: number; max_projects: number; min_status_days: number };
  savings: Savings;
  amira: { month: string | null; rate_source: string | null; contribution_per_mt_fecr: number | null;
           chains: { label: string; lakh: number }[] };
}
type Portfolio = PortfolioReady
  | { status: "building"; stage: "data" | "ai"; done: number; total: number; elapsed: number }
  | { status: "error"; error: string };

const BELT_TONE: Record<string, Tone> = { "Black Belt": "violet", "Green Belt": "emerald", Kaizen: "amber" };
const DOT = "#b5651d";   // the running month's dot, as on the plant's table

const STEP_LABEL: Record<Step, string> = {
  identified: "Identified", committed: "Committed", realised: "Realised", sustained: "Sustained",
};
const STEP_HINT: Record<Step, string> = {
  identified: "Define — baseline to the long-term target",
  committed: "Charter — baseline to the short-term target",
  realised: "Improve — baseline to the latest month's actual",
  sustained: "Control — realised, once the target has held",
};
const SOURCE_COL = [COL.gold, COL.accent, COL.teal, COL.violet];
/** ₹ lakh a month -> ₹ crore a year. */
const crYear = (lakhMonth: number | null | undefined) => (lakhMonth == null ? null : (lakhMonth * 12) / 100);

function isVacant(p: PortfolioProject) {
  return !p.kam_first || p.kam_first.vacant || !p.kam_first.name || !!p.kam_second?.vacant;
}

/** The plant's number style: whole numbers from 100 up, two decimals below. */
const f2 = (v: number | null | undefined) => (v == null ? "—" : Math.abs(v) >= 100 ? fmt(v, 0) : fmt(v, 2));

function targetText(p: PortfolioProject) {
  return p.target_st === p.target_lt ? f2(p.target_lt) : `${f2(p.target_st)} [ST] , ${f2(p.target_lt)} [LT]`;
}

function Spark({ p, months }: { p: PortfolioProject; months: string[] }) {
  const ok = p.values.filter((v): v is number => v != null);
  if (ok.length < 2) return <span className="text-txt-light">—</span>;
  const W = 124, H = 30, n = p.values.length;
  let lo = Math.min(...ok, p.target_st), hi = Math.max(...ok, p.target_st);
  if (hi === lo) { hi += 1; lo -= 1; }
  const xs = (k: number) => 2 + (k * (W - 4)) / Math.max(n - 1, 1);
  const ys = (v: number) => H - 3 - ((v - lo) / (hi - lo)) * (H - 6);
  let d = "";
  p.values.forEach((v, k) => { if (v != null) d += `${d ? "L" : "M"}${xs(k).toFixed(1)},${ys(v).toFixed(1)}`; });
  const lastV = p.values[n - 1];
  return (
    <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img"
         aria-label={`${p.label}: trend ${months[0]} to ${months[n - 1]}`}>
      <title>{months.map((m, k) => `${m}: ${f2(p.values[k])}`).join("\n")}{`\nTarget [ST]: ${f2(p.target_st)}`}</title>
      <line x1={2} x2={W - 2} y1={ys(p.target_st)} y2={ys(p.target_st)} stroke={COL.muted} strokeWidth={1} strokeDasharray="3 3" />
      <path d={d} fill="none" stroke={COL.steel} strokeWidth={1.4} />
      {lastV != null && <circle cx={xs(n - 1)} cy={ys(lastV)} r={2.6} fill={DOT} />}
    </svg>
  );
}

export default function ProjectTrendPanel({ toDate }: { toDate: string }) {
  const [asking, setAsking] = useState(false);
  const q = useQuery<Portfolio>({
    queryKey: ["six-sigma-projects", toDate],
    queryFn: async () => (await api.get("/six-sigma/projects", { params: { to_date: toDate } })).data,
    // Poll while it builds, and while a ready list is being replaced (an expired
    // portfolio served during its rebuild, or the figures before BAL-AI answers).
    refetchInterval: (query) => {
      const s = query.state.data;
      return s?.status === "building" ? 4000 : s?.status === "ready" && s.refreshing ? 6000 : false;
    },
    staleTime: 10 * 60 * 1000,
  });

  const askAgain = async () => {
    setAsking(true);
    try {
      await api.get("/six-sigma/projects", { params: { to_date: toDate, refresh: true } });
      await q.refetch();
    } finally {
      setAsking(false);
    }
  };

  const d = q.data;
  const title = "Six Sigma project portfolio — suggested from mines losses & gaps";
  const actions = d?.status === "ready" ? (
    <button type="button" onClick={askAgain} disabled={asking}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1 text-[12px] font-medium text-navy hover:bg-bg-light disabled:opacity-60">
      {asking ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />} Ask AI again
    </button>
  ) : undefined;

  if (q.isLoading || !d) {
    return <Panel title={title} icon={FolderKanban}><NoData><Loader2 className="inline animate-spin mr-2" size={14} />Loading…</NoData></Panel>;
  }
  if (q.isError) {
    return <Panel title={title} icon={FolderKanban}><NoData>Could not load the project portfolio. {String((q.error as Error)?.message ?? "")}</NoData></Panel>;
  }
  if (d.status === "error") {
    return <Panel title={title} icon={FolderKanban}><NoData>Building the portfolio failed: {d.error}</NoData></Panel>;
  }
  if (d.status === "building") {
    const pct = d.total ? Math.round((d.done / d.total) * 100) : 0;
    return (
      <Panel title={title} icon={FolderKanban}>
        <div className="py-8 max-w-[520px] mx-auto text-center text-[12.5px] text-txt-secondary">
          <Loader2 className="inline animate-spin mr-2 text-accent" size={15} />
          {d.stage === "ai"
            ? "BAL-AI is choosing the projects from the measured gaps…"
            : `Working out 12 months of losses, attainment, equipment and grade… (${d.done} of ${d.total || "…"})`}
          <div className="mt-3 h-1.5 rounded-full bg-bg-light overflow-hidden">
            <div className="h-full bg-accent transition-all" style={{ width: `${pct}%` }} />
          </div>
          <p className="mt-2 text-[11.5px] text-txt-light">
            The first build takes a couple of minutes ({d.elapsed}s so far); after that it opens at once.
          </p>
        </div>
      </Panel>
    );
  }
  return <Portfolio d={d} title={title} actions={actions} />;
}

function ProfitLink({ d }: { d: PortfolioReady }) {
  const { setPage } = useAppPage();
  const S = d.savings;
  const steps = S.steps;
  const option = {
    grid: { top: 30, right: 12, bottom: 8, left: 8, containLabel: true },
    legend: { ...LEGEND, top: 0 },
    tooltip: { ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" },
      valueFormatter: (v: number) => `₹${fmt(v, 1)} L/mo` },
    xAxis: { type: "category", data: steps.map((k) => STEP_LABEL[k]), axisLabel: { ...AXIS_LABEL, fontSize: 12 }, axisTick: { show: false } },
    yAxis: { type: "value", name: "₹ L / month", axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: S.by_source.map((src, i) => ({
      name: src.source, type: "bar", stack: "s", barMaxWidth: 70,
      itemStyle: { color: SOURCE_COL[i % SOURCE_COL.length] },
      data: steps.map((k) => src[k] ?? 0),
      label: i === S.by_source.length - 1 ? {
        show: true, position: "top", fontFamily: "IBM Plex Mono", fontSize: 11, color: COL.navy,
        formatter: (q: { dataIndex: number }) => `₹${fmt(S.total[steps[q.dataIndex]], 0)} L`,
      } : undefined,
    })),
  };
  const amiraRows = d.projects.filter((p) => p.value_source?.startsWith("AMIRA"));
  const amiraTotal = d.amira.chains.reduce((a, c) => a + (c.lakh ?? 0), 0);
  return (
    <div className="mt-4 grid gap-4 xl:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
      <div className="rounded-xl border border-border-light p-4">
        <div className="flex items-center gap-2 text-[13px] font-semibold text-navy"><Coins size={15} className="text-gold" /> Savings, step by step</div>
        {S.by_source.length ? <EChart option={option} height={250} /> : <NoData>No project in this list has a rupee value yet.</NoData>}
        <ChartNote
          what={<>How the projects turn into company profit, one step at a time. <b>Identified</b> is what closing each gap to its
            long-term target is worth; <b>Committed</b> is the short-term target the charter promises; <b>Realised</b> is what the latest
            month actually saved against the baseline; <b>Sustained</b> counts only savings that have held the target for{" "}
            {S.sustain_months} months running. Colours show where the rupee comes from: the Lost Cost Matrix (ore not mined) or AMIRA
            (chromium lost between stages, priced as ferro-chrome contribution). Only <b>controllable</b> losses carry money: the LCM
            heads it classes non-controllable (rain, for one) are not projects, and attainment rows carry no rupee value because an
            attainment gap prices every tonne not mined, whatever the cause.</>}
          now={<>Identified <b>₹{fmt(S.total.identified, 1)} L/month</b> (₹{fmt(crYear(S.total.identified), 2)} Cr a year), committed{" "}
            ₹{fmt(S.total.committed, 1)} L/month (₹{fmt(crYear(S.total.committed), 2)} Cr a year), realised{" "}
            ₹{fmt(S.total.realised, 1)} L/month, sustained ₹{fmt(S.total.sustained, 1)} L/month.
            {S.total.realised < 0 && <> Realised is <b>negative</b>: the latest month lost more than the baseline average, so these
              gaps are widening, not closing — the case for starting the projects now.</>}</>}
        />
      </div>
      <div className="rounded-xl border border-border-light p-4 text-[12.5px] text-txt-secondary">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[13px] font-semibold text-navy">Linked to AMIRA Accounting</span>
          <button type="button" onClick={() => setPage("amira")}
                  className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 text-[12px] font-medium text-navy hover:bg-bg-light">
            Open AMIRA <ArrowRight size={13} />
          </button>
        </div>
        {d.amira.month ? (
          <>
            <p className="mt-2">Chromium lost along the chain in <b>{d.amira.month}</b>, valued as ferro-chrome contribution
              {d.amira.contribution_per_mt_fecr != null && <> (₹{fmt(d.amira.contribution_per_mt_fecr, 0)} per MT FeCr)</>}:</p>
            <table className="mt-2 w-full text-[12px]">
              <tbody>
                {d.amira.chains.map((c) => (
                  <tr key={c.label} className="border-b border-border-light">
                    <td className="py-1">{c.label} chain</td><td className="py-1 text-right font-mono">₹{fmt(c.lakh, 1)} L</td>
                  </tr>
                ))}
                <tr><td className="py-1 font-semibold text-navy">Total</td><td className="py-1 text-right font-mono font-semibold text-navy">₹{fmt(amiraTotal, 1)} L</td></tr>
              </tbody>
            </table>
            <p className="mt-2">Every AMIRA stage is a candidate project; <b>{amiraRows.length}</b> made this list
              {amiraRows.length ? <> — committed ₹{fmt(amiraRows.reduce((a, p) => a + (p.savings?.committed ?? 0), 0), 1)} L/month</> : null}.
              {d.amira.rate_source && <span className="text-txt-light"> Rate: {d.amira.rate_source}.</span>}</p>
          </>
        ) : <p className="mt-2 text-txt-light">AMIRA had no complete month to read in this window.</p>}
        <div className="mt-3 border-t border-dashed border-border-light pt-2">
          <div className="font-semibold text-navy">How a project earns its money</div>
          <ol className="mt-1 list-decimal pl-5 space-y-0.5 text-[12px]">
            {d.savings.steps.map((k) => <li key={k}><b>{STEP_LABEL[k]}</b> — {STEP_HINT[k]}</li>)}
          </ol>
        </div>
      </div>
    </div>
  );
}

function Portfolio({ d, title, actions }: { d: PortfolioReady; title: string; actions?: React.ReactNode }) {
  const P = d.projects;
  const [belt, setBelt] = useState("");
  const [stat, setStat] = useState("");
  const [lead, setLead] = useState("");
  const [fam, setFam] = useState("");
  const [focus, setFocus] = useState<PyramidFocus>(null);
  const rows = useMemo(() => P.filter((p) =>
    (!belt || p.belt === belt) && (!stat || p.status === stat) && (!fam || p.family === fam)
    && (!lead || (lead === "v" ? isVacant(p) : !isVacant(p)))
    && (!focus || ((!focus.first || firstKey(p) === focus.first) && (!focus.second || secondKey(p) === focus.second)
                   && (!focus.key || p.key === focus.key)))), [P, belt, stat, lead, fam, focus]);

  const n = d.months.length;
  const cur = d.months[n - 1], prev = d.months[n - 2];
  const belts = [...new Set(P.map((p) => p.belt))];
  const fams = [...new Set(P.map((p) => p.family))];
  const vacant = P.filter(isVacant);
  const on = P.filter((p) => p.status === "On target").length;
  const off = P.filter((p) => p.status === "Off target").length;
  const worst = [...P].filter((p) => p.status === "Off target" && p.gain_lakh_month)
    .sort((a, b) => (b.gain_lakh_month ?? 0) - (a.gain_lakh_month ?? 0))[0];
  const sel = "rounded-lg border border-border bg-white px-2 py-1 text-[12px] text-navy";

  return (
    <Panel title={title} icon={FolderKanban} actions={actions}
           subtitle={`${d.months[0]} → ${cur} · ${d.candidates.length} gaps measured · ${d.ai.used ? `projects chosen by BAL-AI (${d.ai.model})` : d.ai.pending ? "ranked by ₹ at stake and gap — BAL-AI is reviewing the list…" : "ranked by ₹ at stake and gap (AI not used)"} · built ${d.generated_at}${d.refreshing && !d.ai.pending ? " · updating in the background…" : ""}`}>
      <StatBar items={[
        { label: "Project lines", value: String(P.length), tone: "navy",
          hint: belts.map((b) => `${P.filter((p) => p.belt === b).length} ${b}`).join(" · ") },
        { label: "KAM vacant", value: `${vacant.length} of ${P.length}`, tone: vacant.length ? "rose" : "emerald",
          hint: "1st- or 2nd-line role with no owner in the LCM tree" },
        { label: `Status (${d.status_month})`, value: `${on} on · ${off} off`, tone: off > on ? "amber" : "emerald", hint: "vs short-term target" },
        { label: "Identified savings", value: `₹${fmt(crYear(d.savings.total.identified), 2)} Cr/yr`, tone: "gold",
          hint: `₹${fmt(d.savings.total.identified, 1)} L/month at the [LT] targets` },
        { label: "Committed savings", value: `₹${fmt(crYear(d.savings.total.committed), 2)} Cr/yr`, tone: "indigo",
          hint: `₹${fmt(d.savings.total.committed, 1)} L/month at the [ST] targets` },
        { label: "AI", value: d.ai.used ? "BAL-AI" : d.ai.pending ? "Reviewing…" : "Not used", tone: d.ai.used || d.ai.pending ? "violet" : "slate",
          hint: d.ai.used ? d.ai.model : d.ai.pending ? "figures are final; titles and belts follow" : (d.ai.error ?? "") },
      ]} />

      {!d.ai.used && d.ai.error && (
        <p className="mt-3 text-[12px] text-warning">BAL-AI did not answer ({d.ai.error}). The list below is the data&apos;s own
          ranking, with leaders taken from the LCM owners; press &quot;Ask AI again&quot; to retry.</p>
      )}
      <ProfitPyramid projects={P} champion={P[0]?.champion_root ?? null} championRole={P[0]?.champion_root_role ?? null}
                     focus={focus} onFocus={setFocus} />

      <ProfitLink d={d} />

      {d.savings.lcm && d.savings.lcm.heads > 0 && (
        <p className="mt-2 text-[12px] text-txt-secondary">
          <b className="text-navy">Lost Cost Matrix, all {d.savings.lcm.heads} controllable loss heads</b> ({d.savings.lcm.months.join(", ")}):
          average controllable loss ₹{fmt(d.savings.lcm.baseline, 1)} L/month (₹{fmt(crYear(d.savings.lcm.baseline), 2)} Cr a year).
          Closing every one to its short-term target is worth ₹{fmt(d.savings.lcm.committed, 1)} L/month
          (₹{fmt(crYear(d.savings.lcm.committed), 2)} Cr a year). The <b>{d.savings.lcm.in_portfolio}</b> in this portfolio commit
          ₹{fmt(d.savings.lcm.in_portfolio_committed, 1)} L/month; the heads carrying {Math.round(d.savings.lcm.pareto * 100)}% of it
          are always included. Non-controllable heads are not shown.
        </p>
      )}

      {d.unattributed_months.length > 0 && (
        <p className="mt-2 text-[11.5px] text-txt-light">No loss attribution in the LCM for {d.unattributed_months.join(", ")} (no excavation plan or shift
          log) — those months are gaps in the loss trends, not zero loss.</p>
      )}

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <select className={sel} value={belt} onChange={(e) => setBelt(e.target.value)} aria-label="Belt">
          <option value="">All belts</option>{belts.map((b) => <option key={b}>{b}</option>)}
        </select>
        <select className={sel} value={stat} onChange={(e) => setStat(e.target.value)} aria-label="Status">
          <option value="">All status</option>{["On target", "Off target", "No data"].map((s) => <option key={s}>{s}</option>)}
        </select>
        <select className={sel} value={lead} onChange={(e) => setLead(e.target.value)} aria-label="Leader">
          <option value="">All KAMs</option><option value="a">KAM assigned</option><option value="v">KAM vacant</option>
        </select>
        <select className={sel} value={fam} onChange={(e) => setFam(e.target.value)} aria-label="Area">
          <option value="">All areas</option>{fams.map((f) => <option key={f}>{f}</option>)}
        </select>
        <span className="font-mono text-[11.5px] text-txt-muted">
          {rows.length} of {P.length} lines · orange dot = {cur} · hover a constraint for the standing action
        </span>
        {focus && (
          <button type="button" onClick={() => setFocus(null)}
                  className="rounded-full bg-gold/15 px-2.5 py-0.5 text-[11.5px] font-medium text-gold-dark hover:bg-gold/25">
            Pyramid: {[focus.first, focus.second !== undefined && focus.second, focus.key && "one project"].filter(Boolean).join(" › ")} ✕
          </button>
        )}
      </div>

      <div className="mt-3 overflow-x-auto -mx-5">
        <table className="w-full min-w-[1180px]">
          <thead>
            <tr>
              <Th>S.N</Th><Th>Project</Th><Th>KAM (1st / 2nd line) · champion</Th><Th>Belt</Th>
              <Th className="text-right">Baseline</Th><Th>Target</Th>
              <Th className="text-right">Last month</Th><Th className="text-right">{cur}</Th>
              <Th>Trend {d.months[0]} → {cur}</Th><Th>Status ({d.status_month})</Th>
              <Th>Savings ₹L/mo (step-wise)</Th><Th>Main constraint</Th>
            </tr>
          </thead>
          <tbody>
            {rows.map((p) => {
              const up = p.current != null && p.last != null && p.current !== p.last ? p.current > p.last : null;
              const good = up == null ? null : up === (p.dir === "Higher");
              return (
                <tr key={p.key} className="align-top">
                  <Td className="font-mono">{p.sn}</Td>
                  <Td className="min-w-[220px]">
                    <div className="font-semibold text-navy">{p.title}</div>
                    {p.lcm_vital_few && (
                      <span className="mr-1 inline-block rounded bg-gold/15 px-1.5 text-[10.5px] font-semibold text-gold-dark"
                            title="One of the controllable LCM loss heads that together carry most of the LCM's rupees: always in the portfolio">
                        LCM vital few
                      </span>
                    )}
                    <div className="text-[11.5px] text-txt-muted">{p.family} · {p.label} · {p.uom}{p.dir === "Lower" ? " · lower is better" : ""}</div>
                  </Td>
                  <Td className="whitespace-nowrap text-[12px]">
                    <div title={p.kam_first ? `1st line: ${p.kam_first.title}${p.leader_source ? ` · from ${p.leader_source}` : ""}` : undefined}>
                      <span className="text-[10.5px] font-semibold uppercase text-txt-light mr-1">1st</span>
                      {p.kam_first?.name
                        ? <span className="text-navy font-medium">{p.kam_first.name}</span>
                        : <span className="font-semibold text-danger">Vacant{p.kam_first ? ` (${p.kam_first.title})` : ""}</span>}
                    </div>
                    <div title={p.kam_second ? `2nd line${p.kam_second.title ? `: ${p.kam_second.title}` : ""} · from ${p.kam_second.source}` : "No 2nd-line KAM named"}>
                      <span className="text-[10.5px] font-semibold uppercase text-txt-light mr-1">2nd</span>
                      {p.kam_second?.name
                        ? <span className="text-navy">{p.kam_second.name}</span>
                        : p.kam_second?.vacant
                          ? <span className="font-semibold text-danger">Vacant ({p.kam_second.title})</span>
                          : <span className="text-txt-light">—</span>}
                    </div>
                    <div className="text-[11px] text-txt-muted" title={p.champion_root_role ?? undefined}>
                      Champion: {p.champion_root ?? "—"}
                    </div>
                  </Td>
                  <Td><Chip tone={BELT_TONE[p.belt] ?? "slate"}>{p.belt}</Chip>
                    <div className="mt-1 text-[11px] text-txt-light">Proposed · {p.phase}</div></Td>
                  <Td className="text-right font-mono">{f2(p.baseline)}</Td>
                  <Td className="whitespace-nowrap font-mono text-[12px]" title={`Basis: ${p.target_basis} · best month ${f2(p.bob)}`}>{targetText(p)}</Td>
                  <Td className="text-right font-mono">{f2(p.last)}<div className="text-[11px] text-txt-light">{prev}</div></Td>
                  <Td className="text-right font-mono font-bold text-navy">{f2(p.current)}
                    {good != null && <div className="text-[11px]" style={{ color: good ? COL.success : COL.danger }}>{up ? "▲" : "▼"}</div>}
                  </Td>
                  <Td><Spark p={p} months={d.months} /></Td>
                  <Td><Chip tone={p.status === "On target" ? "emerald" : p.status === "Off target" ? "rose" : "slate"} dot={false}>{p.status}</Chip></Td>
                  <Td className="whitespace-nowrap font-mono text-[11.5px]">
                    {p.savings ? (
                      <div title={`${p.value_source ?? ""}${p.overlaps ? " · restates tonnes the LCM already prices, so it is not added into the totals" : ""}`}>
                        <div><span className="text-txt-light">Identified </span>{fmt(p.savings.identified, 1)}</div>
                        <div><span className="text-txt-light">Committed </span><b className="text-navy">{fmt(p.savings.committed, 1)}</b></div>
                        <div><span className="text-txt-light">Realised </span>
                          <span style={{ color: (p.savings.realised ?? 0) > 0 ? COL.success : (p.savings.realised ?? 0) < 0 ? COL.danger : undefined }}>
                            {p.savings.realised == null ? "—" : fmt(p.savings.realised, 1)}</span></div>
                        <div><span className="text-txt-light">Sustained </span>{fmt(p.savings.sustained, 1)}
                          <span className="text-txt-light"> ({p.savings.held_months}/{d.savings.sustain_months} mo)</span></div>
                        {p.overlaps && <div className="font-sans text-[10.5px] text-txt-light">overlaps LCM · not summed</div>}
                      </div>
                    ) : <span className="text-txt-light font-sans">Non-financial</span>}
                  </Td>
                  <Td className="min-w-[240px] max-w-[320px] text-[12px] text-txt-secondary">
                    <span title={[p.why && `Why now: ${p.why}`, p.action && `Standing action (LCM): ${p.action}`].filter(Boolean).join("\n\n") || undefined}
                          className={p.why || p.action ? "cursor-help" : undefined}>
                      {p.constraint ?? p.action ?? "—"}
                    </span>
                  </Td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <ChartNote
        what={<>One line per suggested improvement project, laid out like the plant&apos;s Six Sigma tracker. BAL-AI reads every gap the
          portal can measure — loss heads in the Lost Cost Matrix, chromium lost along the AMIRA chain, activity attainment,
          excavator performance and ore grade — and picks the ones worth a project, the belt, the 1st-line KAM who owns it and the
          2nd-line KAM who runs it day to day; the Chief of Mines is the champion. All figures come from the data: the baseline is
          the average of the last {d.config.trend_months} complete months, the long-term [LT] target is the plan, SOP target or best
          month, and the short-term [ST] target closes {Math.round(d.config.gap_close * 100)}% of the gap. The small line is the
          monthly trend with the [ST] target dashed; the orange dot is {cur}. Status is judged on {d.status_month}
          {d.status_month !== cur ? ` because ${cur} has fewer than ${d.config.min_status_days} days so far` : ""}; a running month&apos;s
          loss is shown as a full-month run rate.</>}
        now={<>{P.length} projects suggested, {off} off target{vacant.length ? `, ${vacant.length} with no KAM in the role` : ""}.
          {worst && <> Biggest prize: <b>{worst.title}</b> — about ₹{fmt(worst.gain_lakh_month, 1)} L a month at the [ST] target.</>}
          {" "}Savings for each row are shown step by step: identified, committed, realised and sustained.</>}
      />
      <p className="mt-2 flex items-center gap-1.5 text-[11px] text-txt-light"><Sparkles size={12} /> The AI chooses and words the projects; it
        never supplies a number. A KAM named in the LCM tree or on the loss head always wins over the AI&apos;s choice.</p>
    </Panel>
  );
}
