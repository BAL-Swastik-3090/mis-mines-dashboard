import { listLiveRegions } from "@/lib/exportLive";
import {
  assertPlantOutputPortable,
  buildPlantOutputModel,
  buildPlantOutputOption,
} from "@/lib/plantOutputTrend";

export interface DownloadDashboardOptions {
  /** Human-readable date range, e.g. "1 Jun 2026 – 29 Jun 2026" */
  dateRange: string;
  /** Short period tag, e.g. "MTD" | "YTD" | "TODAY" */
  periodLabel: string;
  /**
   * What to export. Omitted, it takes the whole page, which is what the MIS
   * tab bar has always done. A selector lets a page export one section — the
   * same snapshot machinery, a smaller root.
   */
  rootSelector?: string;
  /** Names the export in the banner and the filename. */
  title?: string;
  /** Filename stem; the date is appended. Defaults from the title. */
  fileStem?: string;
}

/**
 * THE EXPORT IS A PHOTOGRAPH, SO THE LAYOUT MUST BE DEVELOPED HERE.
 *
 * The file used to carry the page's responsive CSS through unchanged, which
 * meant every `sm:` `lg:` `xl:` `2xl:` rule was re-evaluated against whatever
 * window the reader happened to open it in. On the dashboard the KPI strip is
 * `grid-cols-1 sm:2 lg:3 xl:4 2xl:5` and the content sits beside a 200px
 * sidebar; in the file there is no sidebar and the window is usually smaller,
 * so a five-column strip arrived as three, two-column chart rows arrived
 * stacked, and table headings that fit on one line wrapped onto two. The data
 * was right and the report did not look like the screen it came from.
 *
 * So the media queries are resolved at capture time rather than carried: a
 * query that matches right now has its rules emitted unconditionally, one that
 * does not is dropped. Nothing in the file can then respond to the reader's
 * window. The wrapper is pinned to the width the content actually had, and the
 * page scrolls horizontally on a smaller screen instead of reflowing.
 *
 * `@media print` is the one exception, kept as written — it describes paper,
 * not the viewport, and someone printing the export should still get it.
 */
function flatten(rules: CSSRuleList): string {
  let out = "";
  for (const rule of Array.from(rules)) {
    // The font @import is already at the top, and an @import after any other
    // rule is invalid CSS. Matched on the rule TYPE rather than on the text:
    // a media block's cssText contains every rule inside it, so a substring
    // test would throw away a whole block because one rule inside it happened
    // to mention the font host.
    if (typeof CSSImportRule !== "undefined" && rule instanceof CSSImportRule) continue;

    if (typeof CSSMediaRule !== "undefined" && rule instanceof CSSMediaRule) {
      const q = rule.media.mediaText;
      if (q.includes("print")) { out += rule.cssText + "\n"; continue; }
      // Matches now → emit its contents with the condition stripped off.
      // Does not → drop it; it must never come back in the reader's browser.
      try {
        if (window.matchMedia(q).matches) out += flatten(rule.cssRules);
      } catch {
        // An unparseable query is kept as it was rather than guessed at.
        out += rule.cssText + "\n";
      }
      continue;
    }

    if (typeof CSSSupportsRule !== "undefined" && rule instanceof CSSSupportsRule) {
      try {
        if (CSS.supports(rule.conditionText)) out += flatten(rule.cssRules);
      } catch {
        out += rule.cssText + "\n";
      }
      continue;
    }

    // Everything else verbatim — @font-face, @keyframes and plain rules all
    // mean the same thing in the file as they do on the page.
    out += rule.cssText + "\n";
  }
  return out;
}

/**
 * Exports the current MIS Dashboard DOM as a fully self-contained .html file.
 * - Inlines all page CSS (Tailwind + globals), resolved to this viewport
 * - Snapshots <canvas> elements as PNG data-URLs
 * - Adds a branded export header with date range
 */
/**
 * WAIT UNTIL THE CHARTS HAVE STOPPED MOVING.
 *
 * ── THE BUG THIS EXISTS TO FIX ──────────────────────────────────────────────
 * ECharts re-lays-out an axis the instant its data changes, and then ANIMATES
 * the series from where the points used to be to where they now belong, over
 * about a second. Capture the canvas during that second and the two halves of
 * the picture disagree: the axis is already showing 02–03 Nov while the marks
 * are still bunched where 01–09 Oct used to sit, with no line drawn between
 * them yet. That is exactly what the Executive Summary export produced — a
 * full-width axis with the data squeezed into the left third.
 *
 * It was intermittent, which is what made it look like a layout fault. A
 * chart that had been sitting settled on screen before the click exported
 * perfectly; one whose data had just arrived did not. And withExportMode
 * makes the bad case the NORMAL case: it deliberately waits for the queries
 * to finish and then captures two frames later, which lands precisely at the
 * start of the animation it just triggered.
 *
 * ── WHY IT WATCHES PIXELS RATHER THAN ASKING ECHARTS ────────────────────────
 * This module knows nothing about charting libraries and should not start:
 * three export buttons use it, and the dashboard draws with ECharts today and
 * may not tomorrow. "Has the drawing stopped changing?" is answerable from
 * the canvas itself, and it is the question that actually matters — an
 * animation, a late font, a deferred paint, all settle the same way.
 *
 * Each canvas is sampled into a small thumbnail rather than read at full
 * resolution: a 756x292 toDataURL costs ~30KB a time and this polls. The
 * sample is big enough that a line moving by a pixel still changes it.
 *
 * It gives up after `timeoutMs`. A chart that genuinely never settles — a
 * live ticker, say — must not strand somebody on a frozen page; one blurred
 * chart is better than no file.
 */
async function waitForStillCanvases(root: HTMLElement,
                                    timeoutMs = 3000): Promise<void> {
  const canvases = Array.from(root.querySelectorAll("canvas"));
  if (!canvases.length) return;

  const sample = (): string => {
    let sig = "";
    for (const c of canvases) {
      // A canvas with no box — inside something collapsed — cannot be drawn
      // from, and must not abort the whole wait.
      if (!c.width || !c.height) { sig += "|"; continue; }
      try {
        const thumb = document.createElement("canvas");
        thumb.width = 160;
        thumb.height = 72;
        const ctx = thumb.getContext("2d");
        if (!ctx) { sig += "|"; continue; }
        ctx.drawImage(c, 0, 0, 160, 72);
        sig += thumb.toDataURL() + "|";
      } catch {
        sig += "|";                     // tainted canvas — nothing to compare
      }
    }
    return sig;
  };

  const until = Date.now() + timeoutMs;
  let previous: string | null = null;
  let stable = 0;
  // Twice, for the same reason waitForQuiet settles twice: one frame of
  // stillness can fall between two moves.
  while (Date.now() < until && stable < 2) {
    const sig = sample();
    stable = sig === previous ? stable + 1 : 0;
    previous = sig;
    await new Promise((r) => setTimeout(r, 100));
  }
}

/**
 * `</script>` inside a string literal ends the SCRIPT ELEMENT, not the string —
 * the HTML parser never sees the quotes. Minified ECharts and the serialised
 * payload are both long enough to contain one by chance, and the symptom is a
 * file that renders as a page with half a library printed across it.
 */
function scriptSafe(s: string): string {
  return s.replace(/<\/script/gi, "<\\/script");
}

/**
 * THE PLAYER FOR A LIVE REGION — see lib/exportLive.ts for why some regions
 * are live at all.
 *
 * Plain ES5-ish JavaScript, because it is written into a file that somebody
 * opens by double-clicking it years from now; there is no build step between
 * this string and that browser.
 *
 * It drives the section through the same `data-export-role` tags the React
 * component renders, and redraws by calling the SAME two builder functions the
 * page calls — serialised beside it. Events are delegated from the region root
 * rather than bound to each chip, because changing plant rebuilds the chip row
 * and per-chip handlers would die with the nodes they were attached to.
 */
const PLANT_OUTPUT_PLAYER = `
function playPlantOutputTrend(root, payload, buildModel, buildOption) {
  var esc = function (s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
                    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  };
  var indian = function (n, dp) {
    return n.toLocaleString('en-IN',
      { minimumFractionDigits: dp, maximumFractionDigits: dp });
  };
  var q = function (role) {
    return root.querySelector('[data-export-role="' + role + '"]');
  };

  var state = {
    loc: payload.initial.loc,
    picked: payload.initial.picked.slice(),
    param: payload.initial.param
  };
  var chartEl  = q('chart');
  var noteEl   = q('note');
  var footEl   = q('footer');
  var locEl    = q('loc');
  var allEl    = q('furnace-all');
  var groupsEl = q('furnace-groups');
  var chart = null;

  function paramOf(k) {
    for (var i = 0; i < payload.params.length; i++) {
      if (payload.params[i].key === k) return payload.params[i];
    }
    return payload.params[0];
  }

  function renderChips(model) {
    if (!groupsEl) return;
    var html = '';
    for (var gi = 0; gi < model.groups.length; gi++) {
      var g = model.groups[gi];
      html += '<span class="flex items-center gap-1">';
      if (model.groups.length > 1) {
        html += '<span class="text-[10px] text-txt-light ml-1">'
             +  esc(g.label) + '</span>';
      }
      for (var fi = 0; fi < g.furnaces.length; fi++) {
        var f = g.furnaces[fi];
        var k = g.plant + ':' + f;
        var on = model.sel.indexOf(k) !== -1;
        html += '<button type="button" data-export-role="furnace"'
             +  ' data-export-key="' + esc(k) + '" class="'
             +  (on ? payload.classes.chipOn : payload.classes.chipOff)
             +  '">' + esc(f) + '</button>';
      }
      html += '</span>';
    }
    groupsEl.innerHTML = html;
    if (allEl) {
      allEl.className = model.sel.length
        ? payload.classes.chipOff : payload.classes.chipOn;
    }
  }

  function renderParams() {
    var bs = root.querySelectorAll('[data-export-role="param"]');
    for (var i = 0; i < bs.length; i++) {
      var on = bs[i].getAttribute('data-export-key') === state.param;
      bs[i].className = on ? payload.classes.paramOn : payload.classes.paramOff;
    }
  }

  function renderNote(p) {
    if (!noteEl) return;
    var show = state.loc === payload.codes.suk || state.loc === payload.codes.all;
    if (!show) { noteEl.innerHTML = ''; return; }
    var tail = state.loc === payload.codes.suk
      ? ' \\u2014 its tonnage is shown, but there is no chemistry to plot, so no '
        + esc(p.title) + ' line appears.'
      : ' \\u2014 its tonnage is in the bars, but it contributes no chemistry, so the '
        + esc(p.title) + ' line covers Balasore\\u2019s output only.';
    noteEl.innerHTML =
      '<p class="mb-3 text-[10px] text-txt-light leading-relaxed">'
      + '<span class="font-semibold">Sukinda files no regular composite analysis'
      + '</span>' + tail + '</p>';
  }

  function renderFooter(model, p) {
    if (!footEl) return;
    if (!model.days.length) { footEl.innerHTML = ''; return; }
    footEl.innerHTML =
      '<div class="mt-2 pt-2 border-t border-border-light flex flex-wrap '
      + 'items-center gap-x-4 gap-y-1 text-[10px] text-txt-light">'
      + '<span class="tabular-nums">Period yield '
      +   '<span class="font-bold text-txt-secondary">'
      +   indian(model.periodYield, 2) + ' t</span></span>'
      + '<span class="tabular-nums">Weighted ' + esc(p.title) + ' '
      +   '<span class="font-bold text-[#0f7272]">'
      +   (model.periodAvg == null ? '\\u2014' : model.periodAvg.toFixed(p.dp))
      +   '</span></span>'
      + '<span class="tabular-nums">assayed share of tonnage '
      +   model.coveredPct.toFixed(1) + '%</span>'
      + '<span class="ml-auto">Averages weighted by yield \\u00b7 analysis is '
      +   'the day\\u2019s composite sample</span>'
      + '</div>';
  }

  function renderChart(model, p) {
    if (!chartEl) return;
    if (!model.days.length) {
      if (chart) { chart.dispose(); chart = null; }
      chartEl.innerHTML =
        '<div class="h-[300px] flex items-center justify-center '
        + 'text-[12px] text-txt-light">'
        + 'No production for this selection in the period.</div>';
      return;
    }
    if (!chart) {
      chartEl.innerHTML = '';
      chart = window.echarts.init(chartEl, null, { renderer: 'canvas' });
    }
    chart.setOption(buildOption(model, p, payload.palette), true);
  }

  function render() {
    var model = buildModel(payload.rows, payload.plants, state.loc,
                           state.picked, state.param, payload.codes);
    // The model prunes a selection the new location cannot offer; keep the
    // state in step with it so the chips and the chart never disagree.
    state.picked = model.sel.slice();
    var p = paramOf(state.param);
    renderChips(model);
    renderParams();
    renderNote(p);
    renderFooter(model, p);
    renderChart(model, p);
  }

  if (locEl) {
    locEl.addEventListener('change', function (e) {
      state.loc = e.target.value;
      render();
    });
  }

  root.addEventListener('click', function (e) {
    var el = e.target && e.target.closest
      ? e.target.closest('[data-export-role]') : null;
    if (!el || !root.contains(el)) return;
    var role = el.getAttribute('data-export-role');
    if (role === 'furnace-all') {
      state.picked = [];
    } else if (role === 'furnace') {
      var k = el.getAttribute('data-export-key');
      var at = state.picked.indexOf(k);
      if (at === -1) state.picked = state.picked.concat([k]);
      else state.picked = state.picked.slice(0, at)
                            .concat(state.picked.slice(at + 1));
    } else if (role === 'param') {
      state.param = el.getAttribute('data-export-key');
    } else {
      return;
    }
    render();
  });

  // The export pins its wrapper to the capture width, so the region does not
  // reflow — but a reader can still zoom, and ECharts sizes to its box once.
  window.addEventListener('resize', function () { if (chart) chart.resize(); });

  render();
}
`;

/**
 * Everything the file needs to run its live regions: the renderer, the two
 * builders the page itself uses, the player, and each region's data.
 *
 * Returns "" when there is nothing live, so an export with no live region is
 * byte-for-byte the photograph it always was.
 */
/* Exported as a testing seam, not for the app: it is the only part of the
   export that can be exercised without a signed-in browser, by handing it a
   region and reading the file it produces. */
export function buildLiveScript(
  regions: Array<{ id: string; runtime: string; payload: unknown }>,
  echartsSrc: string,
): string {
  if (!regions.length) return "";

  const payloads = regions.map((r) => ({
    id: r.id,
    runtime: r.runtime,
    payload: r.payload,
  }));

  return `
<script>${scriptSafe(echartsSrc)}</script>
<script>
(function () {
  "use strict";
  try {
    var REGIONS = ${scriptSafe(JSON.stringify(payloads))};
    var buildModel  = ${scriptSafe(buildPlantOutputModel.toString())};
    var buildOption = ${scriptSafe(buildPlantOutputOption.toString())};
${PLANT_OUTPUT_PLAYER}
    for (var i = 0; i < REGIONS.length; i++) {
      var r = REGIONS[i];
      var root = document.querySelector('[data-export-live="' + r.id + '"]');
      if (!root) continue;
      if (r.runtime === 'plant-output-trend') {
        playPlantOutputTrend(root, r.payload, buildModel, buildOption);
      }
    }
  } catch (err) {
    // A LIVE REGION THAT FAILS MUST NOT TAKE THE REPORT WITH IT. Everything
    // else in this file is static HTML and is already on screen; the worst
    // case is the chart area staying as it was exported.
    if (window.console && console.error) console.error('export runtime', err);
  }
})();
</script>`;
}

export async function downloadDashboard(opts: DownloadDashboardOptions): Promise<void> {
  const {
    dateRange, periodLabel,
    rootSelector = "main > div",
    title = "MIS Dashboard",
    fileStem = "mines-dashboard",
  } = opts;
  // ── 1. Locate the live content element ──────────────────────
  const contentEl = document.querySelector(rootSelector) as HTMLElement | null;
  if (!contentEl) return;

  // ── 1a. Which registered live regions are actually inside this export ──
  //
  // The register is global and the export may be of one section, so a region
  // belonging to a different part of the page must not have its data written
  // into this file. Matched against the DOM rather than trusted.
  const liveRoots: Array<{
    id: string;
    runtime: string;
    payload: unknown;
    el: HTMLElement;
  }> = [];
  for (const r of listLiveRegions()) {
    const el = contentEl.querySelector<HTMLElement>(
      `[data-export-live="${r.id}"]`,
    );
    if (el) liveRoots.push({ ...r, el });
  }

  // THE RENDERER HAS TO TRAVEL WITH THE FILE. A CDN tag would leave the report
  // working at a desk with internet and blank on a plane, and this file is
  // exactly the thing people open on a plane. Fetched from our own origin, so
  // no CORS, and inlined whole.
  //
  // IF IT CANNOT BE FETCHED, THE REGION GOES BACK TO BEING A PHOTOGRAPH. A
  // chart area that is empty because a script 404'd is worse than the static
  // picture this export has always produced.
  let echartsSrc = "";
  if (liveRoots.length) {
    try {
      assertPlantOutputPortable();
      const res = await fetch("/export/echarts.min.js", { cache: "force-cache" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      echartsSrc = await res.text();
      if (echartsSrc.length < 100_000) {
        throw new Error(`suspiciously small: ${echartsSrc.length} bytes`);
      }
    } catch (err) {
      console.warn(
        "downloadDashboard: live regions fall back to a static image —",
        err,
      );
      echartsSrc = "";
      liveRoots.length = 0;
    }
  }

  // ── 1b. Let the charts finish moving before photographing them ──────
  await waitForStillCanvases(contentEl);

  // ── 2. Deep-clone so we never mutate the live DOM ───────────
  const clone = contentEl.cloneNode(true) as HTMLElement;

  // The width the content actually had. Pinned on the wrapper below so grid
  // and flex tracks divide the same space they divided on screen — media
  // queries are resolved in `flatten`, but a `1fr` column still measures its
  // container, and the container here has no sidebar beside it.
  const captureWidth = Math.round(contentEl.getBoundingClientRect().width);

  // THE DOWNLOAD BUTTON CANNOT APPEAR IN ITS OWN DOWNLOAD. It is mid-click
  // while the clone is taken, so it photographs reading "Preparing…" — a
  // transient state the dashboard never actually shows at rest. Anything
  // marked data-export-hide is dropped; the Excel buttons are deliberately
  // NOT marked, because they are part of how the section looks and a report
  // that quietly differs from the screen is the thing this export is for.
  clone.querySelectorAll("[data-export-hide]").forEach((el) => el.remove());

  // A SCROLLER IN A LIVE PAGE IS A WINDOW; IN A FILE IT IS A LID. On screen a
  // capped table is scrolled to read the rest; in a saved report the rest is
  // simply absent, and nothing on the page says so. The clone drops the cap
  // and lets the table run — the same reasoning as export mode expanding
  // collapsed sections, applied to the ones that were never collapsed, only
  // clipped. Sticky headers go with it: pinned to a box that no longer
  // scrolls, they float over the rows beneath.
  //
  // READ FROM THE LIVE NODES, WRITE TO THE CLONE. getComputedStyle on a
  // detached element answers nothing, so the two trees are walked in step —
  // the same index-matching the canvas snapshot below relies on, and sound
  // for the same reason: the clone is a deep copy taken a moment ago and
  // neither tree is touched in between.
  const liveAll = contentEl.querySelectorAll<HTMLElement>("*");
  const cloneAll = clone.querySelectorAll<HTMLElement>("*");
  liveAll.forEach((live, i) => {
    const el = cloneAll[i];
    if (!el) return;
    const cs = window.getComputedStyle(live);
    if (cs.overflowY === "auto" || cs.overflowY === "scroll") {
      el.style.maxHeight = "none";
      el.style.overflowY = "visible";
    }
    if (cs.position === "sticky") el.style.position = "static";
  });

  // ── 3. Snapshot every <canvas> → <img data-url> ─────────────
  const liveCanvases   = Array.from(contentEl.querySelectorAll("canvas"));
  const clonedCanvases = Array.from(clone.querySelectorAll("canvas"));
  liveCanvases.forEach((canvas, i) => {
    const cloned = clonedCanvases[i];
    if (!cloned) return;
    // A LIVE REGION'S CHART MUST NOT BE PHOTOGRAPHED. Its canvas is about to
    // be replaced by a real ECharts instance that redraws as the reader
    // filters; a PNG left in the container would simply be painted over on
    // first render, and would show through for the moment before it.
    if (liveRoots.some((r) => r.el.contains(canvas))) return;
    try {
      const dataUrl = canvas.toDataURL("image/png");
      const img     = document.createElement("img");
      img.src       = dataUrl;
      img.className = canvas.className;
      // Preserve rendered dimensions
      const computed  = window.getComputedStyle(canvas);
      img.style.width  = computed.width  || canvas.style.width  || `${canvas.width}px`;
      img.style.height = computed.height || canvas.style.height || `${canvas.height}px`;
      img.style.display = "block";
      cloned.parentNode?.replaceChild(img, cloned);
    } catch {
      // tainted canvas or other error — leave as-is
    }
  });

  // ── 3b. Hand each live region's chart box over empty ────────
  //
  // ECharts leaves a sized wrapper, a canvas and a hidden tooltip div behind
  // in the clone. The player calls echarts.init on this node, which expects to
  // own it, so it is handed over bare at the height it had on screen — the
  // box has to keep its size or init measures zero and draws nothing.
  for (const r of liveRoots) {
    const cloneRoot = clone.querySelector<HTMLElement>(
      `[data-export-live="${r.id}"]`,
    );
    const box = cloneRoot?.querySelector<HTMLElement>(
      '[data-export-role="chart"]',
    );
    if (!box) continue;
    const liveBox = r.el.querySelector<HTMLElement>(
      '[data-export-role="chart"]',
    );
    const h = liveBox ? Math.round(liveBox.getBoundingClientRect().height) : 300;
    box.innerHTML = "";
    box.style.height = `${h || 300}px`;
    box.style.width = "100%";
  }

  // ── 4. Collect all page CSS ──────────────────────────────────
  // Google Fonts first (CDN — always include the @import)
  let css = `@import url('https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@400;500;600;700;800&family=IBM+Plex+Sans:wght@300;400;500;600;700&family=IBM+Plex+Mono:wght@400;500;600&display=swap');\n\n`;

  for (const sheet of Array.from(document.styleSheets)) {
    try {
      css += flatten(sheet.cssRules ?? ([] as unknown as CSSRuleList));
    } catch {
      // Cross-origin sheet — CORS blocks cssRules, skip silently
    }
  }

  // ── 5. Build timestamp & filename ───────────────────────────
  const now      = new Date();
  const pad      = (n: number) => String(n).padStart(2, "0");
  const dateStr  = now.toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });
  const timeStr  = `${pad(now.getHours())}:${pad(now.getMinutes())} IST`;
  const fileDate = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  const filename = `${fileStem}-${fileDate}.html`;

  // Built before the document so the banner can say whether the file is a
  // photograph or a working copy.
  const liveScript = buildLiveScript(liveRoots, echartsSrc);

  // ── 6. Assemble the final HTML document ─────────────────────
  const html = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <!-- THE VIEWPORT MUST DECLARE THE PAGE'S OWN WIDTH, NOT THE DEVICE'S.
       This file is a photograph pinned to \${captureWidth}px (see the wrapper
       below). \`width=device-width\` told a phone its layout viewport was
       375px and then handed it a ~1700px page, so the report arrived at 1:1
       scale with everything but the top-left corner off-screen, no hint that
       it was scrollable, and the header's flex row crushed into a column.
       That is what "it does not open properly on mobile" was.

       Declaring the real width instead makes the browser pick the scale that
       fits the whole page on screen -- the photograph viewed whole, then
       pinched to read, which is how a photograph is meant to be looked at.
       Reflowing it is NOT the alternative: the media queries were flattened
       at capture time on purpose (see the note at the top of this file), so
       there is no responsive CSS left in here to reflow with. A desktop
       browser ignores this tag, so the file is unchanged on a laptop. -->
  <meta name="viewport" content="width=${captureWidth + 48}" />
  <title>Kaliapani Chromite Mines — ${title} · ${dateStr}</title>
  <style>
${css}
  </style>
</head>
<!-- min-width keeps the header banner on the same width as the content it
     heads. The banner is a flex row at body width; the content below is
     pinned to the capture width. Without this, any window narrower than the
     capture leaves the banner short while the content runs on past it, and
     the two disagree down the right-hand edge. -->
<body style="margin:0;min-width:${captureWidth + 48}px;background:#f5f7fb;font-family:'IBM Plex Sans',sans-serif;">

  <!-- Export header banner -->
  <div style="background:#1a2744;padding:12px 24px;display:flex;align-items:center;justify-content:space-between;gap:24px;">
    <div>
      <div style="color:#f5a623;font-family:'Barlow Condensed',sans-serif;font-size:11px;font-weight:700;letter-spacing:.18em;text-transform:uppercase;margin-bottom:2px;">
        Balasore Alloys Limited
      </div>
      <div style="color:#ffffff;font-family:'Barlow Condensed',sans-serif;font-size:22px;font-weight:800;letter-spacing:.01em;line-height:1.2;">
        Kaliapani Chromite Mines — ${title}
      </div>
    </div>

    <!-- Date range pill -->
    <div style="display:flex;align-items:center;gap:8px;background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.12);border-radius:6px;padding:8px 16px;">
      <span style="color:#f5a623;font-family:'Barlow Condensed',sans-serif;font-size:10px;font-weight:800;letter-spacing:.16em;text-transform:uppercase;">
        ${periodLabel}
      </span>
      <span style="width:1px;height:16px;background:rgba(255,255,255,.15);display:inline-block;"></span>
      <span style="color:#ffffff;font-family:'IBM Plex Mono',monospace;font-size:13px;font-weight:600;">
        ${dateRange}
      </span>
    </div>

    <div style="text-align:right;margin-left:auto;">
      <div style="color:#f5a623;font-family:'IBM Plex Mono',monospace;font-size:11px;font-weight:600;">
        Exported: ${dateStr} · ${timeStr}
      </div>
      <div style="color:rgba(255,255,255,.45);font-family:'IBM Plex Sans',sans-serif;font-size:10px;margin-top:2px;">
        ${liveScript
          ? "Data current at time of export — the quality trend stays filterable"
          : "Static snapshot — data current at time of export"}
      </div>
    </div>
  </div>
  <div style="height:3px;background:linear-gradient(90deg,#c8960c,#f5a623,#c8960c);"></div>

  <!-- Dashboard content, at the width it was captured. A narrower window
       scrolls sideways rather than reflowing: the file is a photograph of a
       screen, and a photograph does not rearrange itself to fit the frame. -->
  <div style="padding:24px;width:${captureWidth}px;margin:0 auto;box-sizing:content-box;">
    ${clone.innerHTML}
  </div>
${liveScript}
</body>
</html>`;

  // ── 7. Trigger browser download ──────────────────────────────
  const blob = new Blob([html], { type: "text/html;charset=utf-8" });
  const url  = URL.createObjectURL(blob);
  const a    = document.createElement("a");
  a.href     = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
