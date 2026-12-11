"use client";

/**
 * The organisation chart as PEOPLE, which is what anybody means by the words.
 *
 * The department map answers "what departments are there". This answers "who
 * reports to whom", which needs org_post — seven levels and 145 posts since
 * the structure deck went in, against the two levels org_unit will ever have.
 *
 * OPENS ONE BRANCH AT A TIME. 145 nodes expanded at once is a wall nobody
 * reads, and nesting seven trays deep leaves the bottom ones a few pixels
 * wide. So it starts at the top two levels — the site head and the thirty
 * department heads — and a branch opens when you ask for it. The count of
 * what is hidden sits on the node, because a collapsed branch with no number
 * on it is indistinguishable from a leaf, and then people stop clicking.
 *
 * EVERY STATE A NODE CAN BE IN IS DRAWN DIFFERENTLY, deliberately:
 *   vacant      nobody in the post, dashed, with how long it has stood open
 *   departed    the payroll master says they have left — outranks everything
 *               else, because they are not in the post whatever we record
 *   proposed    read off the deck and nobody has agreed it (80 of 104)
 *   confirmed   a person said yes (1 of 104)
 * A chart that draws all four the same way is worse than a list, because it
 * looks settled.
 */

import React, { useMemo, useState, useCallback } from "react";
import {
  ChevronRight, ChevronDown, UserRound, UserRoundX, UserRoundMinus,
  CircleHelp, Clock, Users, Landmark,
} from "lucide-react";

export interface ChartPost {
  post_id: number; title: string; post_type: string;
  reports_to_post_id: number | null;
  // The dotted line. Who sets how the work is done, when that is somebody
  // other than the departmental manager. Never recursed into when building
  // the tree -- following both lines does not give you a tree.
  functional_reports_to_post_id: number | null;
  functional_person: string | null;
  functional_title: string | null;
  org_unit_id: number; unit: string; unit_code: string;
  // Which arm of the company the UNIT belongs to, and -- separately -- whether
  // the PERSON is stationed somewhere other than the mine. A corporate unit
  // full of mine-based staff and a mine department staffed from Balasore are
  // both real here, so one flag could not carry both.
  unit_scope: "MINE" | "PLANT" | "CORPORATE" | "SHARED";
  away_from_mine: boolean;
  emp_id: string | null; person: string | null;
  person_left: boolean; person_unknown: boolean;
  designation: string | null; location: string | null;
  confirmed: boolean; source: string | null;
  // A board or a committee: held collectively, so empty is normal and it is
  // never drawn as a vacancy.
  is_body: boolean;
  vacant_days: number | null; since_is_assumed: boolean | null;
}

interface Props {
  posts: ChartPost[];
  selected: number | null;
  onSelect: (unitId: number) => void;
}

const TYPE_LABEL: Record<string, string> = {
  SITE_HEAD: "Site", DEPARTMENT_HEAD: "Department", FUNCTIONAL_HEAD: "Function",
  SECTION_INCHARGE: "Section", MATERIAL_CUSTODIAN: "Custodian", MEMBER: "",
};

export default function PeopleChart({ posts, selected, onSelect }: Props) {
  const { roots, kids, descendants, main } = useMemo(() => {
    const ids = new Set(posts.map((p) => p.post_id));
    const kids = new Map<number | null, ChartPost[]>();
    posts.forEach((p) => {
      const key = p.reports_to_post_id !== null && ids.has(p.reports_to_post_id)
        ? p.reports_to_post_id : null;
      const list = kids.get(key) ?? [];
      list.push(p);
      kids.set(key, list);
    });
    for (const l of kids.values()) {
      // A post with somebody in it before an empty one, then by name: a
      // column of "Vacant" at the top reads as a dead department.
      l.sort((a, b) =>
        (a.person ? 0 : 1) - (b.person ? 0 : 1) ||
        (a.person ?? a.title).localeCompare(b.person ?? b.title));
    }
    // How many sit under each node, so a closed branch can say so.
    const descendants = new Map<number, number>();
    const count = (id: number): number => {
      if (descendants.has(id)) return descendants.get(id)!;
      const n = (kids.get(id) ?? []).reduce((s, c) => s + 1 + count(c.post_id), 0);
      descendants.set(id, n);
      return n;
    };
    posts.forEach((p) => count(p.post_id));
    // The tree draws every root, so a disconnected post does appear here --
    // but silently, as a second top, which reads as a second organisation.
    const roots = kids.get(null) ?? [];
    const main = roots.reduce<ChartPost | null>(
      (best, r) => (!best || (descendants.get(r.post_id) ?? 0)
                           > (descendants.get(best.post_id) ?? 0) ? r : best), null);
    return { roots, kids, descendants, main };
  }, [posts]);

  // Open to the department heads, closed below. Anything deeper is a click.
  const [open, setOpen] = useState<Set<number>>(() => new Set(roots.map((r) => r.post_id)));
  const toggle = useCallback((id: number) => setOpen((s) => {
    const n = new Set(s);
    n.has(id) ? n.delete(id) : n.add(id);
    return n;
  }), []);

  const expandAll = () => setOpen(new Set(posts.map((p) => p.post_id)));
  const collapseAll = () => setOpen(new Set(roots.map((r) => r.post_id)));

  const Node = ({ p, depth }: { p: ChartPost; depth: number }) => {
    const cs = kids.get(p.post_id) ?? [];
    const isOpen = open.has(p.post_id);
    const under = descendants.get(p.post_id) ?? 0;
    const left = Boolean(p.person) && p.person_left;
    const proposed = Boolean(p.person) && !left && !p.confirmed;

    return (
      <div className="relative">
        <div
          className={`group flex items-start gap-1.5 rounded-md py-[3px] pr-2 transition
                      ${selected === p.org_unit_id ? "bg-indigo-50/70" : "hover:bg-slate-50"}`}
          style={{ paddingLeft: `${depth * 17 + 4}px` }}
        >
          {cs.length > 0 ? (
            <button type="button" onClick={() => toggle(p.post_id)}
              aria-label={isOpen ? "Collapse" : "Expand"}
              className="mt-[1px] shrink-0 rounded text-txt-light hover:text-navy">
              {isOpen ? <ChevronDown className="w-3.5 h-3.5" />
                      : <ChevronRight className="w-3.5 h-3.5" />}
            </button>
          ) : <span className="w-3.5 shrink-0" />}

          <button type="button" onClick={() => onSelect(p.org_unit_id)}
                  className="min-w-0 flex-1 text-left">
            <span className="flex flex-wrap items-baseline gap-x-1.5">
              {p.person ? (
                <>
                  {left ? <UserRoundMinus className="w-3 h-3 shrink-0 text-rose-600" />
                    : proposed ? <CircleHelp className="w-3 h-3 shrink-0 text-amber-500" />
                               : <UserRound className="w-3 h-3 shrink-0 text-emerald-600" />}
                  <span className={`text-[12.5px] font-semibold
                    ${left ? "text-rose-700 line-through decoration-rose-400"
                      : p.away_from_mine ? "text-txt-muted" : "text-navy"}`}>
                    {p.person}
                  </span>
                </>
              ) : p.is_body ? (
                <>
                  <Landmark className="w-3 h-3 shrink-0 text-txt-muted" />
                  <span className="text-[12.5px] font-semibold text-navy">{p.title}</span>
                </>
              ) : (
                <>
                  <UserRoundX className="w-3 h-3 shrink-0 text-rose-500" />
                  <span className="text-[12.5px] font-semibold text-rose-600">Vacant</span>
                </>
              )}

              {!p.is_body && <span className="text-[11.5px] text-txt-muted">{p.title}</span>}

              {TYPE_LABEL[p.post_type] && (
                <span className="rounded bg-slate-100 px-1 text-[9.5px] font-semibold
                                 uppercase tracking-wide text-txt-light">
                  {TYPE_LABEL[p.post_type]}
                </span>
              )}
              {left && (
                <span className="rounded bg-rose-100 px-1 text-[9.5px] font-bold text-rose-700">
                  has left
                </span>
              )}
              {p.functional_person && (
                <span className="rounded border border-dashed border-slate-400 px-1
                                 text-[9.5px] font-semibold text-txt-muted">
                  also answers to {p.functional_person}
                </span>
              )}
              {p.away_from_mine && !left && (
                <span className="rounded bg-slate-200 px-1 text-[9.5px] font-semibold text-txt-muted">
                  {p.location ?? "not at the mine"}
                </span>
              )}
              {p.person_unknown && (
                <span className="rounded bg-slate-200 px-1 text-[9.5px] font-bold text-txt-muted">
                  not on payroll
                </span>
              )}
              {proposed && (
                <span className="rounded bg-amber-100 px-1 text-[9.5px] font-semibold text-amber-800">
                  proposed
                </span>
              )}
              {!p.person && !p.is_body && typeof p.vacant_days === "number" && p.vacant_days > 0 && (
                <span className="inline-flex items-center gap-0.5 rounded bg-rose-50 px-1
                                 text-[9.5px] font-semibold text-rose-700">
                  <Clock className="w-2.5 h-2.5" />
                  {p.vacant_days}d{p.since_is_assumed ? "~" : ""}
                </span>
              )}
              {!isOpen && under > 0 && (
                <span className="inline-flex items-center gap-0.5 rounded bg-indigo-50 px-1
                                 text-[9.5px] font-semibold text-indigo-700">
                  <Users className="w-2.5 h-2.5" />{under}
                </span>
              )}
            </span>
            {(p.designation || p.unit !== p.title) && (
              <span className="block truncate text-[10.5px] text-txt-light">
                {[p.designation, p.unit === p.title ? null : p.unit, p.location]
                  .filter(Boolean).join(" · ")}
              </span>
            )}
          </button>
        </div>

        {isOpen && cs.map((c) => <Node key={c.post_id} p={c} depth={depth + 1} />)}
      </div>
    );
  };

  if (posts.length === 0) {
    return <p className="px-4 py-16 text-center text-[13px] text-txt-light">Nothing to draw.</p>;
  }

  return (
    <div className="pb-4">
      {roots.length > 1 && main && (
        <div className="mx-4 mt-2 rounded-lg bg-amber-50 px-3 py-2 text-[11.5px]
                        text-amber-900">
          <strong>{roots.length - 1} post{roots.length > 2 ? "s" : ""} not connected
          to the chart</strong> — shown below as {roots.length > 2 ? "extra tops"
          : "a second top"}, which is not what {roots.length > 2 ? "they are" : "it is"}.
          Give {roots.length > 2 ? "them" : "it"} a reporting line.
        </div>
      )}
      <div className="mb-1 flex flex-wrap items-center gap-x-3 gap-y-1 border-b
                      border-border-light px-4 py-2 text-[10.5px] text-txt-muted">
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
          <UserRoundX className="w-2.5 h-2.5 text-rose-500" /> vacant
        </span>
        {/* ~ marks a vacancy date that is a stand-in. Every one is, today. */}
        <span className="inline-flex items-center gap-1">
          <span className="h-2 w-2 rounded-sm bg-slate-300" /> not stationed at the mine
        </span>
        <span className="inline-flex items-center gap-1">
          <span className="w-3 border-t border-dashed border-slate-400" /> functional line
        </span>
        <span className="text-txt-light">~ means the date is a stand-in</span>
        <span className="ml-auto inline-flex gap-1.5">
          <button type="button" onClick={expandAll}
                  className="rounded px-1.5 py-0.5 font-semibold text-indigo-600 hover:bg-indigo-50">
            Open all
          </button>
          <button type="button" onClick={collapseAll}
                  className="rounded px-1.5 py-0.5 font-semibold text-txt-muted hover:bg-slate-100">
            Close all
          </button>
        </span>
      </div>

      <div className="max-h-[680px] overflow-y-auto scrollbar-thin px-2 pt-1">
        {roots.map((r) => <Node key={r.post_id} p={r} depth={0} />)}
      </div>
    </div>
  );
}
