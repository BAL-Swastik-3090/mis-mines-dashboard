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
import { CalendarRange, Check, Clock3, CloudRain, Download, Gauge, Loader2, Mountain, Pickaxe, Timer, Truck } from "lucide-react";
import api from "@/lib/api";
import { useDateFilter } from "@/contexts/useDateFilter";
import { Alert, Chip, PageHeader, StatBar } from "@/components/minehub/ui";
import { NoData, Panel } from "@/components/sixsigma/shared";
import type { HourlyMisResponse, Mode, View } from "@/components/hourlymis/types";
import { dd, n0, n1, pct } from "@/components/hourlymis/shared";
import { DayChart, FinancialLoss, HourProfile, ShiftPanel } from "@/components/hourlymis/Charts";
import { Insights, KamConsistency, KamScorecard, LossCauses } from "@/components/hourlymis/Tables";
import { Heatmap } from "@/components/hourlymis/Heatmap";
import { downloadDashboard } from "@/utils/downloadDashboard";
import { useExporting, withExportMode } from "@/contexts/useExportMode";

// "1 Dec 2026", for the export banner — the file is read long after the day,
// so unlike the on-screen chip it carries the year.
const longDate = (iso: string) =>
  new Date(iso + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });

const MODES: { id: Mode; label: string }[] = [
  { id: "R", label: "Rain hours excluded" },
  { id: "RW", label: "Rain + wet-ground hours excluded" },
];

/*
 * THE SAVED FILE KEEPS ITS SWITCHES WORKING.
 *
 * The export is a copy of the page, and a copy has no React behind it: the
 * weather-allowance switch and "All trips / Ore share only" would arrive
 * looking live and doing nothing. Both are choices between figures the page
 * already has (the server sends both weather views; ore share is a multiplier),
 * so while exporting the page draws EVERY variant, each wrapped in
 * data-hm-when="mode=…" / "ore=…", and this script — carried into the file
 * inside the section — shows the chosen one and swaps on click. Buttons name
 * what they set in data-hm-set and their classes in data-hm-base/on/off.
 *
 * On the page itself the script never runs: markup set through innerHTML does
 * not execute, and the block is only rendered during the capture anyway.
 * Plain ES5, because the file is opened years later with no build step.
 */
const SWITCH_SCRIPT = `(function () {
  try {
    var parse = function (s) {
      var o = {}, parts = String(s || "").split(";");
      for (var i = 0; i < parts.length; i++) {
        var kv = parts[i].split("=");
        if (kv[0]) o[kv[0]] = kv[1];
      }
      return o;
    };
    var holder = document.querySelector("[data-hm-state]");
    var state = parse(holder && holder.getAttribute("data-hm-state"));
    var matches = function (cond) {
      for (var k in cond) if (cond.hasOwnProperty(k) && state[k] !== cond[k]) return false;
      return true;
    };
    var apply = function () {
      var w = document.querySelectorAll("[data-hm-when]");
      for (var i = 0; i < w.length; i++) {
        w[i].style.display = matches(parse(w[i].getAttribute("data-hm-when"))) ? "" : "none";
      }
      var b = document.querySelectorAll("[data-hm-set]");
      for (var j = 0; j < b.length; j++) {
        var on = matches(parse(b[j].getAttribute("data-hm-set")));
        b[j].className = (b[j].getAttribute("data-hm-base") || "") + " " +
          (b[j].getAttribute(on ? "data-hm-on" : "data-hm-off") || "");
        b[j].setAttribute("aria-pressed", on ? "true" : "false");
      }
    };
    document.addEventListener("click", function (e) {
      var t = e.target;
      while (t && t !== document && !(t.getAttribute && t.getAttribute("data-hm-set"))) t = t.parentNode;
      if (!t || t === document || t.disabled) return;
      var set = parse(t.getAttribute("data-hm-set"));
      for (var k in set) if (set.hasOwnProperty(k)) state[k] = set[k];
      apply();
    });
    apply();
  } catch (err) {
    if (window.console && console.error) console.error("hourly MIS switches", err);
  }
})();`;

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

  // THE WHOLE PAGE AS ONE HTML FILE — the same export the OEE Analysis page
  // has (utils/downloadDashboard), pointed at this section only. The banner
  // states the period the figures actually cover (the server's from/to,
  // which "Show the latest data" may have moved off the global filter).
  const periodLabel = useDateFilter((x) => x.periodLabel);
  const exporting = useExporting();
  const [busy, setBusy] = useState(false);
  const [htmlDone, setHtmlDone] = useState(false);
  const canExport = !!d?.has_data && !q.isFetching && !busy;
  async function handleHtml() {
    if (!d || !canExport) return;
    setBusy(true);
    setHtmlDone(false);
    try {
      await withExportMode(() =>
        downloadDashboard({
          dateRange: `${longDate(d.from_date)} – ${longDate(d.to_date)}`,
          periodLabel: pinned ? "LATEST" : periodLabel,
          rootSelector: "#hourly-mis-section",
          title: "Hourly Production MIS",
          fileStem: "kaliapani-hourly-production-mis",
        }),
      );
      setHtmlDone(true);
      setTimeout(() => setHtmlDone(false), 2500);
    } finally {
      setBusy(false);
    }
  }

  const showLatest = () => {
    const last = d?.data_range.last;
    if (!last) return;
    const first = d?.data_range.first ?? last;
    const monthStart = `${last.slice(0, 7)}-01`;
    setPin({ from: monthStart < first ? first : monthStart, to: last, g: `${gFrom}|${gTo}` });
  };

  const oreIds = d?.categories.filter((c) => c.code === "ORE").map((c) => String(c.id)) ?? [];
  const obIds = d?.categories.filter((c) => c.code === "OVERBURDEN").map((c) => String(c.id)) ?? [];
  const oreMaterials = d?.categories.filter((c) => c.code === "ORE").flatMap((c) => c.materials) ?? [];
  const best = d?.day_totals.length ? d.day_totals.reduce((a, x) => (x.total > a.total ? x : a), d.day_totals[0]) : null;

  // The ore-share variants the export carries: both when ore share is known,
  // otherwise only "all trips" (the page disables the other button then too).
  const oreChoices: boolean[] = exporting
    ? (d?.costing.ore_share != null ? [false, true] : [false])
    : [oreOnly];
  const oreWrap = (o: boolean, node: React.ReactNode) =>
    exporting ? <div key={o ? "ore" : "all"} data-hm-when={`ore=${o ? 1 : 0}`}>{node}</div> : node;

  // Everything that depends on the weather view, for one view.
  const renderView = (m: Mode, vv: View) => {
    const sumOf = (ids: string[]) => ids.reduce((a, id) => a + (vv.kpi.by_category[id] ?? 0), 0);
    const ore = sumOf(oreIds), ob = sumOf(obIds);
    return (
      <>
        <StatBar items={[
          { label: "Total trips", value: n0(vv.kpi.total_trips), icon: Truck, tone: "navy",
            hint: `${vv.kpi.days} days · ${n0(vv.kpi.per_day)} a day${best ? ` · best ${dd(best.d)} ${n0(best.total)}` : ""}` },
          { label: "Ore trips", value: n0(ore), icon: Pickaxe, tone: "gold",
            hint: `${vv.kpi.total_trips ? pct(ore / vv.kpi.total_trips) : "—"} of all trips${oreMaterials.length ? ` · incl. ${oreMaterials.join(", ")}` : ""}` },
          { label: "OB / waste trips", value: n0(ob), icon: Mountain, tone: "slate",
            hint: `${vv.kpi.total_trips ? pct(ob / vv.kpi.total_trips) : "—"} of trips · stripping` },
          { label: "Weather-neutral rate", value: n1(vv.kpi.mine_rate), icon: Gauge, tone: "indigo",
            hint: "mine average trips per evaluated hour" },
          { label: "Rain hours lost", value: `${vv.kpi.rain_hours} h`, icon: CloudRain, tone: "sky",
            hint: `${vv.kpi.hours ? pct(vv.kpi.rain_hours / vv.kpi.hours) : "—"} of ${vv.kpi.hours} h · ≈${n0(vv.kpi.rain_trips_lost)} trips · ${vv.kpi.wet_hours} wet-ground h` },
          { label: "Controllable idle hours", value: `${vv.kpi.idle_hours} h`, icon: Timer, tone: "rose",
            hint: "zero-trip hours not due to weather" },
        ]} />

        <div className="grid xl:grid-cols-[1.4fr_1fr_1fr] gap-4">
          <DayChart d={d!} v={vv} />
          <ShiftPanel d={d!} v={vv} />
          <HourProfile d={d!} v={vv} />
        </div>

        {oreChoices.map((o) => oreWrap(o,
          <FinancialLoss key={o ? "ore" : "all"} d={d!} v={vv} oreOnly={o} setOreOnly={setOreOnly} tipper={tipper} setTipper={setTipper} exporting={exporting} />,
        ))}

        <div className="grid 2xl:grid-cols-[1.7fr_1fr] gap-4">
          <KamScorecard d={d!} v={vv} mode={m} />
          <Insights v={vv} />
        </div>

        <Heatmap d={d!} v={vv} mode={m} />

        <div className="grid xl:grid-cols-2 gap-4">
          {/* The extra column wrapper only in the file, where both ore variants
              share the cell; on the page the panel stays a direct grid item. */}
          {exporting ? (
            <div className="space-y-4">
              {oreChoices.map((o) => oreWrap(o,
                <LossCauses key={o ? "ore" : "all"} d={d!} v={vv} mode={m} oreShare={o ? (d!.costing.ore_share ?? 0) : 1} />,
              ))}
            </div>
          ) : (
            <LossCauses d={d!} v={vv} mode={m} oreShare={oreOnly ? (d!.costing.ore_share ?? 0) : 1} />
          )}
          <KamConsistency d={d!} v={vv} />
        </div>
      </>
    );
  };

  return (
    // The id is what the export points at: this section, none of the chrome.
    <div id="hourly-mis-section" className="space-y-4">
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
            {/* Same button, colours and three states as OEE Analysis. Left out
                of its own file (data-export-hide); disabled while there is
                nothing filed or a period is still loading. */}
            <button
              type="button"
              onClick={handleHtml}
              disabled={!canExport}
              data-export-hide
              title={d.has_data ? "Download this page as a self-contained HTML file" : "Nothing filed for this period to export"}
              className={`
                flex items-center gap-[6px] px-3 py-1.5 rounded
                font-condensed text-[11px] font-bold tracking-[.08em] uppercase
                transition-all duration-150
                ${htmlDone
                  ? "bg-[#e8f5e9] text-[#2e7d32] border border-[#a5d6a7]"
                  : !canExport
                    ? `bg-[#f5f7fb] text-[#8899bb] border border-[#d0d9e8] ${busy || q.isFetching ? "cursor-wait" : "cursor-not-allowed"}`
                    : "bg-[#2e7d32] text-white border border-[#2e7d32] hover:bg-[#388e3c] hover:border-[#388e3c] active:scale-95"
                }
              `}
            >
              {htmlDone
                ? <><Check size={12} className="shrink-0" /><span>Downloaded</span></>
                : busy
                  ? <><span className="w-3 h-3 border border-[#b0bdd4] border-t-[#6b7ea8] rounded-full animate-spin shrink-0" /><span>Preparing…</span></>
                  : <><Download size={12} className="shrink-0" /><span>Export to HTML</span></>
              }
            </button>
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
                  className={`px-3 py-1.5 ${mode === m.id ? "bg-navy text-white" : "bg-bg-base text-txt-secondary hover:bg-bg-light"}`}
                  data-hm-set={`mode=${m.id}`} data-hm-base="px-3 py-1.5"
                  data-hm-on="bg-navy text-white" data-hm-off="bg-bg-base text-txt-secondary hover:bg-bg-light">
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
          {exporting
            ? MODES.map((m) => d.views[m.id] && (
                <div key={m.id} data-hm-when={`mode=${m.id}`} className="space-y-4">
                  {renderView(m.id, d.views[m.id])}
                </div>
              ))
            : renderView(mode, v)}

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

          {/* The file's own switch — see SWITCH_SCRIPT. Rendered only while
              the export is being captured; inert on the page. */}
          {exporting && (
            <div hidden data-hm-state={`mode=${mode};ore=${oreOnly ? 1 : 0}`}
              dangerouslySetInnerHTML={{ __html: `<script>${SWITCH_SCRIPT}</script>` }} />
          )}
        </>
      )}
    </div>
  );
}
