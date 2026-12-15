"use client";
/**
 * The table panels: KAM scorecard, where trips were lost, KAM consistency by
 * week, and the auto-derived insights.
 */
import { AlertTriangle, CheckCircle2, Info, Lightbulb, MinusCircle, Target, TrendingDown, Users } from "lucide-react";
import { ChartNote, Panel } from "@/components/sixsigma/shared";
import type { Basis, HourlyMisResponse, KamRow, LossKind, Mode, View } from "./types";
import { dd, lakh, n0, n1, n2, pct } from "./shared";

const RATING: Record<KamRow["rating"], { label: string; cls: string; Icon: React.ElementType }> = {
  good: { label: "Performing well", cls: "bg-emerald-bg text-emerald ring-emerald-ring", Icon: CheckCircle2 },
  ok: { label: "Meeting standard", cls: "bg-amber-bg text-amber ring-amber-ring", Icon: MinusCircle },
  poor: { label: "Needs improvement", cls: "bg-rose-bg text-rose ring-rose-ring", Icon: AlertTriangle },
};

/* ── KAM scorecard ───────────────────────────────────────────────────────── */
export function KamScorecard({ d, v, mode }: { d: HourlyMisResponse; v: View; mode: Mode }) {
  const PI_MAX = 1.4;
  const m = d.method;
  return (
    <Panel title="KAM (shift in-charge) performance scorecard — weather-neutral" icon={Users} tone="indigo"
      subtitle="Weather hours are removed from each KAM's evaluation and output is benchmarked against the mine average for the same shift (A/B/C), so night shifts and bad-weather rosters are not penalised">
      <div className="overflow-x-auto">
        <table className="w-full text-[12px]">
          <thead className="text-txt-muted text-left">
            <tr className="border-b border-border-light">
              <th className="py-1.5 pr-3">Rank · KAM</th><th className="pr-3">Shifts (A/B/C)</th>
              <th className="pr-3">Hours on duty − weather → evaluated</th><th className="pr-3 text-right">Trips</th>
              <th className="pr-3 text-right">Trips/h</th><th className="pr-3">Shift-normalised index</th>
              <th className="pr-3 text-right">Consistency</th><th className="pr-3 text-right">Idle hrs</th>
              <th className="pr-3 text-right">Reason logged</th><th className="pr-3 text-right">Score</th><th>Rating</th>
            </tr>
          </thead>
          <tbody>
            {v.kams.map((k, i) => {
              const r = RATING[k.rating];
              const w = (Math.min(k.index, PI_MAX) / PI_MAX) * 90;
              return (
                <tr key={k.kam} className="border-b border-border-light/60 align-top">
                  <td className="py-2 pr-3">
                    <b className="text-navy">{i + 1}. {k.kam}</b>
                    {k.small_sample && <span className="ml-1.5 text-[10px] px-1.5 py-0.5 rounded bg-amber-bg text-amber">small sample</span>}
                    <div className="text-[11px] text-txt-muted">Ore {n0(k.ore_trips)} trips · {k.rated_shifts} rated shifts</div>
                  </td>
                  <td className="pr-3">{k.shifts} <span className="text-txt-muted">({k.shift_mix.A}/{k.shift_mix.B}/{k.shift_mix.C})</span></td>
                  <td className="pr-3">{k.hours_on_duty} <span className="text-txt-muted">− {k.weather_hours}</span> → <b>{k.evaluated_hours}</b></td>
                  <td className="pr-3 text-right">{n0(k.trips)}</td>
                  <td className="pr-3 text-right font-semibold">{n1(k.trips_per_hour)}</td>
                  <td className="pr-3">
                    <div className="flex items-center gap-2">
                      <b className="w-9">{n2(k.index)}</b>
                      <div className="relative h-2 w-[90px] rounded bg-bg-light">
                        <span className="absolute left-0 top-0 h-2 rounded" style={{ width: w, background: k.index >= 1 ? "#2c4a7c" : "#86b6ef" }} />
                        <em className="absolute top-[-3px] h-[14px] w-[2px] bg-navy" style={{ left: 90 / PI_MAX - 1 }} />
                      </div>
                    </div>
                  </td>
                  <td className="pr-3 text-right">{pct(k.consistency)}</td>
                  <td className="pr-3 text-right">{pct(k.idle_share)}</td>
                  <td className="pr-3 text-right">{pct(k.reason_logged)}</td>
                  <td className="pr-3 text-right"><b className="text-[13px]">{Math.round(k.score)}</b></td>
                  <td>
                    <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ${r.cls}`}>
                      <r.Icon size={12} />{r.label}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="mt-3 text-[11.5px] text-txt-muted leading-relaxed">
        <b className="text-txt-secondary">Method:</b> {mode === "R" ? "hours whose remark records rain, storm or heavy wind" : "hours whose remark records rain, storm or heavy wind, or slippery / muddy ground,"} are removed from the KAM&apos;s denominator.
        Benchmark = mine-average trips per evaluated hour for that shift (A {n1(v.benchmark.A)} · B {n1(v.benchmark.B)} · C {n1(v.benchmark.C)}).
        <b> Index</b> = KAM trips ÷ benchmark trips for the same hours (1.00 = mine average; black tick).
        <b> Consistency</b> = share of rated shifts (≥ {m.min_rated_hours} evaluated hours) with index ≥ {n2(m.below)}.
        <b> Idle</b> = zero-trip evaluated hours. <b>Reason logged</b> = share of hours below {Math.round(m.low_fraction * 100)}% of benchmark with a remark written.
        <b> Score</b> = 50 × min(Index/1.2, 1) + 20 × Consistency + 15 × (1 − Idle) + 15 × Reason logged.
        Score ≥ 75 <i>and</i> index ≥ 1.00 = performing well · ≥ 60 = meeting standard · below 60 = needs improvement.
      </p>
    </Panel>
  );
}

/* ── Where were trips lost ───────────────────────────────────────────────── */
const KIND: Record<LossKind, { label: string; tag: string; bar: string }> = {
  controllable: { label: "Controllable", tag: "bg-rose-bg text-rose", bar: "bg-rose" },
  non_controllable: { label: "Non-ctrl", tag: "bg-amber-bg text-amber", bar: "bg-amber" },
  weather: { label: "Non-ctrl · weather", tag: "bg-sky-bg text-sky", bar: "bg-slate" },
};
const KINDS = Object.keys(KIND) as LossKind[];

/** The same in both weather views: the toggle changes KAM rating, not what was lost. */
export function LossCauses({ d, basis }: { d: HourlyMisResponse; basis: Basis }) {
  const f = d.loss;
  const total = f.lcm.total;
  const ok = f.status === "ok" && total != null && !!f.lcm.bases[basis];
  const rows = f.causes;
  const byKind = (k: LossKind) => rows.filter((c) => c.kind === k).reduce((a, c) => a + c.trips, 0);
  const tripsAll = rows.reduce((a, c) => a + c.trips, 0);
  const mx = Math.max(...rows.map((c) => c.trips), 1);
  // The LCM's other non-controllable heads, which "Planned break" carries.
  const ncHeads = f.lcm.heads
    .filter((h) => h.type !== "Controllable" && h.label !== f.lcm.weather_head)
    .map((h) => h.label.toLowerCase());
  const topCtrl = rows.find((c) => c.kind === "controllable");
  const seg = (val: number, cls: string, label: string) =>
    val > 0 ? <div key={label} className={`${cls} flex items-center justify-center text-white text-[11px] font-semibold`} style={{ flex: val }} title={label}>{n0(val)}</div> : null;
  return (
    <Panel title="Where were trips lost? — shortfall against shift benchmark" icon={TrendingDown} tone="rose"
      subtitle="Trips and hours from the hourly remarks, against the rain-excluded shift benchmark; value tied to the LCM">
      <div className="flex items-baseline gap-2 mb-1.5">
        <b className="font-condensed text-[24px] text-navy">{n0(f.trips_short)}</b>
        <span className="text-[12px] text-txt-muted">trips short of benchmark</span>
      </div>
      <div className="flex h-6 rounded overflow-hidden mb-1.5 bg-bg-light">
        {KINDS.map((k) => seg(byKind(k), KIND[k].bar, KIND[k].label))}
      </div>
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11.5px] text-txt-muted mb-3">
        {KINDS.map((k) => (
          <span key={k}><i className={`inline-block w-2.5 h-2.5 rounded-sm ${KIND[k].bar} mr-1`} />{KIND[k].label} <b>{n0(byKind(k))}</b> ({tripsAll ? pct(byKind(k) / tripsAll) : "—"})</span>
        ))}
      </div>
      <table className="w-full text-[12px]">
        <thead className="text-txt-muted text-left">
          <tr className="border-b border-border-light">
            <th className="py-1.5 pr-3">Cause</th><th className="pr-3">Owner</th><th className="pr-3">Type</th>
            <th className="pr-3 w-[26%]">Trips lost</th><th className="pr-3 text-right">Hours</th>
            {ok && <th className="pr-3 text-right">Value</th>}{ok && <th className="text-right">Share</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((c) => {
            const v = c.value[basis];
            return (
              <tr key={c.cause} className="border-b border-border-light/60">
                <td className="py-1.5 pr-3"><b className="text-navy">{c.cause}</b><div className="text-[11px] text-txt-muted">{c.desc}</div></td>
                <td className="pr-3"><span className="text-[11px] px-1.5 py-0.5 rounded bg-bg-light text-txt-secondary">{c.owner}</span></td>
                <td className="pr-3"><span className={`text-[10.5px] px-1.5 py-0.5 rounded whitespace-nowrap ${KIND[c.kind].tag}`}>{KIND[c.kind].label}</span></td>
                <td className="pr-3">
                  <div className="flex items-center gap-2">
                    <div className={`h-2 rounded ${c.cause === "Unreported" ? "bg-slate-light" : c.kind === "controllable" ? "bg-rose/70" : "bg-slate/50"}`}
                      style={{ width: `${Math.max(2, (100 * c.trips) / mx)}%` }} />
                    <b>{n0(c.trips)}</b>
                  </div>
                </td>
                <td className="pr-3 text-right">{c.hours}</td>
                {ok && <td className="pr-3 text-right font-semibold">{lakh(v)}</td>}
                {ok && <td className="text-right">{v != null && total ? `${((100 * v) / total).toFixed(1)}%` : "—"}</td>}
              </tr>
            );
          })}
          <tr className="bg-bg-light font-semibold">
            <td className="py-1.5 pr-3" colSpan={3}>Total{ok ? " — matches the LCM" : ""}</td>
            <td className="pr-3">{n0(f.trips_short)}</td>
            <td className="pr-3 text-right">{rows.reduce((a, c) => a + c.hours, 0)}</td>
            {ok && <td className="pr-3 text-right">{lakh(rows.reduce((a, c) => a + (c.value[basis] ?? 0), 0))}</td>}
            {ok && <td className="text-right">100%</td>}
          </tr>
        </tbody>
      </table>
      <ChartNote
        what={<>Each below-benchmark hour&apos;s shortfall is charged to the cause its remark names, read by the rules listed under &ldquo;How causes are read&rdquo; at the foot of the page; &ldquo;Unreported&rdquo; is a below-benchmark hour with no remark at all.
          {ok && <> Value: Rain and Wet ground share the LCM head &ldquo;{f.lcm.weather_head}&rdquo;; Planned break carries the LCM&apos;s other non-controllable heads{ncHeads.length ? ` (${ncHeads.join(", ")})` : ""}; the remaining causes share the LCM controllable value in proportion to trips lost.</>}</>}
        now={topCtrl ? <>The largest controllable cause is {topCtrl.cause}: about {n0(topCtrl.trips)} trips over {topCtrl.hours} hours{ok ? `, ${lakh(topCtrl.value[basis])}` : ""}.</> : undefined}
      />
    </Panel>
  );
}

/* ── KAM consistency ─────────────────────────────────────────────────────── */
export function KamConsistency({ d, v }: { d: HourlyMisResponse; v: View }) {
  const m = d.method;
  const seg = (n: number, cls: string, title: string) =>
    n ? <div className={`${cls} text-[10.5px] font-semibold flex items-center justify-center`} style={{ flex: n }} title={title}>{n}</div> : null;
  return (
    <Panel title="KAM consistency — how often each KAM beat the mine average" icon={Target} tone="indigo"
      subtitle="Each shift graded against the mine average for that shift, weather removed. Weekly columns show the KAM's index (1.00 = mine average) and the change from the previous week">
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11.5px] text-txt-muted mb-2">
        <span><i className="inline-block w-2.5 h-2.5 rounded-sm bg-emerald mr-1" />Above average (≥ {n2(m.above)})</span>
        <span><i className="inline-block w-2.5 h-2.5 rounded-sm bg-[#c3c2b7] mr-1" />At average ({n2(m.below)}–{n2(m.above - 0.01)})</span>
        <span><i className="inline-block w-2.5 h-2.5 rounded-sm bg-rose mr-1" />Below average (&lt; {n2(m.below)})</span>
        <span><i className="inline-block w-2.5 h-2.5 rounded-sm mr-1" style={{ background: "repeating-linear-gradient(45deg,#9aa3ad 0 1.5px,#eceef0 1.5px 4px)" }} />Weather-washed (&lt; {m.min_rated_hours} workable hrs)</span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-[12px]">
          <thead className="text-txt-muted text-left">
            <tr className="border-b border-border-light">
              <th className="py-1.5 pr-3">KAM</th><th className="pr-3 min-w-[180px]">Shift outcomes (number of shifts)</th>
              {v.weeks.map((w) => <th key={w.from} className="pr-3 text-center whitespace-nowrap">{dd(w.from)}–{dd(w.to)}</th>)}
            </tr>
          </thead>
          <tbody>
            {v.kams.map((k) => (
              <tr key={k.kam} className="border-b border-border-light/60">
                <td className="py-1.5 pr-3 font-semibold text-navy whitespace-nowrap">{k.kam}</td>
                <td className="pr-3">
                  <div className="flex h-5 rounded overflow-hidden">
                    {seg(k.outcomes.above, "bg-emerald text-white", "Above average")}
                    {seg(k.outcomes.at, "bg-[#c3c2b7] text-navy", "At average")}
                    {seg(k.outcomes.below, "bg-rose text-white", "Below average")}
                    {k.outcomes.washed ? <div className="text-[10.5px] font-semibold flex items-center justify-center text-navy" title="Weather-washed"
                      style={{ flex: k.outcomes.washed, background: "repeating-linear-gradient(45deg,#9aa3ad 0 1.5px,#eceef0 1.5px 4px)" }}>{k.outcomes.washed}</div> : null}
                  </div>
                </td>
                {k.weeks.map((w, i) => (
                  <td key={i} className="pr-3 text-center">
                    {w ? (
                      <>
                        <b>{n2(w.index)}</b>{" "}
                        {w.move === "up" && <span className="text-emerald">▲</span>}
                        {w.move === "down" && <span className="text-rose">▼</span>}
                        {w.move === "flat" && <span className="text-txt-muted">▬</span>}
                        <div className="text-[10px] text-txt-muted">{w.shifts} shift{w.shifts > 1 ? "s" : ""}</div>
                      </>
                    ) : <span className="text-txt-muted">—</span>}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ChartNote
        what={<>A long green section means the KAM regularly beats the mine average; a long red section means frequent weak shifts to review. Weather-washed shifts are hatched and not counted against the KAM. ▲ improving · ▼ declining · ▬ steady (a change of more than ±{m.trend_eps} counts).</>}
      />
    </Panel>
  );
}

/* ── Insights ────────────────────────────────────────────────────────────── */
const ICON: Record<string, { Icon: React.ElementType; cls: string }> = {
  good: { Icon: CheckCircle2, cls: "text-emerald bg-emerald-bg" },
  warn: { Icon: AlertTriangle, cls: "text-amber bg-amber-bg" },
  crit: { Icon: AlertTriangle, cls: "text-rose bg-rose-bg" },
  info: { Icon: Info, cls: "text-sky bg-sky-bg" },
};
export function Insights({ v }: { v: View }) {
  return (
    <Panel title="Key insights & management actions" icon={Lightbulb} tone="gold" subtitle="Derived automatically from the period's data">
      <ul className="space-y-2.5">
        {v.insights.map((x, i) => {
          const s = ICON[x.tone] ?? ICON.info;
          return (
            <li key={i} className="flex gap-2.5 text-[12.5px] text-txt-secondary leading-relaxed">
              <span className={`w-6 h-6 shrink-0 rounded-full flex items-center justify-center ${s.cls}`}><s.Icon size={13} /></span>
              <span>{x.text}</span>
            </li>
          );
        })}
      </ul>
    </Panel>
  );
}
