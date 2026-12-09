"use client";
/**
 * Production against quality, furnace by furnace — tonnes made and how they assayed.
 *
 * BARS FOR TONNES, A LINE FOR THE ASSAY, ON TWO AXES. Production is a sum and
 * quality is a weighted mean; they are different kinds of quantity and their
 * ranges are unrelated — tonnes in the hundreds against Cr% in a 47–54 band. On
 * one axis the assay flattens into a straight line at the bottom. As two lines
 * on two axes, a reader is invited to compare the shapes as though they shared
 * a scale. Bars read as "how much" and a line reads as "what level", which is
 * the distinction being drawn.
 *
 * WHY BOTH IN ONE CHART AT ALL: a dip to 47% on a 335 t day and the same dip on
 * a 40 t day are not the same event, and nobody can tell which they are looking
 * at from a quality line alone.
 *
 * THE SAME REQUEST THE MIS PLANT OUTPUT TABLE MAKES, under the same query key,
 * so whichever is on screen first pays for it and the other reads the cache.
 * Deriving these averages from a second endpoint is how two screens come to
 * disagree about one assay.
 *
 * WEIGHTED BY YIELD, exactly as the table's footer is:
 *
 *     avg = Σ(yield × value) / Σ(yield), over rows that carry a value
 *
 * Verified against the mine's own worked example for 31.10.2026 — Balasore
 * F1–F5, 335.00 t, Cr 52.43037582% — which this reproduces to eight decimals.
 *
 * THE FURNACE LIST FOLLOWS THE PLANT, because both plants have a furnace coded
 * F1 in SAP and there is no F6 anywhere in it. A flat F1–F6 list would offer
 * one entry meaning two different furnaces; picking the plant first removes the
 * ambiguity and keeps every name matching SAP.
 *
 * SUKINDA PRODUCES BUT IS NOT PLOTTED FOR QUALITY. It files its composite as the
 * literal identity 'COMPOSITE METAL' with no date in it, and has 29 chromium
 * readings against 601 production days — nothing at all between May and August.
 * Its tonnage is in the bars; the line covers assayed tonnage only, and the
 * coverage figure under the chart says what share that is. An average over part
 * of the output is a different claim from one over all of it.
 *
 * ── THE ARITHMETIC IS NOT IN THIS FILE ──────────────────────────────────────
 * The filtering and the ECharts option live in lib/plantOutputTrend.ts, because
 * the HTML export runs them too — the saved file is a working copy of this
 * chart, not a picture of it. See that module's header. This component holds
 * the React state, the markup, and the `data-export-role` tags the export's
 * runtime binds its event handlers to.
 */
import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { useQuery } from "@tanstack/react-query";
import { Factory } from "lucide-react";
import api from "@/lib/api";
import { formatIndian } from "@/lib/utils";
import { registerLiveRegion, clearLiveRegion } from "@/lib/exportLive";
import {
  PLANT_OUTPUT_PARAMS,
  PLANT_OUTPUT_PALETTE,
  PLANT_ALL,
  PLANT_BAL,
  PLANT_SUK,
  buildPlantOutputModel,
  buildPlantOutputOption,
  type PlantOutputParamKey,
  type PlantOutputResp,
} from "@/lib/plantOutputTrend";

const ReactECharts = dynamic(() => import("echarts-for-react"), { ssr: false });

/** The id the export's runtime finds this section by. */
export const PLANT_OUTPUT_LIVE_ID = "plant-output-trend";

const CODES = { bal: PLANT_BAL, suk: PLANT_SUK, all: PLANT_ALL };

const SEL_CLS =
  "text-[11px] border border-border rounded px-2 py-1 bg-white " +
  "text-txt-primary focus:outline-none focus:border-steel";

/** On and off have to be told apart at a glance, not by a tick in a list. */
const CHIP_ON =
  "text-[11px] px-2 py-1 rounded border transition-colors " +
  "border-steel bg-[#eef3fb] text-navy font-bold";
const CHIP_OFF =
  "text-[11px] px-2 py-1 rounded border transition-colors " +
  "border-border bg-white text-txt-secondary hover:bg-bg-light";
const PARAM_ON =
  "text-[11px] px-2 py-1 rounded border transition-colors " +
  "border-[#15a0a0] bg-[#e6f6f6] text-[#0f7272] font-bold";
const PARAM_OFF =
  "text-[11px] px-2 py-1 rounded border transition-colors " +
  "border-border bg-white text-txt-secondary hover:bg-bg-light";

export default function PlantOutputTrendChart({
  from,
  to,
}: {
  /** The report's own window, so this agrees with the tables above it. */
  from?: string;
  to?: string;
}) {
  const [loc, setLoc] = useState<string>(PLANT_ALL);
  /* A LIST, NOT ONE CHOICE. The question asked of this chart is usually about
     a few furnaces together — F1 and F2 against the rest — so the selection is
     a set. Empty means every furnace the location has, which is also what the
     chart opens on. Keyed "plant:furnace" because both plants have an F1. */
  const [picked, setPicked] = useState<string[]>([]);
  const [param, setParam] = useState<PlantOutputParamKey>("cr");

  const { data, isLoading } = useQuery<PlantOutputResp>({
    // Identical to the MIS Plant Output table's key, deliberately.
    queryKey: ["plant-output", from, to],
    queryFn: async () =>
      (
        await api.get("/plant-output", {
          params: { from_date: from, to_date: to },
        })
      ).data,
    staleTime: 5 * 60 * 1000,
    enabled: Boolean(from && to),
  });

  const rows = useMemo(() => data?.rows ?? [], [data]);
  const plants = useMemo(() => data?.plants ?? [], [data]);

  const model = useMemo(
    () => buildPlantOutputModel(rows, plants, loc, picked, param, CODES),
    [rows, plants, loc, picked, param],
  );

  const p = PLANT_OUTPUT_PARAMS.find((x) => x.key === param)!;

  const option = useMemo(
    () => buildPlantOutputOption(model, p, PLANT_OUTPUT_PALETTE),
    [model, p],
  );

  /* ── WHAT THE EXPORT TAKES AWAY ───────────────────────────────────────────
     The rows, the plant list and the state this chart opened on. The export
     writes them into the file beside the two builder functions, so the saved
     copy filters the same rows with the same arithmetic. Registered only once
     the data has landed: a region registered empty would export a chart with
     nothing to draw. */
  useEffect(() => {
    if (!data) return;
    registerLiveRegion({
      id: PLANT_OUTPUT_LIVE_ID,
      runtime: "plant-output-trend",
      payload: {
        rows,
        plants,
        codes: CODES,
        params: PLANT_OUTPUT_PARAMS,
        palette: PLANT_OUTPUT_PALETTE,
        /* The state the reader is handed, which is the state the exporter was
           looking at — not the component's defaults. Somebody who filters to
           F3 and exports means to send F3. */
        initial: { loc, picked, param },
        classes: {
          chipOn: CHIP_ON,
          chipOff: CHIP_OFF,
          paramOn: PARAM_ON,
          paramOff: PARAM_OFF,
        },
      },
    });
    return () => clearLiveRegion(PLANT_OUTPUT_LIVE_ID);
  }, [data, rows, plants, loc, picked, param]);

  const toggle = (k: string) =>
    setPicked((cur) => {
      const now = cur.filter((x) => model.available.includes(x));
      return now.includes(k) ? now.filter((x) => x !== k) : [...now, k];
    });

  const sel = model.sel;

  return (
    <section className="space-y-2.5" data-export-live={PLANT_OUTPUT_LIVE_ID}>
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-steel">
          <Factory size={14} />
        </span>
        <h3
          className="font-condensed font-bold text-[13px] text-navy
                       tracking-widest uppercase"
        >
          Plant Output Quality Trend
        </h3>
      </div>

      <div className="bg-white rounded-lg border border-border shadow-sm p-4">
        <div className="flex items-center gap-2 flex-wrap mb-3">
          <label
            className="text-[10px] font-condensed font-bold tracking-widest
                            uppercase text-txt-secondary"
          >
            Location
          </label>
          <select
            className={SEL_CLS}
            value={loc}
            data-export-role="loc"
            onChange={(e) => setLoc(e.target.value)}
          >
            <option value={PLANT_ALL}>Both plants</option>
            <option value={PLANT_BAL}>Balasore</option>
            <option value={PLANT_SUK}>Sukinda</option>
          </select>

          {/* FURNACES ARE CHIPS, NOT A DROPDOWN. Any combination is valid —
              F1 and F2 against the rest is the usual question — and a list
              where each item is visibly on or off says what is selected
              without being opened. There are at most six. */}
          <label
            className="text-[10px] font-condensed font-bold tracking-widest
                            uppercase text-txt-secondary ml-2"
          >
            Furnace
          </label>
          <button
            type="button"
            onClick={() => setPicked([])}
            data-export-role="furnace-all"
            className={!sel.length ? CHIP_ON : CHIP_OFF}
          >
            All
          </button>
          {/* The chip row is rebuilt wholesale by the export runtime when the
              location changes, so it is wrapped in one addressable node. */}
          <span
            className="contents"
            data-export-role="furnace-groups"
          >
            {model.groups.map((g) => (
              <span key={g.plant} className="flex items-center gap-1">
                {/* Named only when both plants are in play, because then "F1"
                  alone would not say whose. */}
                {model.groups.length > 1 && (
                  <span className="text-[10px] text-txt-light ml-1">
                    {g.label}
                  </span>
                )}
                {g.furnaces.map((f) => {
                  const k = `${g.plant}:${f}`;
                  return (
                    <button
                      key={k}
                      type="button"
                      onClick={() => toggle(k)}
                      data-export-role="furnace"
                      data-export-key={k}
                      className={sel.includes(k) ? CHIP_ON : CHIP_OFF}
                    >
                      {f}
                    </button>
                  );
                })}
              </span>
            ))}
          </span>

          {/* The analysis is a switch, not five lines: P and S sit near 0.03
              while Cr sits near 52, so drawn together the low ones collapse
              onto the axis. */}
          <div className="ml-auto flex items-center gap-1">
            {PLANT_OUTPUT_PARAMS.map((x) => (
              <button
                key={x.key}
                type="button"
                onClick={() => setParam(x.key)}
                data-export-role="param"
                data-export-key={x.key}
                className={x.key === param ? PARAM_ON : PARAM_OFF}
              >
                {x.title}
              </button>
            ))}
          </div>
        </div>

        {/* ABOVE THE CHART, NOT UNDER IT. Somebody who selects Sukinda and
            finds no line needs to know why BEFORE they read the picture —
            a caveat printed below the figure is reached only by a reader who
            already drew their own conclusion from it. */}
        <div data-export-role="note">
          {(loc === PLANT_SUK || loc === PLANT_ALL) && !isLoading && data && (
            <p className="mb-3 text-[10px] text-txt-light leading-relaxed">
              <span className="font-semibold">
                Sukinda files no regular composite analysis
              </span>
              {loc === PLANT_SUK ? (
                <>
                  {" "}
                  — its tonnage is shown, but there is no chemistry to plot, so
                  no {p.title} line appears.
                </>
              ) : (
                <>
                  {" "}
                  — its tonnage is in the bars, but it contributes no chemistry,
                  so the {p.title} line covers Balasore&apos;s output only.
                </>
              )}
            </p>
          )}
        </div>

        {isLoading || !data ? (
          <div className="h-[300px] bg-bg-section animate-pulse rounded" />
        ) : (
          /* The chart node is addressable so the export can hand it to its own
             ECharts instance instead of a PNG. The empty-selection message
             lives inside it for the same reason — the runtime swaps between
             the two as the reader filters, exactly as React does here. */
          <div data-export-role="chart" style={{ height: 300, width: "100%" }}>
            {model.days.length === 0 ? (
              <div
                className="h-[300px] flex items-center justify-center
                              text-[12px] text-txt-light"
              >
                No production for this selection in the period.
              </div>
            ) : (
              /* Canvas, said out loud — see QualityTrendCharts: the HTML export
                 both waits on and photographs the canvas, and fails silently
                 against an SVG renderer. */
              <ReactECharts
                option={option}
                style={{ height: 300, width: "100%" }}
                opts={{ renderer: "canvas" }}
                notMerge
              />
            )}
          </div>
        )}

        {/* WHAT THE AVERAGE COVERS, under the figure rather than in a footnote
            somewhere else: a reader who takes the number and leaves still sees
            it. The same disclosure the table's footer carries. */}
        <div data-export-role="footer">
          {!isLoading && data && model.days.length > 0 && (
            <div
              className="mt-2 pt-2 border-t border-border-light flex flex-wrap
                            items-center gap-x-4 gap-y-1 text-[10px] text-txt-light"
            >
              <span className="tabular-nums">
                Period yield{" "}
                <span className="font-bold text-txt-secondary">
                  {formatIndian(model.periodYield, 2)} t
                </span>
              </span>
              <span className="tabular-nums">
                Weighted {p.title}{" "}
                <span className="font-bold text-[#0f7272]">
                  {model.periodAvg == null
                    ? "—"
                    : model.periodAvg.toFixed(p.dp)}
                </span>
              </span>
              <span className="tabular-nums">
                assayed share of tonnage {model.coveredPct.toFixed(1)}%
              </span>
              <span className="ml-auto">
                Averages weighted by yield · analysis is the day&apos;s
                composite sample
              </span>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
