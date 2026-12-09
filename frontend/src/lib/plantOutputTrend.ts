/**
 * The Plant Output Quality Trend, as pure functions.
 *
 * ── WHY THIS IS NOT INSIDE THE COMPONENT ────────────────────────────────────
 * The HTML export is not a photograph of this chart, it is a working copy of
 * it: the reader changes plant, furnace and analysis in the saved file and the
 * chart redraws. That means the filtering and the ECharts option have to exist
 * TWICE — once under React on the page, once under plain JavaScript inside the
 * file — and two copies of an aggregation is how the screen and the report
 * come to disagree about an assay.
 *
 * So they are written once, here, and the export serialises these very
 * functions with Function.prototype.toString(). The file therefore runs the
 * same arithmetic the page ran, because it is literally the same source text.
 *
 * ── THE RULE THAT MAKES THAT WORK: EVERY FUNCTION IS SELF-CONTAINED ─────────
 * toString() returns a function's own source and NOTHING it closes over. A
 * reference here to an import, or even to a const declared in this module,
 * survives serialisation as a name that does not exist in the export and the
 * chart dies with a ReferenceError the moment somebody clicks a chip.
 *
 * So the two builders below take every value they need as an argument and
 * declare every helper they use inside their own body — including the small
 * ones (day labels, Indian digit grouping) that would otherwise be obvious
 * candidates to share. The duplication is the point; it is what keeps the
 * functions portable. Minification is fine: a self-contained function minifies
 * to self-contained source.
 *
 * Anything added here must obey the same rule. There is a test of it in
 * `assertPortable` at the foot of this file.
 */

/** Which analysis, and how it is written. Cr first: it is the figure that gets
 *  argued about, and the only one measured on nearly every furnace-day.
 *  Plain data, so it crosses into the export as JSON rather than as source. */
export const PLANT_OUTPUT_PARAMS = [
  { key: "cr", title: "Cr%", dp: 2 },
  { key: "si", title: "Si%", dp: 2 },
  { key: "c", title: "C%", dp: 2 },
  { key: "p", title: "P%", dp: 4 },
  { key: "s", title: "S%", dp: 4 },
] as const;

export type PlantOutputParamKey = (typeof PLANT_OUTPUT_PARAMS)[number]["key"];
export type PlantOutputParam = { key: string; title: string; dp: number };

export const PLANT_BAL = "1100";
export const PLANT_SUK = "1110";
export const PLANT_ALL = "ALL";

/* WARM BARS, COOL LINE. The bars were a pale blue-grey, which is the same
   family as the page's steel and navy and sat too close to the teal line —
   two cool tones competing at similar lightness. A warm sand is the opposite
   side of the wheel from the teal, so the line separates from the tonnage at
   a glance, and it stays light enough to read as background rather than as a
   second subject. */
export const PLANT_OUTPUT_PALETTE = {
  bar: "#f0dcb4",
  barHi: "#e3c88e", // hover only
  line: "#15a0a0", // the same teal the plant's assay carries elsewhere
};

export interface PlantOutputRow {
  date: string;
  plant: string;
  plant_label: string;
  furnace: string;
  yield_t: number;
  taps: number;
  cr: number | null;
  si: number | null;
  c: number | null;
  p: number | null;
  s: number | null;
}
export interface PlantOutputPlant {
  key: string;
  label: string;
}
export interface PlantOutputResp {
  from: string;
  to: string;
  plants: PlantOutputPlant[];
  rows: PlantOutputRow[];
}

export interface PlantOutputModel {
  /** Furnace chips to offer, grouped by plant, in the order they are drawn. */
  groups: Array<{ plant: string; label: string; furnaces: string[] }>;
  /** Every selectable key, "plant:furnace". */
  available: string[];
  /** The selection with anything the current location cannot offer removed. */
  sel: string[];
  days: string[];
  yieldT: number[];
  value: Array<number | null>;
  periodAvg: number | null;
  periodYield: number;
  coveredPct: number;
}

/**
 * Filter the rows to the current selection and aggregate them by day.
 *
 * SELF-CONTAINED — see the module header. Takes the plant list rather than
 * reading it from a response, and the plant codes rather than the consts above.
 */
export function buildPlantOutputModel(
  rows: PlantOutputRow[],
  plants: PlantOutputPlant[],
  loc: string,
  picked: string[],
  paramKey: string,
  codes: { bal: string; suk: string; all: string },
): PlantOutputModel {
  /* WHICH FURNACES THE CHOSEN PLANT ACTUALLY HAS, read from the data rather
     than hardcoded — a sixth furnace at Balasore would appear here the day it
     starts confirming, and a furnace that never ran in this window does not
     offer an option that draws an empty chart. */
  const wanted = loc === codes.all ? [codes.bal, codes.suk] : [loc];
  const groups = wanted
    .map((k) => {
      const found = plants.filter((x) => x.key === k)[0];
      const furnaces: string[] = [];
      for (const r of rows) {
        if (r.plant === k && furnaces.indexOf(r.furnace) === -1) {
          furnaces.push(r.furnace);
        }
      }
      furnaces.sort();
      return { plant: k, label: found ? found.label : k, furnaces };
    })
    .filter((g) => g.furnaces.length > 0);

  const available: string[] = [];
  for (const g of groups) {
    for (const f of g.furnaces) available.push(g.plant + ":" + f);
  }

  /* Changing plant can strand a selection on a furnace that plant does not
     have, which would otherwise silently draw an empty chart. Pruned on read
     rather than in an effect, so the chart and the chips never disagree about
     what is selected even for one render. */
  const sel = picked.filter((k) => available.indexOf(k) !== -1);

  let filtered = rows;
  if (loc !== codes.all) filtered = filtered.filter((r) => r.plant === loc);
  /* Nothing picked means every furnace of the chosen location, not none. */
  if (sel.length) {
    filtered = filtered.filter(
      (r) => sel.indexOf(r.plant + ":" + r.furnace) !== -1,
    );
  }

  const days: string[] = [];
  for (const r of filtered) if (days.indexOf(r.date) === -1) days.push(r.date);
  days.sort();

  const yieldT: number[] = [];
  const value: Array<number | null> = [];
  let covered = 0;
  let total = 0;
  for (const d of days) {
    const g = filtered.filter((r) => r.date === d);
    /* EVERY tonne the selection produced — assayed or not. Dropping the
       unassayed rows here would under-report production, which is the one
       figure on this chart that is complete. */
    let y = 0;
    for (const r of g) y += r.yield_t;
    yieldT.push(Math.round(y * 100) / 100);
    total += y;
    let num = 0;
    let den = 0;
    for (const r of g) {
      const v = (r as unknown as Record<string, number | null>)[paramKey];
      if (v != null && r.yield_t > 0) {
        num += v * r.yield_t;
        den += r.yield_t;
      }
    }
    covered += den;
    value.push(den ? num / den : null);
  }

  /* The period average is taken on the totals, never as a mean of the daily
     means: a 40 t day would otherwise weigh the same as a 335 t one. */
  let pnum = 0;
  let pden = 0;
  for (const r of filtered) {
    const v = (r as unknown as Record<string, number | null>)[paramKey];
    if (v != null && r.yield_t > 0) {
      pnum += v * r.yield_t;
      pden += r.yield_t;
    }
  }

  return {
    groups,
    available,
    sel,
    days,
    yieldT,
    value,
    periodAvg: pden ? pnum / pden : null,
    periodYield: Math.round(total * 100) / 100,
    coveredPct: total ? (covered / total) * 100 : 0,
  };
}

/**
 * The ECharts option for a model.
 *
 * SELF-CONTAINED — see the module header. The day label and the Indian digit
 * grouping are declared inside rather than imported, because the tooltip
 * formatter is itself serialised into the export and would otherwise reach for
 * a `formatIndian` that does not exist there.
 */
export function buildPlantOutputOption(
  model: PlantOutputModel,
  param: PlantOutputParam,
  palette: { bar: string; barHi: string; line: string },
): Record<string, unknown> {
  const dayLabel = (iso: string): string => {
    const d = new Date(iso + "T00:00:00");
    return (
      String(d.getDate()).padStart(2, "0") +
      " " +
      d.toLocaleString("en-GB", { month: "short" })
    );
  };
  const indian = (n: number, dp: number): string =>
    n.toLocaleString("en-IN", {
      minimumFractionDigits: dp,
      maximumFractionDigits: dp,
    });

  const present: number[] = [];
  for (const v of model.value) if (v != null) present.push(v);
  const lo = present.length ? Math.min.apply(null, present) : 0;
  const hi = present.length ? Math.max.apply(null, present) : 1;
  const pad = Math.max((hi - lo) * 0.2, param.dp === 4 ? 0.002 : 0.5);

  return {
    backgroundColor: "transparent",
    grid: { top: 34, right: 8, bottom: 52, left: 8, containLabel: true },
    legend: {
      top: 0,
      left: 0,
      itemWidth: 12,
      itemHeight: 12,
      itemGap: 18,
      textStyle: {
        fontSize: 11,
        color: "#4a5a76",
        fontFamily: "IBM Plex Sans",
      },
      data: ["Yield (t)", param.title],
    },
    tooltip: {
      trigger: "axis",
      backgroundColor: "#0f1c35",
      borderColor: "#2c4a7c",
      borderWidth: 1,
      padding: [8, 12],
      textStyle: { color: "#e8eef8", fontSize: 12, fontFamily: "IBM Plex Sans" },
      formatter(
        ps: Array<{
          axisValue: string;
          seriesName: string;
          value: number | null;
          color: string;
        }>,
      ) {
        const head =
          '<div style="font-weight:700;margin-bottom:4px;color:#c8d8f0">' +
          (ps[0] ? ps[0].axisValue : "") +
          "</div>";
        return (
          head +
          ps
            .map((x) => {
              const v =
                x.value == null
                  ? "not assayed"
                  : x.seriesName === "Yield (t)"
                    ? indian(Number(x.value), 2) + " t"
                    : Number(x.value).toFixed(param.dp) + "%";
              return (
                "<div style=\"font-family:'IBM Plex Mono'\">" +
                '<span style="display:inline-block;width:8px;height:8px;' +
                "border-radius:50%;background:" +
                x.color +
                ';margin-right:6px"></span>' +
                x.seriesName +
                ": " +
                v +
                "</div>"
              );
            })
            .join("")
        );
      },
    },
    xAxis: {
      type: "category",
      data: model.days.map(dayLabel),
      axisLabel: {
        fontSize: 10,
        color: "#8899bb",
        rotate: 45,
        fontFamily: "IBM Plex Mono",
      },
      axisLine: { lineStyle: { color: "#d0d9e8" } },
      axisTick: { show: false },
    },
    /* NO AXIS NAMES. They would read "Yield (t)" and "Cr%" — the same two
       strings the legend already carries, and an axis name sits in the same
       top corner the legend does, so the two print on top of each other. The
       legend keeps them, since it also carries the colour that says which
       series belongs to which side. */
    yAxis: [
      {
        type: "value",
        axisLabel: {
          fontSize: 10,
          color: "#8899bb",
          fontFamily: "IBM Plex Mono",
        },
        splitLine: { lineStyle: { color: "#eef2f8" } },
      },
      {
        type: "value",
        min: Number((lo - pad).toFixed(4)),
        max: Number((hi + pad).toFixed(4)),
        axisLabel: {
          fontSize: 10,
          color: "#15a0a0",
          fontFamily: "IBM Plex Mono",
          formatter: (v: number) => v.toFixed(param.dp === 4 ? 3 : 1),
        },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: "Yield (t)",
        type: "bar",
        yAxisIndex: 0,
        data: model.yieldT,
        barMaxWidth: 22,
        itemStyle: { color: palette.bar, borderRadius: [2, 2, 0, 0] },
        emphasis: { itemStyle: { color: palette.barHi } },
      },
      /* A GAP IS A GAP. connectNulls would draw a straight run between two real
         readings and invite somebody to read a trend off pure interpolation. */
      {
        name: param.title,
        type: "line",
        yAxisIndex: 1,
        data: model.value,
        connectNulls: false,
        symbol: "circle",
        symbolSize: 6,
        z: 3,
        lineStyle: { width: 2, color: palette.line },
        itemStyle: { color: palette.line },
      },
    ],
  };
}

/**
 * Proves the two builders still survive being torn out of this module.
 *
 * ── WHY A SMOKE TEST AND NOT A GREP ─────────────────────────────────────────
 * The first version of this checked the serialised source for a list of known
 * module-scope names. That catches the mistake a person makes while editing
 * this file, and nothing else — and the mistake this really has to catch is
 * the one a BUILD makes. These functions are minified before anybody exports
 * anything, and it is the minified text that goes into the file. A minifier
 * that hoisted a shared literal, or a future bundler transform that rewrote a
 * helper into a module-scope reference, would produce source that is perfectly
 * valid in the app and throws ReferenceError the moment a reader clicks a chip
 * in the saved report — where nobody is watching a console.
 *
 * So the check reconstructs both functions FROM THEIR OWN SERIALISED TEXT, in
 * a scope that has none of this module in it, runs them over a fixture, and
 * compares the answer to the real ones. That is the same journey the export
 * makes, taken before the file is written rather than after it is emailed.
 *
 * Throws on failure. The export catches it and falls back to the static image.
 */
export function assertPlantOutputPortable(): void {
  // A strict Content-Security-Policy can forbid `new Function`. That is not a
  // portability failure, so the test is skipped rather than failed — but the
  // export still ships, because the FILE has no such policy and the same text
  // will run there.
  let canCompile = true;
  try {
    canCompile = new Function("return 1")() === 1;
  } catch {
    canCompile = false;
  }
  if (!canCompile) return;

  const rebuild = <T>(fn: T): T => {
    const src = (fn as unknown as { toString(): string }).toString();
    // No arguments and no closure: the only things in scope are the globals
    // the export file will also have.
    return new Function("return (" + src + ")")() as T;
  };

  const rows: PlantOutputRow[] = [
    { date: "2026-12-01", plant: "1100", plant_label: "Balasore",
      furnace: "F1", yield_t: 100, taps: 2,
      cr: 52, si: 3, c: 7, p: 0.03, s: 0.02 },
    { date: "2026-12-01", plant: "1100", plant_label: "Balasore",
      furnace: "F2", yield_t: 50, taps: 1,
      cr: 54, si: null, c: null, p: null, s: null },
    { date: "2026-12-02", plant: "1110", plant_label: "Sukinda",
      furnace: "F1", yield_t: 40, taps: 1,
      cr: null, si: null, c: null, p: null, s: null },
  ];
  const plants: PlantOutputPlant[] = [
    { key: "1100", label: "Balasore" },
    { key: "1110", label: "Sukinda" },
  ];
  const codes = { bal: "1100", suk: "1110", all: "ALL" };
  const param = { key: "cr", title: "Cr%", dp: 2 };

  let copyModel: typeof buildPlantOutputModel;
  let copyOption: typeof buildPlantOutputOption;
  try {
    copyModel = rebuild(buildPlantOutputModel);
    copyOption = rebuild(buildPlantOutputOption);
  } catch (e) {
    throw new Error(
      "plantOutputTrend: a builder could not be rebuilt from its own source — " +
        String(e),
    );
  }

  const want = buildPlantOutputModel(rows, plants, "ALL", [], "cr", codes);
  let got: PlantOutputModel;
  try {
    got = copyModel(rows, plants, "ALL", [], "cr", codes);
  } catch (e) {
    throw new Error(
      "plantOutputTrend: buildPlantOutputModel is not self-contained; it fails " +
        "outside this module (" + String(e) + "). Take what it needs as an " +
        "argument — see the module header.",
    );
  }
  if (JSON.stringify(got) !== JSON.stringify(want)) {
    throw new Error(
      "plantOutputTrend: the serialised buildPlantOutputModel computes a " +
        "different answer from the live one. The export would disagree with " +
        "the screen.",
    );
  }

  try {
    // The option carries functions (the tooltip formatter, the axis
    // formatter), so it cannot be compared by value — that it builds at all,
    // and that the formatter runs, is what matters.
    const opt = copyOption(got, param, { bar: "#000", barHi: "#111", line: "#222" }) as {
      tooltip: { formatter: (p: unknown[]) => string };
    };
    opt.tooltip.formatter([
      { axisValue: "01 Dec", seriesName: "Yield (t)", value: 150, color: "#000" },
      { axisValue: "01 Dec", seriesName: "Cr%", value: 52.67, color: "#222" },
    ]);
  } catch (e) {
    throw new Error(
      "plantOutputTrend: buildPlantOutputOption is not self-contained; it " +
        "fails outside this module (" + String(e) + "). Declare its helpers " +
        "inside its own body — see the module header.",
    );
  }
}
