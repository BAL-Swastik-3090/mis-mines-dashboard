"use client";
/**
 * The chart panels: day performance by material, shift performance, the
 * clock-hour profile and the financial loss by shift. Each carries the
 * "What this shows" note every graph on the dashboard has.
 */
import { CalendarDays, Clock3, IndianRupee, Layers3 } from "lucide-react";
import {
  AXIS_LABEL, AXIS_NAME, COL, ChartNote, EChart, LEGEND, NoData, Panel, SPLIT, TOOLTIP, refLine,
} from "@/components/sixsigma/shared";
import type { HourlyMisResponse, View } from "./types";
import { SHIFTS, SHIFT_COL, SHIFT_TINT, catColor, dd, dnum, inr, n0, n1, pct, shortName } from "./shared";

/* ── Day performance — trips by material ─────────────────────────────────── */
export function DayChart({ d, v }: { d: HourlyMisResponse; v: View }) {
  const days = d.day_totals;
  if (!days.length) return null;
  const avg = days.reduce((a, x) => a + x.total, 0) / days.length;
  const best = days.reduce((a, x) => (x.total > a.total ? x : a), days[0]);
  const worst = days.reduce((a, x) => (x.total < a.total ? x : a), days[0]);
  const series = d.categories.map((c, i) => ({
    name: c.label, type: "bar", stack: "t", barMaxWidth: 26,
    itemStyle: { color: catColor(i) },
    data: days.map((x) => x.by_category[String(c.id)] ?? 0),
  }));
  const option = {
    tooltip: {
      ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" },
      formatter: (ps: { dataIndex: number }[]) => {
        const x = days[ps[0].dataIndex];
        const rows = d.categories.map((c, i) =>
          `<div style="display:flex;justify-content:space-between;gap:14px"><span><i style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${catColor(i)};margin-right:6px"></i>${c.label}</span><b>${n0(x.by_category[String(c.id)] ?? 0)}</b></div>`).join("");
        const ks = SHIFTS.map((s) => `${s}: ${x.kams[s] ?? "—"}`).join(" · ");
        return `<b>${dd(x.d)} — ${n0(x.total)} trips</b><div style="opacity:.75;font-size:11px;margin:2px 0 4px">${ks}</div>${rows}`
          + `<div style="display:flex;justify-content:space-between;gap:14px;margin-top:4px"><span>Mid-day relay</span><b>${n0(x.mid)}</b></div>`
          + `<div style="display:flex;justify-content:space-between;gap:14px"><span>Rain hours</span><b>${x.rain_hours}</b></div>`;
      },
    },
    legend: { ...LEGEND, data: d.categories.map((c) => c.label) },
    grid: { left: 46, right: 14, top: 34, bottom: 46 },
    xAxis: [
      { type: "category", data: days.map((x) => dnum(x.d)), axisLabel: AXIS_LABEL, axisTick: { show: false } },
      // The rain strip: hours of rain that day, under the bars.
      { type: "category", position: "bottom", offset: 20, data: days.map((x) => (x.rain_hours ? `${x.rain_hours}h` : "")),
        axisLine: { show: false }, axisTick: { show: false },
        axisLabel: { ...AXIS_LABEL, color: "#4a6fa5", fontSize: 10 } },
    ],
    yAxis: { type: "value", name: "Trips", nameTextStyle: AXIS_NAME, axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: [...series, { ...refLine(`Period average ${n0(avg)}/day`, Math.round(avg), days.length, COL.navy), xAxisIndex: 0 }],
  };
  return (
    <Panel title="Day performance — trips by material" icon={CalendarDays} tone="indigo"
      subtitle="Daily total incl. mid-day relay trips · the blue figures under the axis are that day's rain hours (non-controllable)">
      <EChart option={option} height={300} />
      <ChartNote
        what={<>Each bar is one report day, split by the material moved (the portal&apos;s material category of each working point). The dashed line is the period&apos;s average day. Under each bar, the hours that day whose remark records rain.</>}
        now={<>{days.length} days, {n0(v.kpi.total_trips)} trips — {n0(avg)} a day on average. Best {dd(best.d)} ({n0(best.total)}); weakest {dd(worst.d)} ({n0(worst.total)}{worst.rain_hours ? `, ${worst.rain_hours} h of rain` : ""}).</>}
      />
    </Panel>
  );
}

/* ── Shift performance ───────────────────────────────────────────────────── */
export function ShiftPanel({ d, v }: { d: HourlyMisResponse; v: View }) {
  const all = v.shifts.reduce((a, s) => a + s.trips, 0) || 1;
  const option = {
    tooltip: { ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" } },
    grid: { left: 58, right: 40, top: 8, bottom: 8 },
    xAxis: { type: "value", show: false },
    yAxis: { type: "category", inverse: true, data: v.shifts.map((s) => `Shift ${s.shift}`), axisLabel: AXIS_LABEL, axisTick: { show: false }, axisLine: { show: false } },
    series: [{
      type: "bar", barWidth: 16, name: "Trips / evaluated hour",
      data: v.shifts.map((s) => ({ value: s.rate, itemStyle: { color: SHIFT_COL[s.shift], borderRadius: [0, 4, 4, 0] } })),
      label: { show: true, position: "right", formatter: (p: { value: number }) => n1(p.value), fontWeight: 600, color: COL.navy },
    }],
  };
  return (
    <Panel title="Shift performance" icon={Layers3} tone="indigo"
      subtitle={SHIFTS.map((s) => `${s} ${d.shift_windows[s] ?? ""}`).join(" · ") + " · rate = trips per evaluated hour"}>
      <div className="grid grid-cols-3 gap-2">
        {v.shifts.map((s) => (
          <div key={s.shift} className="rounded-lg border border-border-light px-3 py-2" style={{ background: SHIFT_TINT[s.shift] }}>
            <div className="flex items-baseline justify-between">
              <b className="text-navy text-[13px]">Shift {s.shift}</b>
              <span className="text-[10.5px] text-txt-muted">{d.shift_windows[s.shift]}</span>
            </div>
            <div className="font-condensed font-extrabold text-[22px] text-navy leading-tight">
              {n0(s.trips)} <span className="text-[11px] font-medium text-txt-muted">· {pct(s.trips / all)}</span>
            </div>
            <dl className="text-[11.5px] text-txt-secondary space-y-0.5 mt-1">
              <div className="flex justify-between"><dt>Rate (trips/h)</dt><dd className="font-semibold">{n1(s.rate)}</dd></div>
              <div className="flex justify-between"><dt>Rain hours</dt><dd className="font-semibold">{s.rain_hours}</dd></div>
              <div className="flex justify-between"><dt>Idle hours</dt><dd className="font-semibold">{s.idle_hours}</dd></div>
              <div className="flex justify-between gap-2"><dt>Best KAM</dt>
                <dd className="font-semibold text-right">{s.best_kam ? `${shortName(s.best_kam)} · ${n1(s.best_rate)}` : "—"}</dd></div>
            </dl>
          </div>
        ))}
      </div>
      <EChart option={option} height={110} />
      <ChartNote
        what={<>Trips per evaluated hour in each shift — weather hours removed — which is also the benchmark each KAM is measured against. &ldquo;Best KAM&rdquo; needs at least {d.method.best_min_hours} evaluated hours in that shift.</>}
        now={v.night_gap_pct != null ? <>Night shift C runs {n1(Math.abs(v.night_gap_pct))}% {v.night_gap_pct >= 0 ? "below" : "above"} the A/B average.</> : undefined}
      />
    </Panel>
  );
}

/* ── Hourly profile ──────────────────────────────────────────────────────── */
export function HourProfile({ d, v }: { d: HourlyMisResponse; v: View }) {
  const prof = v.hour_profile;
  const lab = (h: number) => d.hours.find((x) => x.h === h)?.label ?? String(h);
  const shiftOf = (h: number) => d.hours.find((x) => x.h === h)?.shift ?? "A";
  const vals = prof.filter((p) => p.avg != null).map((p) => p.avg as number);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const weakest = prof.find((p) => p.avg === lo);
  const option = {
    tooltip: {
      ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" },
      formatter: (ps: { dataIndex: number }[]) => {
        const p = prof[ps[0].dataIndex];
        return `<b>${lab(p.h)} (Shift ${shiftOf(p.h)})</b><br/>Avg trips / hour: <b>${n1(p.avg)}</b><br/><span style="opacity:.75">${p.n} evaluated hours · shift benchmark ${n1(v.benchmark[shiftOf(p.h)])}</span>`;
      },
    },
    grid: { left: 40, right: 10, top: 14, bottom: 40 },
    xAxis: { type: "category", data: prof.map((p) => lab(p.h)), axisLabel: { ...AXIS_LABEL, interval: 1 }, axisTick: { show: false },
      name: "Clock hour (start)", nameLocation: "middle", nameGap: 26, nameTextStyle: AXIS_NAME },
    yAxis: { type: "value", axisLabel: AXIS_LABEL, splitLine: SPLIT },
    series: [{
      type: "bar", barMaxWidth: 16,
      data: prof.map((p) => ({
        value: p.avg, itemStyle: { color: p.avg === lo ? COL.danger : p.avg === hi ? COL.success : SHIFT_COL[shiftOf(p.h)], borderRadius: [3, 3, 0, 0] },
      })),
      label: { show: true, position: "top", fontSize: 10, color: COL.navy,
        formatter: (p: { value: number }) => (p.value === lo || p.value === hi ? n1(p.value) : "") },
    }],
  };
  return (
    <Panel title="Hourly profile — average trips per evaluated hour" icon={Clock3} tone="indigo"
      subtitle="Clock-hour average across all days, weather hours removed · reveals changeover & break losses">
      <EChart option={option} height={300} />
      <ChartNote
        what={<>The average trips in each clock hour over the period, with weather hours taken out, coloured by shift. Dips at the same hour every day point at a changeover, a meal break or a start-up delay rather than bad luck.</>}
        now={weakest ? <>Weakest hour {lab(weakest.h)} ({n1(weakest.avg)} trips/h); strongest {n1(hi)} trips/h.</> : undefined}
      />
    </Panel>
  );
}

/* ── Financial loss impact ───────────────────────────────────────────────── */
export function FinancialLoss({ d, v, oreOnly, setOreOnly, tipper, setTipper, exporting = false }: {
  d: HourlyMisResponse; v: View; oreOnly: boolean; setOreOnly: (b: boolean) => void;
  tipper: number | undefined; setTipper: (id: number | undefined) => void;
  /** Being captured for the HTML file — see HourlyMisSection's export. */
  exporting?: boolean;
}) {
  const f = v.financial;
  const c = d.costing;
  const share = oreOnly ? (c.ore_share ?? 0) : 1;
  const val = (x: number | null) => (x == null ? null : x * share);
  const option = {
    tooltip: {
      ...TOOLTIP, trigger: "axis", axisPointer: { type: "shadow" },
      formatter: (ps: { dataIndex: number }[]) => {
        const s = f.shifts[ps[0].dataIndex];
        const top = s.top_hours.map((h) => `<div style="display:flex;justify-content:space-between;gap:14px"><span>${dd(h.d)} ${d.hours.find((x) => x.h === h.h)?.label ?? ""} · ${h.cause}</span><b>${n1(h.gap)} trips</b></div>`).join("");
        return `<b>Shift ${s.shift} · ${d.shift_windows[s.shift] ?? ""}</b><br/>Loss <b>${inr(val(s.value))}</b> · ${n1(s.trips_lost)} trips · ${s.hours_below} h below benchmark<div style="margin-top:4px;opacity:.8">Largest loss hours:</div>${top}`;
      },
    },
    grid: { left: 70, right: 16, top: 16, bottom: 30 },
    xAxis: { type: "category", data: f.shifts.map((s) => `Shift ${s.shift}`), axisLabel: AXIS_LABEL, axisTick: { show: false } },
    yAxis: { type: "value", name: "₹ Lakh", nameTextStyle: AXIS_NAME, axisLabel: { ...AXIS_LABEL, formatter: (x: number) => n0(x) }, splitLine: SPLIT },
    series: [{
      type: "bar", barMaxWidth: 90,
      data: f.shifts.map((s) => ({ value: s.value != null ? Math.round((val(s.value) as number) / 1e5) : 0,
        itemStyle: { color: SHIFT_COL[s.shift], borderRadius: [5, 5, 0, 0] } })),
      label: { show: true, position: "top", fontWeight: 700, color: COL.navy, formatter: (p: { value: number }) => `₹${n0(p.value)} L` },
    }],
  };
  const total = val(f.value);
  const maxVal = Math.max(...f.shifts.map((s) => s.value ?? 0), 1);
  return (
    <Panel title="Financial loss impact — hourly shortfall valued (shift-wise, INR)" icon={IndianRupee} tone="gold"
      subtitle="Controllable shortfall against the shift benchmark, weather hours excluded, priced at tipper payload × IBM ore rate"
      actions={
        <div className="flex flex-wrap items-center gap-2 text-[12px]">
          {exporting ? (() => {
            // The saved file cannot ask the server for another tipper class,
            // so it states the one the figures were priced at instead of
            // showing a drop-down that would do nothing.
            const t = c.tipper_classes.find((x) => x.id === (tipper ?? c.tipper_class?.id));
            return t ? (
              <span className="border border-border-light rounded-md px-2 py-1 bg-bg-base" title="Tipper class whose payload values a trip">
                {t.label} · {t.payload_t} t
              </span>
            ) : null;
          })() : (
            <select value={tipper ?? c.tipper_class?.id ?? ""} onChange={(e) => setTipper(e.target.value ? Number(e.target.value) : undefined)}
              className="border border-border-light rounded-md px-2 py-1 bg-bg-base" title="Tipper class whose payload values a trip">
              {c.tipper_classes.map((t) => <option key={t.id} value={t.id}>{t.label} · {t.payload_t} t</option>)}
            </select>
          )}
          {/* data-hm-* lets the saved HTML file switch these two itself
              (HourlyMisSection's export); on the page they do nothing. */}
          <div className="inline-flex rounded-md border border-border-light overflow-hidden">
            <button type="button" onClick={() => setOreOnly(false)} className={`px-2 py-1 ${!oreOnly ? "bg-navy text-white" : "bg-bg-base"}`}
              data-hm-set="ore=0" data-hm-base="px-2 py-1" data-hm-on="bg-navy text-white" data-hm-off="bg-bg-base">All trips at ore value</button>
            <button type="button" onClick={() => setOreOnly(true)} className={`px-2 py-1 ${oreOnly ? "bg-navy text-white" : "bg-bg-base"}`}
              data-hm-set="ore=1" data-hm-base="px-2 py-1" data-hm-on="bg-navy text-white" data-hm-off="bg-bg-base"
              disabled={c.ore_share == null}>Ore share only</button>
          </div>
        </div>
      }>
      {c.value_per_trip == null ? (
        <NoData>
          The rupee value cannot be worked out for this period: {c.rate == null
            ? <>the plan-weighted IBM ore rate is unavailable ({c.rate_error ?? c.rate_status ?? "no grade plan or bulletin"}).</>
            : <>no active tipper class carries a payload.</>} The trip figures below are still right.
        </NoData>
      ) : (
        <div className="grid lg:grid-cols-[1fr_320px] gap-4">
          <EChart option={option} height={240} />
          <div className="rounded-lg border border-border-light bg-bg-light p-3 text-[12px] text-txt-secondary space-y-1.5">
            <div className="font-semibold text-navy">Period summary</div>
            <div className="text-[15px] font-bold text-navy">{inr(total)}</div>
            <div>Trips lost: <b>{n0(f.trips_lost)}</b> ({f.hours_below} h below benchmark)</div>
            <div>Per day: <b>{inr(val(f.value_per_day))}</b></div>
            <div>Costing: {c.tipper_class?.payload_t} t × ₹{n0(c.rate)}/t = <b>₹{n0(c.value_per_trip)}</b> a trip{oreOnly && c.ore_share != null ? <> × ore share {pct(c.ore_share)}</> : null}</div>
            <div className="text-[11px] text-txt-muted">{c.rate_source}{c.rate_stale ? " (last read copy)" : ""} · plan-weighted, as the LCM screen values ore</div>
          </div>
        </div>
      )}
      <div className="overflow-x-auto mt-3">
        <table className="w-full text-[12px]">
          <thead className="text-txt-muted text-left">
            <tr className="border-b border-border-light">
              <th className="py-1.5 pr-3">Shift</th><th className="pr-3">Window</th><th className="pr-3 w-[34%]">Loss value</th>
              <th className="pr-3 text-right">Trips lost</th><th className="pr-3 text-right">Hours below</th>
              <th className="pr-3 text-right">Avg loss / evaluated hour</th><th className="text-right">Share</th>
            </tr>
          </thead>
          <tbody>
            {f.shifts.map((s) => (
              <tr key={s.shift} className="border-b border-border-light/60">
                <td className="py-1.5 pr-3 font-semibold text-navy">Shift {s.shift}</td>
                <td className="pr-3">{d.shift_windows[s.shift]}</td>
                <td className="pr-3">
                  <div className="flex items-center gap-2">
                    <div className="h-2 rounded bg-gold/70" style={{ width: `${Math.max(2, (100 * (s.value ?? 0)) / maxVal)}%` }} />
                    <b>{inr(val(s.value))}</b>
                  </div>
                </td>
                <td className="pr-3 text-right font-semibold">{n0(s.trips_lost)}</td>
                <td className="pr-3 text-right">{s.hours_below} h</td>
                <td className="pr-3 text-right">{inr(val(s.value_per_hour))}</td>
                <td className="text-right font-semibold">{f.trips_lost ? pct(s.trips_lost / f.trips_lost) : "—"}</td>
              </tr>
            ))}
            <tr className="bg-bg-light font-semibold">
              <td className="py-1.5 pr-3" colSpan={2}>Total controllable (weather-neutral)</td>
              <td className="pr-3">{inr(total)}</td><td className="pr-3 text-right">{n0(f.trips_lost)}</td>
              <td className="pr-3 text-right">{f.hours_below} h</td><td className="pr-3" /><td className="text-right">100%</td>
            </tr>
          </tbody>
        </table>
      </div>
      <ChartNote
        what={<>For every evaluated hour below its shift benchmark, the gap (benchmark − actual trips) is a lost trip, priced at the tipper payload (portal tipper class) × the plan-weighted IBM ore rate for the period. Rain{" "}
          and, if selected, wet-ground hours are excluded — this is the controllable loss only. &ldquo;All trips at ore value&rdquo; is the IMS report&apos;s method; &ldquo;Ore share only&rdquo; scales it by the share of trips that were ore, because an OB trip does not carry ore value.</>}
        now={<>{inr(total)} over {d.days.length} days — {n0(f.trips_lost)} trips in {f.hours_below} hours below benchmark.</>}
      />
    </Panel>
  );
}
