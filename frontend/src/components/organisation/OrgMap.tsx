"use client";

/**
 * The organisation drawn as a chart rather than listed as rows.
 *
 * WHAT THIS WILL SHOW YOU, AND IT IS NOT FLATTERING. The structure in the
 * database is two levels deep: one site, and every department hanging
 * straight off it. Every post on file is "Head of <department>". So the map
 * is a wide, shallow fan — which is not a drawing problem, it is the drawing
 * telling the truth about the data. The structure deck of 08-12-2026 has five
 * levels and roughly a hundred posts; the platform has two levels and thirty.
 *
 * That is the argument for loading the deck, and a picture makes it in a way
 * a paragraph cannot. So the map is built to be honest about thin data rather
 * than to flatter it:
 *
 *   * A department with nobody at its head is drawn with a dashed edge, not
 *     left blank. An empty box is a question; a missing box is invisible.
 *   * A head who is only PROPOSED is marked as proposed. Nothing on this site
 *     is confirmed yet — 23 proposed, 0 confirmed — and a map that painted
 *     those as settled would be the most convincing wrong thing on the
 *     platform.
 *   * A unit that is its own root is drawn as its own root. Effluent
 *     Treatment Plant is parented to nothing, so it floats beside the site
 *     instead of under it. That is a data fault, and keeping it in a list is
 *     how it survived this long.
 */

import React, { useMemo } from "react";
import { Building2, UserRound, UserRoundX, CircleHelp, BriefcaseBusiness,
         UserRoundMinus } from "lucide-react";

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

/** One box. Kept narrow enough that a wide fan still fits without scrolling
 *  sideways, which is the shape this data actually makes. */
function Box({ u, selected, onSelect }: { u: MapUnit } & Omit<Props, "units">) {
  const name = u.head_name ?? u.proposed_head?.name ?? null;
  // Someone the payroll says has left is not in the post, whatever the
  // register still records -- so that outranks "proposed" on the box.
  const left = Boolean(name) && Boolean(u.head_left);
  const proposed = Boolean(name) && !left && !u.head_confirmed;
  const isSel = selected === u.org_unit_id;

  return (
    <button
      type="button"
      onClick={() => onSelect(u.org_unit_id)}
      title={`${u.name} — ${name
        ? left ? `${name} (has left the company)`
        : proposed ? `${name} (proposed)` : name
        : "no head recorded"}`}
      className={`w-[168px] shrink-0 rounded-xl px-3 py-2.5 text-left transition
                  ${isSel ? "ring-2 ring-indigo-400 bg-indigo-50/60"
                          : name ? "ring-1 ring-slate-200 bg-white hover:ring-indigo-300"
                                 : "border-2 border-dashed border-rose-200 bg-rose-50/40 hover:border-rose-300"}`}
    >
      <p className="text-[12px] font-bold text-navy leading-tight line-clamp-2">{u.name}</p>
      <p className="mt-1 flex items-center gap-1 text-[10.5px] leading-tight">
        {name ? (
          <>
            {left ? <UserRoundMinus className="w-3 h-3 shrink-0 text-rose-600" />
              : proposed
                ? <CircleHelp className="w-3 h-3 shrink-0 text-amber-500" />
                : <UserRound className="w-3 h-3 shrink-0 text-emerald-600" />}
            <span className={`truncate ${left ? "text-rose-700 line-through decoration-rose-400"
                                              : proposed ? "text-amber-700" : "text-emerald-700"}`}>
              {name}{left ? "" : proposed ? " · proposed" : ""}
            </span>
          </>
        ) : (
          <>
            <UserRoundX className="w-3 h-3 shrink-0 text-rose-500" />
            <span className="text-rose-600">No head</span>
          </>
        )}
      </p>
      <p className="mt-1 text-[10.5px] text-txt-light">
        {u.people} {u.people === 1 ? "person" : "people"}
        {u.posts > 0 ? ` · ${u.posts} post${u.posts === 1 ? "" : "s"}` : ""}
      </p>
      {left && (
        <p className="mt-1 rounded bg-rose-50 px-1.5 py-0.5 text-[10px]
                      font-semibold text-rose-700">
          Has left — post is really empty
        </p>
      )}
      {u.head_unknown && (
        <p className="mt-1 rounded bg-slate-100 px-1.5 py-0.5 text-[10px]
                      font-semibold text-txt-muted">
          Not on the payroll master
        </p>
      )}
      {/* The count says there is a gap. The age is what makes anybody act on
          it, so it is on the box rather than a tab away. */}
      {(u.vacancies ?? 0) > 0 && (
        <p className="mt-1 flex items-center gap-1 rounded bg-amber-50 px-1.5 py-0.5
                      text-[10px] font-semibold text-amber-700">
          <BriefcaseBusiness className="w-3 h-3 shrink-0" />
          {u.vacancies} vacant
          {typeof u.vacancy_oldest_days === "number" && u.vacancy_oldest_days > 0
            ? ` · ${u.vacancy_oldest_days}d` : ""}
        </p>
      )}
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
      <div className="relative pt-6">
        {/* The spine down from the parent, and the rail joining this row. */}
        <span aria-hidden className="absolute left-1/2 top-0 h-6 w-px -translate-x-1/2 bg-slate-300" />
        {cs.length > 1 && (
          <span aria-hidden className="absolute top-6 h-px bg-slate-300"
                style={{ left: "84px", right: "84px" }} />
        )}
        <div className="flex flex-wrap justify-center gap-x-3 gap-y-6">
          {cs.map((c) => (
            <div key={c.org_unit_id} className="flex flex-col items-center">
              <span aria-hidden className="h-3 w-px bg-slate-300" />
              <Box u={c} selected={selected} onSelect={onSelect} />
              <Level parent={c.org_unit_id} />
            </div>
          ))}
        </div>
      </div>
    );
  };

  if (units.length === 0) {
    return <p className="px-4 py-16 text-center text-[13px] text-txt-light">Nothing to draw.</p>;
  }

  return (
    <div className="overflow-x-auto scrollbar-thin px-4 pb-6">
      {/* Said out loud rather than left for somebody to infer from a picture
          that looks tidy. Two levels is not an org chart yet. */}
      <div className="sticky left-0 mb-4 flex flex-wrap items-center gap-x-4 gap-y-1
                      rounded-lg bg-slate-50 px-3 py-2 text-[11px] text-txt-muted">
        <span className="inline-flex items-center gap-1.5">
          <Building2 className="w-3.5 h-3.5" />
          {units.length} units, {maxDepth} level{maxDepth === 1 ? "" : "s"} deep
        </span>
        <span className="inline-flex items-center gap-1.5">
          <UserRound className="w-3 h-3 text-emerald-600" /> head confirmed
        </span>
        <span className="inline-flex items-center gap-1.5">
          <CircleHelp className="w-3 h-3 text-amber-500" /> proposed, nobody has agreed it yet
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block h-3 w-4 rounded border-2 border-dashed border-rose-300" />
          no head at all
        </span>
        <span className="inline-flex items-center gap-1.5">
          <UserRoundMinus className="w-3 h-3 text-rose-600" /> has left the company
        </span>
        {roots.length > 1 && (
          <span className="font-semibold text-rose-600">
            {roots.length} separate roots — these are not joined to each other
          </span>
        )}
      </div>

      <div className="flex min-w-max flex-col items-center gap-10">
        {roots.map((r) => (
          <div key={r.org_unit_id} className="flex flex-col items-center">
            <Box u={r} selected={selected} onSelect={onSelect} />
            <Level parent={r.org_unit_id} />
          </div>
        ))}
      </div>
    </div>
  );
}
