"use client";
/**
 * Hourly heat-map: report day × clock hour, the trips in each cell, rain hours
 * hatched, wet-ground hours outlined, and the KAM and shift total after each
 * shift. Hover a cell for the remark recorded against that hour.
 */
import { Fragment, useMemo } from "react";
import { Grid3x3 } from "lucide-react";
import { ChartNote, Panel } from "@/components/sixsigma/shared";
import type { HourRow, HourlyMisResponse, Mode, View } from "./types";
import { SHIFTS, SHIFT_TINT, dd, n1, shortName } from "./shared";

const RAMP = ["#f4f4f2", "#e3eefc", "#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95", "#0d366b"];
const HATCH = "repeating-linear-gradient(45deg,#9aa3ad 0 1.5px,#eceef0 1.5px 5px)";

export function Heatmap({ d, v, mode }: { d: HourlyMisResponse; v: View; mode: Mode }) {
  const byKey = useMemo(() => {
    const m = new Map<string, HourRow>();
    d.hour_rows.forEach((r) => m.set(`${r.d}|${r.h}`, r));
    return m;
  }, [d.hour_rows]);
  const mx = Math.max(1, ...d.hour_rows.map((r) => r.t));
  const ci = (t: number) => (t === 0 ? 0 : Math.min(8, 1 + Math.floor((t / mx) * 7.999)));
  const hoursOf = (s: string) => d.hours.filter((h) => h.shift === s);
  const tip = (r: HourRow, label: string) =>
    `${dd(r.d)} · ${label} · Shift ${r.s}\nKAM: ${r.kam}\nTrips: ${r.t} (benchmark ${n1(v.benchmark[r.s])})\nCause: ${r.cause || "—"}`
    + (r.remark ? `\n“${r.remark.slice(0, 220)}${r.remark.length > 220 ? "…" : ""}”` : "");

  return (
    <Panel title="Hourly heat-map — trips per hour (day × clock hour)" icon={Grid3x3} tone="indigo"
      subtitle="Darker = more trips · hatched R = rain hour · dashed outline = wet-ground hour · KAM and shift total after each shift · hover any cell for the recorded remark">
      <div className="overflow-x-auto">
        <table className="border-separate text-[11px]" style={{ borderSpacing: 2 }}>
          <thead>
            <tr>
              <th />
              {SHIFTS.map((s) => (
                <th key={s} colSpan={hoursOf(s).length + 1} className="rounded px-2 py-1 text-navy font-semibold"
                  style={{ background: SHIFT_TINT[s] }}>
                  Shift {s} · {d.shift_windows[s]} · benchmark {n1(v.benchmark[s])} trips/h
                </th>
              ))}
              <th />
            </tr>
            <tr className="text-txt-muted">
              <th />
              {SHIFTS.map((s) => (
                <Fragment key={s}>
                  {hoursOf(s).map((h) => <th key={h.h} className="font-normal px-0.5 min-w-[34px]">{h.label.slice(0, 2)}</th>)}
                  <th className="font-semibold text-left px-1 min-w-[92px]">KAM · total</th>
                </Fragment>
              ))}
              <th className="font-semibold px-1">Day</th>
            </tr>
          </thead>
          <tbody>
            {d.day_totals.map((day) => (
              <tr key={day.d}>
                <td className="pr-2 text-right text-navy whitespace-nowrap sticky left-0 bg-bg-base">{dd(day.d)}</td>
                {SHIFTS.map((s) => (
                  <Fragment key={s}>
                    {hoursOf(s).map((h) => {
                      const r = byKey.get(`${day.d}|${h.h}`);
                      if (!r) return <td key={h.h} className="rounded bg-[#fafaf8]" />;
                      const rain = r.cause === "Rain";
                      const wet = r.cause === "Wet ground";
                      const c = ci(r.t);
                      return (
                        <td key={h.h} title={tip(r, h.label)}
                          className="rounded text-center h-[22px] cursor-default"
                          style={{
                            background: rain ? HATCH : RAMP[c],
                            color: rain ? "#4a525c" : c >= 5 ? "#fff" : r.t ? "#0b0b0b" : "#b5b4ae",
                            fontWeight: r.t ? 600 : 400,
                            outline: wet ? `1px ${mode === "RW" ? "solid" : "dashed"} #7d8691` : undefined,
                            outlineOffset: -2,
                          }}>
                          {rain ? (r.t ? `${r.t} R` : "R") : r.t || "·"}
                        </td>
                      );
                    })}
                    <td className="px-1 whitespace-nowrap">
                      <span className="text-txt-muted">{day.kams[s] ? shortName(day.kams[s] as string) : "—"}</span>{" "}
                      <b className="text-navy float-right">{day.shift_trips[s]}</b>
                    </td>
                  </Fragment>
                ))}
                <td className="px-2 rounded bg-[#eef0f3] text-center font-bold text-navy">{day.total}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-center gap-3 mt-2 text-[11px] text-txt-muted">
        <span>Trips per hour:</span>
        {RAMP.map((c, i) => (
          <span key={c} className="inline-flex flex-col items-center">
            <i className="w-8 h-2.5 rounded-sm" style={{ background: c }} />
            {i === 0 ? "0" : `${Math.round(1 + ((i - 1) * mx) / 8)}+`}
          </span>
        ))}
        <span className="inline-flex items-center gap-1"><i className="w-8 h-2.5 rounded-sm" style={{ background: HATCH }} />R = rain hour (excluded from KAM rating)</span>
        <span className="inline-flex items-center gap-1"><i className="w-8 h-2.5 rounded-sm border border-dashed border-[#7d8691]" />Wet-ground hour ({mode === "RW" ? "excluded" : "counted"})</span>
        <span>· = zero trips</span>
      </div>
      <ChartNote
        what={<>Every hour of every report day as a cell, darker for more trips. The day totals include the mid-day relay trips, which the sheet attributes to no KAM, so a day&apos;s figure can exceed the sum of its three shifts.</>}
      />
    </Panel>
  );
}
