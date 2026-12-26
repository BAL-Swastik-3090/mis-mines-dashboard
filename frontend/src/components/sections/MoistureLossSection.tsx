"use client";
/**
 * Moisture Loss — the royalty, DMF, NMET and freight paid on water.
 *
 * Royalty on chromite is charged on the WET tonne that crosses the
 * weighbridge, and so is the haulier. The water in that tonne is mined,
 * carried and taxed exactly like ore, and it is never sold. This screen is
 * the live form of the calculation the mine's finance team has rebuilt by
 * hand every month in "Loss to Company" since April 2025.
 *
 * THE SHAPE IS THE MINE'S, NOT A REDESIGN. Summary first, then the month,
 * then the nature-of-ore groups, then the consignment rows — which is the
 * order their own workbook is read in: the total, then where it came from.
 *
 * WHY THE RATES ARE PRINTED ON THE SCREEN. The whole figure scales with
 * three percentages and two published rates. Showing the number without them
 * makes it unauditable. Every one of them is read live from the database —
 * minehub.royalty_rate, the IBM price and the crm lane rate — so a rate the
 * mine corrects there moves this screen on the next load, with nothing here
 * to edit. No percentage is written into this file.
 *
 * NOTHING ANIMATES. The Executive Summary export walks the live DOM, so a
 * count-up mid-flight emails a wrong tonnage. Every figure here renders at
 * its final value on first paint.
 */
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Droplets, ChevronDown, ChevronRight } from "lucide-react";
import api from "@/lib/api";
import { formatIndian } from "@/lib/utils";
import { useDateFilter } from "@/contexts/useDateFilter";
import type {
  MoistureLossResponse, MoistureBucket, MoistureConsignment,
} from "@/types";

const TH = "px-3 py-2.5 text-[10px] font-condensed font-bold tracking-widest "
  + "uppercase text-steel";
const TD = "px-3 py-2.5 align-top";

/** Rupees, as the mine reads them: crore above a crore, else plain. */
function rupees(n: number): string {
  if (Math.abs(n) >= 1e7) return `₹${formatIndian(n / 1e7, 2)} Cr`;
  if (Math.abs(n) >= 1e5) return `₹${formatIndian(n / 1e5, 2)} L`;
  return `₹${formatIndian(n, 0)}`;
}

/** The exact rupee, for the columns that have to foot. */
const rs = (n: number) => formatIndian(n, 0);

const MONTH_LABEL = (m: string) =>
  new Date(`${m}-01T00:00:00`).toLocaleDateString("en-IN",
    { month: "short", year: "numeric" });

/* ── The four components, in the order the workbook prints them ────────── */
const COMPONENTS = [
  { key: "transport_loss", label: "Transportation", tint: "#3a4a6b" },
  { key: "royalty_loss",   label: "Royalty",        tint: "#c8960c" },
  { key: "dmf_loss",       label: "DMF",            tint: "#2e7d32" },
  { key: "nmet_loss",      label: "NMET",           tint: "#8899bb" },
] as const;

function SummaryCard({ data }: { data: MoistureBucket }) {
  return (
    <div className="bg-white rounded-lg border border-border-light shadow-card p-4">
      <div className="flex flex-wrap items-end gap-x-8 gap-y-4">
        <div>
          <div className="text-[10px] font-condensed font-bold tracking-widest
                          uppercase text-steel">Total loss</div>
          <div className="text-[26px] font-mono font-bold text-[#c62828] leading-tight">
            {rupees(data.total_loss)}
          </div>
          <div className="text-[10px] text-txt-light font-mono">
            ₹{formatIndian(data.total_loss, 0)}
          </div>
        </div>
        <div>
          <div className="text-[10px] font-condensed font-bold tracking-widest
                          uppercase text-steel">Despatched (wet)</div>
          <div className="text-[18px] font-mono text-txt leading-tight">
            {formatIndian(data.qty_mt, 2)} <span className="text-[11px] text-txt-light">MT</span>
          </div>
          <div className="text-[10px] text-txt-light font-mono">
            {formatIndian(data.trips, 0)} trips
          </div>
        </div>
        <div>
          <div className="text-[10px] font-condensed font-bold tracking-widest
                          uppercase text-steel">Water in it</div>
          <div className="text-[18px] font-mono text-[#3a4a6b] leading-tight">
            {formatIndian(data.moisture_qty_mt, 2)} <span className="text-[11px] text-txt-light">MT</span>
          </div>
          <div className="text-[10px] text-txt-light font-mono">
            {data.moisture_pct == null ? "—" : `${formatIndian(data.moisture_pct, 2)}% of wet`}
          </div>
        </div>

        {/* The four components, each as a share of the total: the reader's
            first question is always which of them dominates, and on this
            estate it is royalty, not freight. */}
        <div className="flex-1 min-w-[280px]">
          <div className="text-[10px] font-condensed font-bold tracking-widest
                          uppercase text-steel mb-1.5">Made up of</div>
          <div className="flex h-[10px] w-full rounded-sm overflow-hidden bg-bg-section">
            {COMPONENTS.map(({ key, tint }) => {
              const v = data[key];
              const pct = data.total_loss ? (v / data.total_loss) * 100 : 0;
              return pct > 0 ? (
                <div key={key} style={{ width: `${pct}%`, background: tint }} />
              ) : null;
            })}
          </div>
          <div className="flex flex-wrap gap-x-4 gap-y-1 mt-2">
            {COMPONENTS.map(({ key, label, tint }) => (
              <div key={key} className="flex items-center gap-1.5">
                <span className="w-[8px] h-[8px] rounded-[2px] shrink-0"
                      style={{ background: tint }} />
                <span className="text-[10px] text-txt-light">{label}</span>
                <span className="text-[11px] font-mono text-txt">{rupees(data[key])}</span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

/* ── A totals table, used for both the months and the groups ───────────── */
function TotalsTable<T extends MoistureBucket>({
  rows, head, label, foot,
}: {
  rows: T[];
  head: string;
  label: (r: T) => React.ReactNode;
  foot: MoistureBucket | null;
}) {
  if (!rows.length) return null;
  return (
    <div className="bg-white rounded-lg border border-border-light shadow-card
                    overflow-x-auto scrollbar-thin">
      <table className="w-full text-[12px] font-mono border-collapse">
        <thead>
          <tr className="bg-bg-section border-b border-border">
            <th className={`${TH} text-left min-w-[170px]`}>{head}</th>
            <th className={`${TH} text-right`}>Wet MT</th>
            <th className={`${TH} text-right`}>Moist %</th>
            <th className={`${TH} text-right`}>Water MT</th>
            <th className={`${TH} text-right`}>Transport ₹</th>
            <th className={`${TH} text-right`}>Royalty ₹</th>
            <th className={`${TH} text-right`}>DMF ₹</th>
            <th className={`${TH} text-right`}>NMET ₹</th>
            <th className={`${TH} text-right`}>Total ₹</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="border-b border-border-light last:border-0
                                   hover:bg-[#f8fafd]">
              <td className={`${TD} text-left`}>{label(r)}</td>
              <td className={`${TD} text-right`}>{formatIndian(r.qty_mt, 2)}</td>
              <td className={`${TD} text-right text-txt-light`}>
                {r.moisture_pct == null ? "—" : formatIndian(r.moisture_pct, 2)}
              </td>
              <td className={`${TD} text-right text-[#3a4a6b]`}>
                {formatIndian(r.moisture_qty_mt, 2)}
              </td>
              <td className={`${TD} text-right`}>{rs(r.transport_loss)}</td>
              <td className={`${TD} text-right`}>{rs(r.royalty_loss)}</td>
              <td className={`${TD} text-right`}>{rs(r.dmf_loss)}</td>
              <td className={`${TD} text-right`}>{rs(r.nmet_loss)}</td>
              <td className={`${TD} text-right font-bold text-[#c62828]`}>
                {rs(r.total_loss)}
              </td>
            </tr>
          ))}
        </tbody>
        {/* The foot is the SAME summary object the cards above use, not a
            re-sum of the rows: if the two ever disagreed, re-summing here
            would hide it. */}
        {foot && (
          <tfoot>
            <tr className="bg-bg-section border-t-2 border-border font-bold">
              <td className={`${TD} text-left`}>Total</td>
              <td className={`${TD} text-right`}>{formatIndian(foot.qty_mt, 2)}</td>
              <td className={`${TD} text-right text-txt-light`}>
                {foot.moisture_pct == null ? "—" : formatIndian(foot.moisture_pct, 2)}
              </td>
              <td className={`${TD} text-right text-[#3a4a6b]`}>
                {formatIndian(foot.moisture_qty_mt, 2)}
              </td>
              <td className={`${TD} text-right`}>{rs(foot.transport_loss)}</td>
              <td className={`${TD} text-right`}>{rs(foot.royalty_loss)}</td>
              <td className={`${TD} text-right`}>{rs(foot.dmf_loss)}</td>
              <td className={`${TD} text-right`}>{rs(foot.nmet_loss)}</td>
              <td className={`${TD} text-right text-[#c62828]`}>{rs(foot.total_loss)}</td>
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  );
}

/* ── The consignment rows: the workbook's own detail sheet ─────────────── */
function DetailTable({ rows }: { rows: MoistureConsignment[] }) {
  const [open, setOpen] = useState(false);
  // Collapsed by default: a year of this is a few thousand rows and the
  // reader's first question is the total, not the trucks behind it.
  return (
    <div className="bg-white rounded-lg border border-border-light shadow-card">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="w-full flex items-center gap-2 px-4 py-3 text-left
                   focus:outline-none focus-visible:ring-1 focus-visible:ring-inset
                   focus-visible:ring-navy"
      >
        {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
        <span className="text-[10px] font-condensed font-bold tracking-widest
                         uppercase text-steel">
          Consignment detail
        </span>
        <span className="text-[10px] text-txt-light normal-case tracking-normal">
          one despatch date and stack, as the workbook writes it
        </span>
        <span className="ml-auto text-[11px] font-mono text-txt-light">
          {formatIndian(rows.length, 0)} rows
        </span>
      </button>

      {open && (
        <div className="overflow-x-auto scrollbar-thin border-t border-border-light">
          <table className="w-full text-[11px] font-mono border-collapse">
            <thead>
              <tr className="bg-bg-section border-b border-border">
                <th className={`${TH} text-left`}>Date</th>
                <th className={`${TH} text-left min-w-[110px]`}>Stack</th>
                <th className={`${TH} text-left`}>Nature</th>
                <th className={`${TH} text-left`}>To</th>
                <th className={`${TH} text-right`}>Trips</th>
                <th className={`${TH} text-right`}>Wet MT</th>
                <th className={`${TH} text-right`}>Moist %</th>
                <th className={`${TH} text-right`}>Cr₂O₃</th>
                <th className={`${TH} text-right`}>FeO</th>
                <th className={`${TH} text-right`}>IBM ₹/MT</th>
                <th className={`${TH} text-right`}>Royalty ₹/MT</th>
                <th className={`${TH} text-right`}>Freight ₹/MT</th>
                <th className={`${TH} text-right`}>Water MT</th>
                <th className={`${TH} text-right`}>Total ₹</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={`${r.dt}-${r.stack_no}-${i}`}
                    className={`border-b border-border-light last:border-0
                                hover:bg-[#f8fafd] ${r.priced ? "" : "bg-[#fffaf2]"}`}>
                  <td className={`${TD} whitespace-nowrap`}>{r.dt}</td>
                  <td className={TD}>
                    {r.stack_no}
                    {/* SAP files one assay per batch; when its lots are NOT
                        all the same reading, the figure shown is an average
                        over them and says so rather than implying a single
                        measurement. */}
                    {r.assay_varies && (
                      <span className="ml-1 text-[9px] text-[#c8960c]"
                            title="SAP's moisture is not constant across this batch's lots; shown is the average">
                        avg
                      </span>
                    )}
                  </td>
                  <td className={TD}>{r.band}</td>
                  <td className={`${TD} text-txt-light`}>{r.destination}</td>
                  <td className={`${TD} text-right`}>{formatIndian(r.trips, 0)}</td>
                  <td className={`${TD} text-right`}>{formatIndian(r.qty_mt, 2)}</td>
                  <td className={`${TD} text-right`}>
                    {r.moisture_pct == null ? "—" : formatIndian(r.moisture_pct, 2)}
                  </td>
                  <td className={`${TD} text-right text-txt-light`}>
                    {r.cr2o3_pct == null ? "—" : formatIndian(r.cr2o3_pct, 2)}
                  </td>
                  <td className={`${TD} text-right text-txt-light`}>
                    {r.feo_pct == null ? "—" : formatIndian(r.feo_pct, 2)}
                  </td>
                  <td className={`${TD} text-right`}>
                    {r.ibm_price == null
                      ? <span className="text-[#c8960c]">no rate</span>
                      : formatIndian(r.ibm_price, 0)}
                  </td>
                  <td className={`${TD} text-right`}>
                    {r.royalty_per_mt == null ? "—" : formatIndian(r.royalty_per_mt, 2)}
                  </td>
                  <td className={`${TD} text-right`}>
                    {r.transport_rate == null
                      ? <span className="text-[#c8960c]">no rate</span>
                      : formatIndian(r.transport_rate, 0)}
                  </td>
                  <td className={`${TD} text-right text-[#3a4a6b]`}>
                    {formatIndian(r.moisture_qty_mt, 2)}
                  </td>
                  <td className={`${TD} text-right font-bold text-[#c62828]`}>
                    {rs(r.total_loss)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/* ── The section ───────────────────────────────────────────────────────── */
export default function MoistureLossSection() {
  const from = useDateFilter((x) => x.apiFrom);
  const to = useDateFilter((x) => x.apiTo);

  const q = useQuery<MoistureLossResponse>({
    queryKey: ["moisture-loss", from, to],
    queryFn: async () =>
      (await api.get("/moisture-loss", {
        params: { from_date: from, to_date: to },
      })).data,
  });

  const d = q.data;
  const gaps = d?.gaps;

  // Only worth drawing when the window actually spans more than one month —
  // otherwise it is the summary card again, one row wide.
  const showMonths = (d?.months.length ?? 0) > 1;

  const carried = useMemo(
    () => Object.entries(gaps?.carried_prices ?? {}),
    [gaps],
  );

  return (
    <section className="space-y-2">
      <div className="section-title">
        <Droplets size={13} />
        Moisture Loss
        <span className="text-[10px] text-txt-light font-medium normal-case tracking-normal ml-1">
          royalty, DMF, NMET and freight paid on water
        </span>
        {d && (
          <span className="ml-auto text-[10px] font-mono text-txt-light normal-case tracking-normal">
            {d.from_date} → {d.to_date}
          </span>
        )}
      </div>

      {q.isLoading && (
        <div className="bg-white rounded-lg border border-border-light shadow-card px-4 py-8
                        text-center text-txt-muted text-[11px]">
          Loading…
        </div>
      )}
      {q.isError && (
        <div className="bg-white rounded-lg border border-border-light shadow-card px-4 py-8
                        text-center text-[#c62828] text-[11px]">
          Could not load the moisture loss
        </div>
      )}

      {d && (
        <>
          <SummaryCard data={d.summary} />

          {/* WHAT IT WAS COMPUTED ON. The figure scales with every number on
              this line, so it is stated rather than left to be inferred. */}
          <div className="bg-white rounded-lg border border-border-light shadow-card
                          px-4 py-3 flex flex-wrap items-center gap-x-6 gap-y-2">
            <span className="text-[10px] font-condensed font-bold tracking-widest
                             uppercase text-steel">Computed on</span>
            <span className="text-[11px] text-txt-light">
              Royalty <b className="text-txt font-mono">{d.rates.royalty_pct}%</b> of
              the IBM average sale price
            </span>
            <span className="text-[11px] text-txt-light">
              DMF <b className="text-txt font-mono">{d.rates.dmf_pct}%</b> of royalty
            </span>
            <span className="text-[11px] text-txt-light">
              NMET <b className="text-txt font-mono">{d.rates.nmet_pct}%</b> of royalty
            </span>
            <span className="text-[11px] text-txt-light">
              Freight: the contracted Kaliapani lane rate on the despatch date
            </span>
          </div>

          {showMonths && (
            <TotalsTable
              rows={d.months}
              head="Month"
              foot={d.summary}
              label={(r) => MONTH_LABEL(r.month)}
            />
          )}

          <TotalsTable
            rows={d.groups}
            head="Nature of ore"
            foot={showMonths ? null : d.summary}
            label={(r) => (
              <>
                {r.band}
                <span className="text-txt-light"> · {r.destination.toLowerCase()}</span>
              </>
            )}
          />

          <DetailTable rows={d.detail} />

          {/* WHAT COULD NOT BE PRICED, counted rather than dropped. A loss
              figure that quietly omits tonnage is worse than one that admits
              a gap, and this is also how a new material code announces
              itself instead of being silently mispriced. */}
          {gaps && (gaps.no_assay_trips > 0 || gaps.no_price_trips > 0
                    || gaps.no_lane_trips > 0 || carried.length > 0) && (
            <div className="bg-white rounded-lg border border-border-light shadow-card px-4 py-3">
              <div className="text-[10px] font-condensed font-bold tracking-widest
                              uppercase text-steel mb-2">
                Not fully priced
              </div>
              <ul className="space-y-1.5 text-[11px] text-txt-light">
                {gaps.no_assay_trips > 0 && (
                  <li>
                    <b className="font-mono text-txt">
                      {formatIndian(gaps.no_assay_mt, 2)} MT
                    </b>{" "}
                    over {formatIndian(gaps.no_assay_trips, 0)} trips carry no matching
                    assay, so they have no moisture and no material. The tonnage is
                    counted so this table foots to the Despatch section; the loss on it
                    is not.
                  </li>
                )}
                {gaps.no_price_trips > 0 && (
                  <li>
                    <b className="font-mono text-txt">
                      {formatIndian(gaps.no_price_mt, 2)} MT
                    </b>{" "}
                    has no published IBM price for its month
                    {gaps.no_price_bands.length > 0
                      && ` (${gaps.no_price_bands.join(", ")})`}
                    . Freight on it is still counted; royalty, DMF and NMET are not.
                  </li>
                )}
                {gaps.no_lane_trips > 0 && (
                  <li>
                    <b className="font-mono text-txt">
                      {formatIndian(gaps.no_lane_mt, 2)} MT
                    </b>{" "}
                    has no contracted lane rate on its despatch date
                    {gaps.no_lane_destinations.length > 0
                      && ` (${gaps.no_lane_destinations.join(", ")})`}
                    . Royalty, DMF and NMET on it are still counted; the freight is not.
                  </li>
                )}
                {carried.map(([grade, period]) => (
                  <li key={grade}>
                    <b className="text-txt">{grade}</b> is running on the{" "}
                    <b className="font-mono text-txt">{MONTH_LABEL(period.slice(0, 7))}</b>{" "}
                    price, carried forward — IBM had not declared a later one. The
                    mine&rsquo;s own workbook does the same.
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </section>
  );
}
