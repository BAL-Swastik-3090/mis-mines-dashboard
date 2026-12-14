"use client";

/**
 * The organisation drawn as a chart rather than listed as rows.
 *
 * LAID OUT TO FIT, which took a correction. The first version put every
 * child in one flex row inside a `min-w-max` wrapper, so the wrap never
 * fired: 29 departments made a row thousands of pixels wide, the root
 * centred itself over the middle of that and sat off-screen, and the
 * visible part of the chart was a band of nothing. A chart you have to
 * scroll sideways to find the top of is not a chart. Children now wrap into
 * a tray no wider than the card, and the whole thing reads top to bottom.
 *
 * WHAT IT WILL SHOW YOU, AND IT IS NOT FLATTERING. The structure is two
 * levels deep: one site, and every department hanging straight off it. The
 * deck of 08-12-2026 has five levels and roughly a hundred posts; the
 * platform has two and thirty. The map is a wide shallow fan because the
 * data is, which is the argument for loading the deck and makes it far
 * better than a paragraph would.
 *
 * So it is built to be honest about thin data rather than to flatter it:
 *
 *   * A department with nobody at its head gets a dashed edge, not a blank.
 *     An empty box is a question; a missing box is invisible.
 *   * A head the payroll master says has LEFT outranks every other state.
 *     Two people sat in posts here for months after leaving and the screen
 *     said nothing, because it read a September copy of the staff list
 *     instead of the master.
 *   * A head who is only PROPOSED says so. None of the 23 is confirmed, and
 *     a map that painted them as settled would be the most convincing wrong
 *     thing on the platform.
 *   * A unit parented to nothing is drawn as its own root, so Effluent
 *     Treatment Plant floats beside the site instead of under it. That is a
 *     data fault, and keeping it in a list is how it survived this long.
 */

import React, { useMemo } from "react";
import {
  Building2, UserRound, UserRoundX, UserRoundMinus, CircleHelp,
  BriefcaseBusiness,
} from "lucide-react";

export interface MapUnit {
  org_unit_id: number; name: string; code: string; parent_id: number | null;
  people: number; posts: number;
  vacancies?: number; vacancy_oldest_days?: number | null;
  head_name: string | null; head_confirmed: boolean;
  head_left?: boolean; head_unknown?: boolean;
  proposed_head?: { name?: string | null } | null;
}

interface Props {
  units: MapUnit[];
  selected: number | null;
  onSelect: (id: number) => void;
}

/** One box, kept narrow so a wide fan wraps into a few rows rather than
 *  running off the side. */
function Box({ u, selected, onSelect, root = false }:
             { u: MapUnit; root?: boolean } & Omit<Props, "units">) {
  const name = u.head_name ?? u.proposed_head?.name ?? null;
  // Someone the payroll says has left is not in the post, whatever the
  // register still records — so that outranks "proposed" on the box.
  const left = Boolean(name) && Boolean(u.head_left);
  const proposed = Boolean(name) && !left && !u.head_confirmed;
  const isSel = selected === u.org_unit_id;
  const vac = u.vacancies ?? 0;

  return (
    <button
      type="button"
      onClick={() => onSelect(u.org_unit_id)}
      title={`${u.name} — ${name
        ? left ? `${name} (has left the company)`
        : proposed ? `${name} (proposed)` : name
        : "no head recorded"}`}
      className={`${root ? "w-[200px]" : "w-[150px]"} shrink-0 rounded-lg px-2.5 py-1.5
                  text-left transition
                  ${isSel ? "ring-2 ring-indigo-400 bg-indigo-50/70"
                    : root ? "ring-1 ring-indigo-200 bg-indigo-50/40 hover:ring-indigo-300"
                    : name ? "ring-1 ring-slate-200 bg-white hover:ring-indigo-300"
                           : "border border-dashed border-rose-300 bg-rose-50/40 hover:border-rose-400"}`}
    >
      <p className={`font-bold leading-tight text-navy line-clamp-2
                     ${root ? "text-[12.5px]" : "text-[11.5px]"}`}>
        {u.name}
      </p>

      <p className="mt-0.5 flex items-center gap-1 text-[10px] leading-tight">
        {name ? (
          <>
            {left ? <UserRoundMinus className="w-2.5 h-2.5 shrink-0 text-rose-600" />
              : proposed ? <CircleHelp className="w-2.5 h-2.5 shrink-0 text-amber-500" />
                         : <UserRound className="w-2.5 h-2.5 shrink-0 text-emerald-600" />}
            <span className={`truncate ${left ? "text-rose-700 line-through decoration-rose-400"
                                        : proposed ? "text-amber-700" : "text-emerald-700"}`}>
              {name}
            </span>
          </>
        ) : (
          <>
            <UserRoundX className="w-2.5 h-2.5 shrink-0 text-rose-500" />
            <span className="text-rose-600">No head</span>
          </>
        )}
      </p>

      {/* Said in words, not left to a strike-through nobody decodes. */}
      {left && (
        <p className="mt-0.5 text-[9.5px] font-semibold leading-tight text-rose-700">
          Has left — post is really empty
        </p>
      )}
      {u.head_unknown && (
        <p className="mt-0.5 text-[9.5px] font-semibold leading-tight text-txt-muted">
          Not on the payroll master
        </p>
      )}

      {/* People, posts and the vacancy on one wrapping line: the box is
          small, and three stacked lines of grey is what made the first
          version tall. */}
      <p className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-[9.5px] text-txt-light">
        <span>{u.people} {u.people === 1 ? "person" : "people"}</span>
        {u.posts > 0 && <span>· {u.posts}&nbsp;post{u.posts === 1 ? "" : "s"}</span>}
        {vac > 0 && (
          <span className="inline-flex items-center gap-0.5 rounded bg-amber-100 px-1
                           font-semibold text-amber-800">
            <BriefcaseBusiness className="w-2.5 h-2.5" />
            {vac}&nbsp;vacant
            {typeof u.vacancy_oldest_days === "number" && u.vacancy_oldest_days > 0
              ? ` · ${u.vacancy_oldest_days}d` : ""}
          </span>
        )}
      </p>
    </button>
  );
}

export default function OrgMap({ units, selected, onSelect }: Props) {
  const { roots, childrenOf, maxDepth } = useMemo(() => {
    const ids = new Set(units.map((u) => u.org_unit_id));
    const kids = new Map<number | null, MapUnit[]>();
    units.forEach((u) => {
      // A unit whose parent is missing is a root, not a lost child. Dropping
      // it would make the map quietly smaller than the register.
      const key = u.parent_id !== null && ids.has(u.parent_id) ? u.parent_id : null;
      const list = kids.get(key) ?? [];
      list.push(u);
      kids.set(key, list);
    });
    for (const list of kids.values()) list.sort((a, b) => a.name.localeCompare(b.name));
    const depth = (id: number | null, d = 1): number => {
      const cs = kids.get(id) ?? [];
      return cs.length === 0 ? d : Math.max(...cs.map((c) => depth(c.org_unit_id, d + 1)));
    };
    return { roots: kids.get(null) ?? [], childrenOf: kids, maxDepth: depth(null, 0) };
  }, [units]);

  const Level = ({ parent }: { parent: number | null }) => {
    const cs = childrenOf.get(parent) ?? [];
    if (cs.length === 0) return null;
    return (
      <div className="flex w-full flex-col items-center">
        {/* The spine down from the parent into the tray. Where children wrap
            onto several rows, a drawn rail would span rows it has no
            business spanning, so the tray's own edge does that job. */}
        <span aria-hidden className="h-4 w-px bg-slate-300" />
        <div className="w-full rounded-xl border border-slate-200 bg-slate-50/60 p-2">
          <div className="flex flex-wrap justify-center gap-1.5">
            {cs.map((c) => (
              <div key={c.org_unit_id} className="flex flex-col items-center">
                <Box u={c} selected={selected} onSelect={onSelect} />
                <Level parent={c.org_unit_id} />
              </div>
            ))}
          </div>
        </div>
      </div>
    );
  };

  if (units.length === 0) {
    return <p className="px-4 py-16 text-center text-[13px] text-txt-light">Nothing to draw.</p>;
  }

  return (
    <div className="px-4 pb-5">
      {/* Said out loud rather than left for somebody to infer from a picture
          that looks tidy. Two levels is not an org chart yet. */}
      <div className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg
                      bg-slate-50 px-2.5 py-1.5 text-[10.5px] text-txt-muted">
        <span className="inline-flex items-center gap-1">
          <Building2 className="w-3 h-3" />
          {units.length} units, {maxDepth} level{maxDepth === 1 ? "" : "s"} deep
        </span>
        <span className="inline-flex items-center gap-1">
          <UserRound className="w-2.5 h-2.5 text-emerald-600" /> confirmed
        </span>
        <span className="inline-flex items-center gap-1">
          <CircleHelp className="w-2.5 h-2.5 text-amber-500" /> proposed
        </span>
        <span className="inline-flex items-center gap-1">
          <UserRoundMinus className="w-2.5 h-2.5 text-rose-600" /> has left
        </span>
        <span className="inline-flex items-center gap-1">
          <span className="inline-block h-2.5 w-3.5 rounded border border-dashed border-rose-300" />
          no head
        </span>
        {roots.length > 1 && (
          <span className="font-semibold text-rose-600">
            {roots.length} separate roots — not joined to each other
          </span>
        )}
      </div>

      <div className="flex w-full flex-col items-center gap-5">
        {roots.map((r) => (
          <div key={r.org_unit_id} className="flex w-full flex-col items-center">
            <Box u={r} selected={selected} onSelect={onSelect} root />
            <Level parent={r.org_unit_id} />
          </div>
        ))}
      </div>
    </div>
  );
}
