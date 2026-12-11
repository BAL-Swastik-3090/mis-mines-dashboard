"use client";

/**
 * The organisation the way Outlook and Teams draw it: one person in focus,
 * the line above them, their direct reports below as cards. Click a report
 * and it becomes the focus. Click the chain to go back up.
 *
 * WHY NOT JUST THE TREE. An indented tree shows the whole shape and answers
 * "how big is this". It is poor at the question people actually arrive with
 * — "who does this person work with" — because the answer is spread down a
 * column with everything else between. 131 posts six levels deep is a lot to
 * read past. This view throws away everything that is not the person in
 * front of you, which is the point.
 *
 * Both live behind one button, because they are two readings of the same
 * thing and nobody should have to find them in different places.
 *
 * EVERY CARD SAYS WHAT IT IS, and the four states are not interchangeable:
 *   departed   the payroll master says they have left, and that beats
 *              everything — they are not in the post whatever we record
 *   vacant     nobody at all, with how long it has stood open
 *   proposed   read off the deck, nobody has agreed it (97 of 98)
 *   confirmed  a person said yes (1 of 98)
 */

import React, { useMemo, useState, useEffect } from "react";
import {
  ChevronRight, Home, UserRound, UserRoundX, UserRoundMinus, CircleHelp,
  Users, Clock, CornerLeftUp, Mountain, Plus, Landmark, Pencil,
} from "lucide-react";
import type { ChartPost } from "./PeopleChart";

interface Props {
  posts: ChartPost[];
  onSelect: (unitId: number) => void;
  // Adding is offered from the card because where a post hangs is what makes
  // it meaningful, and you only know that while looking at the chart.
  onAddBranch?: (anchor: { post_id: number; label: string;
                           parent_label: string | null; unit: string },
                 placement: "ABOVE" | "BELOW") => void;
  onEditPost?: (post: ChartPost) => void;
  // Which post to open on. The mine, not the Board -- this is the mine's
  // dashboard, and the company above it should be reachable, not in the way.
  opensOn?: number | null;
}

function initials(name: string) {
  const p = name.replace(/[^A-Za-z ]/g, " ").split(/\s+/).filter(Boolean);
  return ((p[0]?.[0] ?? "") + (p.length > 1 ? p[p.length - 1][0] : "")).toUpperCase() || "?";
}

function state(p: ChartPost) {
  // A body before anything else: it has no person and never will, and
  // "vacant" on a board is simply wrong.
  if (p.is_body) return "body" as const;
  if (!p.person) return "vacant" as const;
  if (p.person_left) return "left" as const;
  // Somebody stationed away from the mine is drawn grey whatever else is true
  // of them: the question the chart is being asked here is "is this one of
  // mine", and for them the answer is no.
  if (p.away_from_mine) return "away" as const;
  if (!p.confirmed) return "proposed" as const;
  return "confirmed" as const;
}

const RING: Record<string, string> = {
  vacant: "border border-dashed border-rose-300 bg-rose-50/40",
  body: "ring-1 ring-slate-300 bg-white",
  left: "ring-1 ring-rose-300 bg-rose-50/50",
  away: "ring-1 ring-slate-200 bg-slate-100/70",
  proposed: "ring-1 ring-amber-200 bg-white",
  confirmed: "ring-1 ring-emerald-200 bg-white",
};
const DOT: Record<string, string> = {
  vacant: "bg-rose-100 text-rose-600", left: "bg-rose-100 text-rose-700",
  body: "bg-slate-100 text-txt-muted",
  away: "bg-slate-200 text-txt-muted",
  proposed: "bg-amber-100 text-amber-800", confirmed: "bg-emerald-100 text-emerald-800",
};
const SCOPE_LABEL: Record<string, string> = {
  CORPORATE: "Corporate", PLANT: "Plant", SHARED: "Shared function", MINE: "",
};

function Card({ p, kids, onOpen, onSelect, fnShown, parentLabel,
                onAdd, onEdit, big = false }: {
  p: ChartPost; kids: number; big?: boolean; fnShown?: boolean;
  parentLabel?: string | null;
  onOpen: (id: number) => void; onSelect: (unitId: number) => void;
  onAdd?: (anchor: { post_id: number; label: string;
                     parent_label: string | null; unit: string },
           placement: "ABOVE" | "BELOW") => void;
  onEdit?: (post: ChartPost) => void;
}) {
  const st = state(p);
  const anchor = {
    post_id: p.post_id, label: p.person ?? p.title,
    parent_label: parentLabel ?? null, unit: p.unit,
  };
  // The handles sit on the edges the lines leave from, which is where
  // somebody reaches for them. They stay invisible until the card is touched
  // so a chart at rest is still a chart and not a control panel.
  const Handle = ({ where }: { where: "ABOVE" | "BELOW" }) => (
    <button type="button" onClick={() => onAdd?.(anchor, where)}
      title={where === "ABOVE" ? "Add a post above this one"
                               : "Add a post below this one"}
      aria-label={where === "ABOVE" ? "Add a post above this one"
                                    : "Add a post below this one"}
      className={`absolute left-1/2 z-10 -translate-x-1/2 grid h-5 w-5 place-items-center
                  rounded-full border border-slate-300 bg-white text-txt-muted opacity-0
                  shadow-sm transition group-hover:opacity-100 focus:opacity-100
                  hover:border-indigo-400 hover:text-indigo-700
                  ${where === "ABOVE" ? "-top-2.5" : "-bottom-2.5"}`}>
      <Plus className="w-3 h-3" />
    </button>
  );
  return (
    <div className={`group relative ${big ? "w-[270px] px-4 py-3" : "w-[196px] px-3 py-2"}
                     rounded-xl text-left ${RING[st]}`}>
      {onAdd && !p.is_body && <Handle where="ABOVE" />}
      {onAdd && <Handle where="BELOW" />}
      {onEdit && (
        <button type="button" onClick={() => onEdit(p)}
          title="Change or remove this post" aria-label="Change or remove this post"
          className="absolute right-1 top-1 z-10 grid h-5 w-5 place-items-center rounded
                     text-txt-light opacity-0 transition group-hover:opacity-100
                     focus:opacity-100 hover:bg-slate-200 hover:text-navy">
          <Pencil className="w-3 h-3" />
        </button>
      )}
      <div className="flex items-start gap-2">
        <span className={`grid shrink-0 place-items-center rounded-full font-bold
                          ${DOT[st]} ${big ? "h-10 w-10 text-[13px]" : "h-7 w-7 text-[11px]"}`}>
          {p.person ? initials(p.person)
            : p.is_body ? <Landmark className={big ? "w-4 h-4" : "w-3.5 h-3.5"} />
                        : <UserRoundX className="w-3.5 h-3.5" />}
        </span>
        <div className="min-w-0 flex-1">
          <button type="button" onClick={() => onSelect(p.org_unit_id)}
                  className="block w-full text-left">
            <p className={`font-bold leading-tight ${big ? "text-[14px]" : "text-[12px]"}
                ${st === "left" ? "text-rose-700 line-through decoration-rose-400"
                : st === "vacant" ? "text-rose-600"
                : st === "away" ? "text-txt-muted" : "text-navy"}`}>
              {p.person ?? (p.is_body ? p.title : "Vacant")}
            </p>
            {/* The title again under a body would be the same word twice. */}
            {!p.is_body && (
              <p className={`leading-tight text-txt-muted ${big ? "text-[11.5px]" : "text-[10.5px]"}`}>
                {p.title}
              </p>
            )}
            {(p.designation || (p.unit !== p.title)) && (
              <p className={`truncate leading-tight text-txt-light
                             ${big ? "text-[10.5px]" : "text-[9.5px]"}`}>
                {[p.designation, p.unit === p.title ? null : p.unit]
                  .filter(Boolean).join(" · ")}
              </p>
            )}
          </button>
        </div>
      </div>

      <div className="mt-1.5 flex flex-wrap items-center gap-1">
        {st === "left" && (
          <span className="rounded bg-rose-100 px-1 text-[9.5px] font-bold text-rose-700">
            has left the company
          </span>
        )}
        {/* Only drawn when the far end is on screen: a dotted line to
            nowhere sends the reader looking for an end that is not there. */}
        {fnShown && p.functional_person && (
          <span className="rounded border border-dashed border-slate-400 px-1
                           text-[9.5px] font-semibold text-txt-muted">
            also answers to {p.functional_person}
          </span>
        )}
        {st === "away" && (
          <span className="rounded bg-slate-200 px-1 text-[9.5px] font-semibold text-txt-muted">
            {p.location ?? "away from the mine"}
          </span>
        )}
        {SCOPE_LABEL[p.unit_scope] && (
          <span className="rounded border border-slate-300 px-1 text-[9.5px]
                           font-semibold text-txt-muted">
            {SCOPE_LABEL[p.unit_scope]}
          </span>
        )}
        {st === "proposed" && (
          <span className="inline-flex items-center gap-0.5 rounded bg-amber-100 px-1
                           text-[9.5px] font-semibold text-amber-800">
            <CircleHelp className="w-2.5 h-2.5" />proposed
          </span>
        )}
        {st === "confirmed" && (
          <span className="inline-flex items-center gap-0.5 rounded bg-emerald-100 px-1
                           text-[9.5px] font-semibold text-emerald-800">
            <UserRound className="w-2.5 h-2.5" />confirmed
          </span>
        )}
        {st === "body" && (
          <span className="rounded bg-slate-100 px-1 text-[9.5px] font-semibold text-txt-muted">
            a body, not a post
          </span>
        )}
        {st === "vacant" && typeof p.vacant_days === "number" && p.vacant_days > 0 && (
          <span className="inline-flex items-center gap-0.5 rounded bg-rose-100 px-1
                           text-[9.5px] font-semibold text-rose-700">
            <Clock className="w-2.5 h-2.5" />{p.vacant_days}d{p.since_is_assumed ? "~" : ""}
          </span>
        )}
        {p.person_unknown && (
          <span className="rounded bg-slate-200 px-1 text-[9.5px] font-bold text-txt-muted">
            not on payroll
          </span>
        )}
        {/* The only control that moves the chart. A card with nobody under it
            says nothing here, so a chip always means "there is more". */}
        {kids > 0 && (
          <button type="button" onClick={() => onOpen(p.post_id)}
            className="ml-auto inline-flex items-center gap-0.5 rounded bg-indigo-50 px-1.5
                       py-[1px] text-[10px] font-bold text-indigo-700 hover:bg-indigo-100">
            <Users className="w-2.5 h-2.5" />{kids}
            <ChevronRight className="w-2.5 h-2.5" />
          </button>
        )}
      </div>
    </div>
  );
}

export default function OrgExplorer({ posts, onSelect, opensOn, onAddBranch,
                                      onEditPost }: Props) {
  const { byId, kids, root, adrift } = useMemo(() => {
    const byId = new Map(posts.map((p) => [p.post_id, p]));
    const kids = new Map<number, ChartPost[]>();
    posts.forEach((p) => {
      const par = p.reports_to_post_id;
      if (par === null || !byId.has(par)) return;
      const l = kids.get(par) ?? [];
      l.push(p);
      kids.set(par, l);
    });
    for (const l of kids.values()) {
      l.sort((a, b) => (a.person ? 0 : 1) - (b.person ? 0 : 1) ||
                       (a.person ?? a.title).localeCompare(b.person ?? b.title));
    }
    // There should be one post hanging off nothing. When there are more --
    // a post saved without a reporting line makes a second -- taking the
    // first in the list is how the whole chart collapses onto a new clerk in
    // Accounts, because the list is ordered by unit name. Take the one that
    // actually holds the organisation instead.
    const size = (id: number): number =>
      (kids.get(id) ?? []).reduce((n, c) => n + 1 + size(c.post_id), 0);
    const adrift = posts.filter((p) => p.reports_to_post_id === null
                                    || !byId.has(p.reports_to_post_id));
    const root = adrift.length > 1
      ? adrift.reduce((best, p) => (size(p.post_id) > size(best.post_id) ? p : best))
      : adrift[0];
    return { byId, kids, root, adrift };
  }, [posts]);

  const [focus, setFocus] = useState<number | null>(null);
  useEffect(() => {
    if (focus !== null) return;
    const start = opensOn != null && byId.has(opensOn) ? opensOn : root?.post_id;
    if (start != null) setFocus(start);
  }, [root, focus, opensOn, byId]);

  const here = focus !== null ? byId.get(focus) : undefined;
  if (!here) {
    return <p className="px-4 py-16 text-center text-[13px] text-txt-light">Nothing to draw.</p>;
  }

  // The line above, root first — the chain is the only way back up, so it is
  // always drawn even when it is long.
  const chain: ChartPost[] = [];
  for (let cur = here.reports_to_post_id; cur != null; ) {
    const p = byId.get(cur);
    if (!p || chain.some((c) => c.post_id === p.post_id)) break;
    chain.unshift(p);
    cur = p.reports_to_post_id;
  }
  const reports = kids.get(here.post_id) ?? [];
  const manager = chain[chain.length - 1];
  // The focus, its manager and its reports are what this screen holds. A
  // dotted line is drawn only to one of these.
  const onScreen = new Set<number>([
    here.post_id, ...reports.map((r) => r.post_id),
    ...(manager ? [manager.post_id] : []),
  ]);
  const fnVisible = (p: ChartPost) =>
    p.functional_reports_to_post_id != null && onScreen.has(p.functional_reports_to_post_id);

  // People whose dotted line lands on this post: they are not reports, and
  // putting them in the same tray would say they are.
  const fnReports = posts.filter((p) => p.functional_reports_to_post_id === here.post_id);

  return (
    <div className="px-4 pb-6">
      {/* Named, not swallowed. A branch the chart cannot reach is still in
          the database and still somebody's post. */}
      {adrift.length > 1 && (
        <div className="mb-3 rounded-lg bg-amber-50 px-3 py-2 text-[11.5px] text-amber-900">
          <strong>{adrift.length - 1} post{adrift.length > 2 ? "s" : ""} not
          connected to the chart.</strong>{" "}
          {adrift.filter((a) => a.post_id !== root.post_id)
                 .map((a) => `${a.title} · ${a.unit}`).join(", ")}
          {" — "}give {adrift.length > 2 ? "them" : "it"} a reporting line and
          {adrift.length > 2 ? " they" : " it"} will be drawn.
        </div>
      )}

      {chain.length > 0 && (
        <div className="mb-3 flex flex-wrap items-center gap-1 text-[11px]">
          <button type="button" onClick={() => root && setFocus(root.post_id)}
                  className="inline-flex items-center gap-1 rounded px-1.5 py-0.5
                             font-semibold text-indigo-600 hover:bg-indigo-50">
            <Home className="w-3 h-3" />Board
          </button>
          {opensOn != null && byId.has(opensOn) && focus !== opensOn && (
            <button type="button" onClick={() => setFocus(opensOn)}
                    className="inline-flex items-center gap-1 rounded px-1.5 py-0.5
                               font-semibold text-indigo-600 hover:bg-indigo-50">
              <Mountain className="w-3 h-3" />The mine
            </button>
          )}
          {chain.map((c) => (
            <React.Fragment key={c.post_id}>
              <ChevronRight className="w-3 h-3 shrink-0 text-txt-light" />
              <button type="button" onClick={() => setFocus(c.post_id)}
                      className="rounded px-1.5 py-0.5 text-txt-muted hover:bg-slate-100 hover:text-navy">
                {c.person ?? c.title}
              </button>
            </React.Fragment>
          ))}
        </div>
      )}

      <div className="flex flex-col items-center">
        {manager && (
          <>
            <button type="button" onClick={() => setFocus(manager.post_id)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border-light
                         bg-white px-3 py-1.5 text-[11.5px] hover:border-indigo-300">
              <CornerLeftUp className="w-3 h-3 text-txt-light" />
              <span className="font-semibold text-navy">{manager.person ?? "Vacant"}</span>
              <span className="text-txt-light">{manager.title}</span>
            </button>
            <span aria-hidden className="h-4 w-px bg-slate-300" />
          </>
        )}

        <Card p={here} kids={reports.length} big fnShown={fnVisible(here)}
              parentLabel={manager ? (manager.person ?? manager.title) : null}
              onAdd={onAddBranch} onEdit={onEditPost}
              onOpen={setFocus} onSelect={onSelect} />

        {reports.length > 0 ? (
          <>
            <span aria-hidden className="h-4 w-px bg-slate-300" />
            <div className="w-full rounded-xl border border-slate-200 bg-slate-50/60 p-2.5">
              <p className="mb-2 px-0.5 text-[10.5px] font-semibold uppercase
                            tracking-wide text-txt-light">
                {reports.length} reporting to {here.person ?? here.title}
              </p>
              <div className="flex flex-wrap justify-center gap-2">
                {reports.map((r) => (
                  <Card key={r.post_id} p={r} kids={(kids.get(r.post_id) ?? []).length}
                        fnShown={fnVisible(r)}
                        parentLabel={here.person ?? here.title}
                        onAdd={onAddBranch} onEdit={onEditPost}
                        onOpen={setFocus} onSelect={onSelect} />
                ))}
              </div>
            </div>
          </>
        ) : (
          <p className="mt-4 text-[11.5px] text-txt-light">
            Nobody reports to this post.
          </p>
        )}

        {/* Kept apart from the reports above, and dashed, because these people
            answer here for how the work is done and to somebody else for
            their day. Folding them in would state a line that does not exist. */}
        {fnReports.length > 0 && (
          <div className="mt-4 w-full rounded-xl border border-dashed border-slate-300
                          bg-white p-2.5">
            <p className="mb-2 px-0.5 text-[10.5px] font-semibold uppercase
                          tracking-wide text-txt-light">
              {fnReports.length} answering functionally — their departmental line
              is elsewhere
            </p>
            <div className="flex flex-wrap justify-center gap-2">
              {fnReports.map((r) => (
                <Card key={`fn${r.post_id}`} p={r}
                      kids={(kids.get(r.post_id) ?? []).length}
                      onEdit={onEditPost}
                      onOpen={setFocus} onSelect={onSelect} />
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
