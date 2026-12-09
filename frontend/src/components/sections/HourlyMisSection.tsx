"use client";
/**
 * Hourly Production MIS — shift, day and KAM performance.
 *
 * The IMS department's "KCM Hourly Production MIS", live: every figure is
 * computed on the server (services/hourly_mis.py) from what the Daily Entry
 * Hub's Hourly Production form stores, for whatever period is chosen. The
 * browser only switches between the two weather allowances (both are sent)
 * and the two ways of pricing a lost trip.
 */
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CalendarRange, Clock3, CloudRain, Gauge, Loader2, Mountain, Pickaxe, Timer, Truck } from "lucide-react";
import api from "@/lib/api";
import { useDateFilter } from "@/contexts/useDateFilter";
import { Alert, Chip, PageHeader, StatBar } from "@/components/minehub/ui";
import { NoData, Panel } from "@/components/sixsigma/shared";
import type { HourlyMisResponse, Mode } from "@/components/hourlymis/types";
import { dd, n0, n1, pct } from "@/components/hourlymis/shared";
import { DayChart, FinancialLoss, HourProfile, ShiftPanel } from "@/components/hourlymis/Charts";
import { Insights, KamConsistency, KamScorecard, LossCauses } from "@/components/hourlymis/Tables";
import { Heatmap } from "@/components/hourlymis/Heatmap";

const MODES: { id: Mode; label: string }[] = [
  { id: "R", label: "Rain hours excluded" },
  { id: "RW", label: "Rain + wet-ground hours excluded" },
];

export default function HourlyMisSection() {
  const gFrom = useDateFilter((x) => x.apiFrom);
  const gTo = useDateFilter((x) => x.apiTo);
  // The global period by default; "Show the latest data" pins the page to the
  // last month the form has anything for, until the global period changes.
  const [pin, setPin] = useState<{ from: string; to: string; g: string } | null>(null);
  const pinned = pin && pin.g === `${gFrom}|${gTo}` ? pin : null;
  const from = pinned?.from ?? gFrom;
  const to = pinned?.to ?? gTo;
  const [mode, setMode] = useState<Mode>("R");
  const [oreOnly, setOreOnly] = useState(false);
  const [tipper, setTipper] = useState<number | undefined>(undefined);

  const q = useQuery<HourlyMisResponse>({
    queryKey: ["hourly-mis", from, to, tipper ?? ""],
    queryFn: async () =>
      (await api.get("/hourly-mis", { params: { from_date: from, to_date: to, tipper_class_id: tipper }, timeout: 120000 })).data,
    staleTime: 5 * 60 * 1000,
    placeholderData: (prev) => prev,
  });
  const d = q.data;
  const v = d?.views[mode];
  const switching = q.isFetching && q.isPlaceholderData;

  const showLatest = () => {
    const last = d?.data_range.last;
    if (!last) return;
    const first = d?.data_range.first ?? last;
    const monthStart = `${last.slice(0, 7)}-01`;
    setPin({ from: monthStart < first ? first : monthStart, to: last, g: `${gFrom}|${gTo}` });
  };

  const oreIds = d?.categories.filter((c) => c.code === "ORE").map((c) => String(c.id)) ?? [];
  const obIds = d?.categories.filter((c) => c.code === "OVERBURDEN").map((c) => String(c.id)) ?? [];
  const sumOf = (ids: string[]) => ids.reduce((a, id) => a + (v?.kpi.by_category[id] ?? 0), 0);
  const ore = sumOf(oreIds), ob = sumOf(obIds);
  const oreMaterials = d?.categories.filter((c) => c.code === "ORE").flatMap((c) => c.materials) ?? [];
  const best = d?.day_totals.length ? d.day_totals.reduce((a, x) => (x.total > a.total ? x : a), d.day_totals[0]) : null;
  const oreShare = oreOnly ? (d?.costing.ore_share ?? 0) : 1;

  return (
    <div className="space-y-4">
      <PageHeader
        lead="Hourly Production" rest="MIS" icon={Clock3} tone="indigo"
        subtitle="Shift, day & KAM performance — computed live from the Hourly Production form (dumper trips, all working points)."
        actions={d && (
          <div className="flex flex-wrap items-center gap-2">
            {switching ? (
              <Chip tone="amber" dot={false}><Loader2 className="w-3 h-3 animate-spin" />Updating {dd(from)} – {dd(to)}…</Chip>
            ) : (
              <Chip tone="slate">{dd(d.from_date)} – {dd(d.to_date)}{pinned ? " · latest data" : ""}</Chip>
            )}
            {d.has_data && <Chip tone="indigo">{d.days.length} report days</Chip>}
          </div>
        )}
      />

      {d?.has_data && (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-[12.5px]">
            <span className="text-txt-muted">Weather allowance for KAM rating</span>
            <div className="inline-flex rounded-lg border border-border-light overflow-hidden" role="group" aria-label="Weather allowance">
              {MODES.map((m) => (
                <button key={m.id} type="button" onClick={() => setMode(m.id)}
                  className={`px-3 py-1.5 ${mode === m.id ? "bg-navy text-white" : "bg-bg-base text-txt-secondary hover:bg-bg-light"}`}>
                  {m.label}
                </button>
              ))}
            </div>
          </div>
          <p className="text-[12px] text-txt-muted italic">A {d.shift_windows.A} · B {d.shift_windows.B} · C {d.shift_windows.C}</p>
        </div>
      )}

      {q.isLoading ? (
        <div className="py-24 flex flex-col items-center gap-3 text-txt-muted">
          <Loader2 className="w-6 h-6 animate-spin" />Reading the hourly production report…
        </div>
      ) : q.isError ? (
        <Alert tone="error">The Hourly Production MIS could not be loaded: {(q.error as Error)?.message ?? "unknown error"}.</Alert>
      ) : !d ? null : !d.has_data ? (
        <Panel title="Nothing filed for this period" icon={CalendarRange} tone="slate">
          <NoData>
            No hourly production report has been filed between {dd(d.from_date)} and {dd(d.to_date)}.
            {d.data_range.last ? <> The form has data from {dd(d.data_range.first as string)} to {dd(d.data_range.last)}.</> : <> The form has no data yet — it fills as the Daily Entry Hub&apos;s Hourly Production form is used.</>}
          </NoData>
          {d.data_range.last && (
            <div className="text-center">
              <button type="button" onClick={showLatest} className="px-3 py-1.5 rounded-lg bg-navy text-white text-[12.5px]">
                Show the latest month with data
              </button>
            </div>
          )}
        </Panel>
      ) : v && (
        <>
          <StatBar items={[
            { label: "Total trips", value: n0(v.kpi.total_trips), icon: Truck, tone: "navy",
              hint: `${v.kpi.days} days · ${n0(v.kpi.per_day)} a day${best ? ` · best ${dd(best.d)} ${n0(best.total)}` : ""}` },
            { label: "Ore trips", value: n0(ore), icon: Pickaxe, tone: "gold",
              hint: `${v.kpi.total_trips ? pct(ore / v.kpi.total_trips) : "—"} of all trips${oreMaterials.length ? ` · incl. ${oreMaterials.join(", ")}` : ""}` },
            { label: "OB / waste trips", value: n0(ob), icon: Mountain, tone: "slate",
              hint: `${v.kpi.total_trips ? pct(ob / v.kpi.total_trips) : "—"} of trips · stripping` },
            { label: "Weather-neutral rate", value: n1(v.kpi.mine_rate), icon: Gauge, tone: "indigo",
              hint: "mine average trips per evaluated hour" },
            { label: "Rain hours lost", value: `${v.kpi.rain_hours} h`, icon: CloudRain, tone: "sky",
              hint: `${v.kpi.hours ? pct(v.kpi.rain_hours / v.kpi.hours) : "—"} of ${v.kpi.hours} h · ≈${n0(v.kpi.rain_trips_lost)} trips · ${v.kpi.wet_hours} wet-ground h` },
            { label: "Controllable idle hours", value: `${v.kpi.idle_hours} h`, icon: Timer, tone: "rose",
              hint: "zero-trip hours not due to weather" },
          ]} />

          <div className="grid xl:grid-cols-[1.4fr_1fr_1fr] gap-4">
            <DayChart d={d} v={v} />
            <ShiftPanel d={d} v={v} />
            <HourProfile d={d} v={v} />
          </div>

          <FinancialLoss d={d} v={v} oreOnly={oreOnly} setOreOnly={setOreOnly} tipper={tipper} setTipper={setTipper} />

          <div className="grid 2xl:grid-cols-[1.7fr_1fr] gap-4">
            <KamScorecard d={d} v={v} mode={mode} />
            <Insights v={v} />
          </div>

          <Heatmap d={d} v={v} mode={mode} />

          <div className="grid xl:grid-cols-2 gap-4">
            <LossCauses d={d} v={v} mode={mode} oreShare={oreShare} />
            <KamConsistency d={d} v={v} />
          </div>

          <Panel title="How causes are read" icon={CalendarRange} tone="slate"
            subtitle="Each hour's cause is read from its remark: the first rule that matches wins, in this order">
            <ol className="grid md:grid-cols-2 gap-x-6 gap-y-1.5 text-[12px] text-txt-secondary list-decimal pl-5">
              {d.method.causes.map((c) => (
                <li key={c.key}>
                  <b className="text-navy">{c.key}</b> — {c.desc}
                  <span className="text-txt-muted"> · owner: {c.owner}</span>
                  {c.weather === "R" && <span className="ml-1 text-[10.5px] px-1.5 rounded bg-sky-bg text-sky">excluded in both views</span>}
                  {c.weather === "RW" && <span className="ml-1 text-[10.5px] px-1.5 rounded bg-amber-bg text-amber">excluded in rain + wet view</span>}
                </li>
              ))}
            </ol>
            <p className="mt-3 text-[11.5px] text-txt-muted">
              Mid-day relay trips count in the mine&apos;s totals but are attributed to no KAM. A shift whose sheet names no KAM is shown as &ldquo;Not recorded&rdquo;.
              Hours with no remark have no cause; if they fall below the benchmark they are counted as &ldquo;Unreported&rdquo;.
            </p>
          </Panel>
        </>
      )}
    </div>
  );
}
