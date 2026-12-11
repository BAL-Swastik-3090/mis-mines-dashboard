"use client";

/**
 * The chart as you would put it on a wall or a slide.
 *
 * Explore and the tree are working views: they carry proposed, confirmed,
 * vacancy ages, payroll flags — everything you need while you are deciding
 * what is true. None of that belongs in front of a room. A chart shown to
 * people is a statement about the organisation, and an audience reading
 * "proposed" on forty boxes learns nothing except that the chart is unfinished.
 *
 * So this view draws names, posts and lines, and nothing else. A vacancy still
 * shows, because an empty post IS the organisation as it stands and hiding it
 * would be the one dishonest omission.
 *
 * TWO KINDS OF LINE. Solid is the departmental line: who runs your day. Dotted
 * is the functional line: who sets how the work is done. A dotted line is only
 * drawn when both ends are on screen — a dotted line to nowhere is worse than
 * no line, because the reader goes looking for the other end.
 */

import React, { useMemo, useState } from "react";
import { Minus, Plus, Printer, X } from "lucide-react";
import type { ChartPost } from "./PeopleChart";

interface Props {
  posts: ChartPost[];
  rootId: number | null;
  onClose: () => void;
}

function initials(name: string) {
  const p = name.replace(/[^A-Za-z ]/g, " ").split(/\s+/).filter(Boolean);
  return ((p[0]?.[0] ?? "") + (p.length > 1 ? p[p.length - 1][0] : "")).toUpperCase() || "?";
}

export default function PresentationChart({ posts, rootId, onClose }: Props) {
  const [depth, setDepth] = useState(2);

  const { byId, kids, root } = useMemo(() => {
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
    const root = (rootId != null && byId.get(rootId))
      || posts.find((p) => p.reports_to_post_id === null || !byId.has(p.reports_to_post_id));
    return { byId, kids, root };
  }, [posts, rootId]);

  // Which posts this view is actually drawing, so a dotted line can be tested
  // against it rather than drawn into empty space.
  const shown = useMemo(() => {
    const out = new Set<number>();
    const walk = (p: ChartPost, d: number) => {
      out.add(p.post_id);
      if (d >= depth) return;
      (kids.get(p.post_id) ?? []).forEach((c) => walk(c, d + 1));
    };
    if (root) walk(root, 0);
    return out;
  }, [root, kids, depth]);

  if (!root) {
    return <p className="p-16 text-center text-[13px] text-txt-light">Nothing to draw.</p>;
  }

  const Box = ({ p, lead = false }: { p: ChartPost; lead?: boolean }) => {
    const fnId = p.functional_reports_to_post_id;
    const fnShown = fnId != null && shown.has(fnId);
    return (
      <div className={`relative rounded-lg bg-white px-3 py-2 text-center shadow-sm
                       ${lead ? "min-w-[210px] border-2 border-navy"
                              : "min-w-[160px] border border-slate-300"}
                       ${!p.person && !p.is_body ? "border-dashed" : ""}`}>
        {p.is_body ? (
          <p className={`font-bold leading-tight text-navy ${lead ? "text-[13px]" : "text-[11.5px]"}`}>
            {p.title}
          </p>
        ) : p.person ? (
          <>
            <div className="mx-auto mb-1 grid h-8 w-8 place-items-center rounded-full
                            bg-slate-100 text-[11px] font-bold text-navy print:hidden">
              {initials(p.person)}
            </div>
            <p className={`font-bold leading-tight text-navy ${lead ? "text-[13px]" : "text-[11.5px]"}`}>
              {p.person}
            </p>
          </>
        ) : (
          <p className={`font-bold leading-tight text-txt-muted ${lead ? "text-[13px]" : "text-[11.5px]"}`}>
            Vacant
          </p>
        )}
        {!p.is_body && (
          <p className={`leading-tight text-txt-muted ${lead ? "text-[11px]" : "text-[10px]"}`}>
            {p.title}
          </p>
        )}
        {p.designation && (
          <p className="text-[9.5px] leading-tight text-txt-light">{p.designation}</p>
        )}
        {/* Named, not just dashed: a legend at the bottom of a slide is read
            by nobody, and the line's meaning has to survive a photograph. */}
        {fnShown && (
          <p className="mt-1 border-t border-dashed border-slate-400 pt-1
                        text-[9px] leading-tight text-txt-light">
            also answers to {byId.get(fnId!)?.person ?? byId.get(fnId!)?.title}
          </p>
        )}
      </div>
    );
  };

  const Level = ({ p, d }: { p: ChartPost; d: number }) => {
    const cs = d < depth ? (kids.get(p.post_id) ?? []) : [];
    const hidden = d >= depth ? (kids.get(p.post_id) ?? []).length : 0;
    return (
      <div className="flex flex-col items-center">
        <Box p={p} lead={d === 0} />
        {hidden > 0 && (
          <span className="mt-0.5 text-[9px] text-txt-light">+{hidden} below</span>
        )}
        {cs.length > 0 && (
          <>
            <span aria-hidden className="h-4 w-px bg-slate-400" />
            <div className="flex items-start gap-3 border-t border-slate-400 pt-4">
              {cs.map((c) => (
                <div key={c.post_id} className="relative flex flex-col items-center">
                  <span aria-hidden className="absolute -top-4 h-4 w-px bg-slate-400" />
                  <Level p={c} d={d + 1} />
                </div>
              ))}
            </div>
          </>
        )}
      </div>
    );
  };

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-white">
      <div className="flex shrink-0 items-center gap-3 border-b border-border-light
                      px-5 py-2.5 print:hidden">
        <div className="min-w-0">
          <p className="text-[13px] font-bold text-navy">
            {root.person ?? root.title}
          </p>
          <p className="text-[11px] text-txt-muted">
            {root.title} · {shown.size} posts shown
          </p>
        </div>
        <span className="ml-auto inline-flex items-center gap-1 rounded-lg bg-slate-100 p-0.5">
          <button type="button" onClick={() => setDepth((d) => Math.max(1, d - 1))}
                  aria-label="Fewer levels"
                  className="rounded-md px-2 py-1 text-txt-muted hover:bg-white hover:text-navy">
            <Minus className="w-3.5 h-3.5" />
          </button>
          <span className="px-1 text-[11.5px] font-semibold text-navy">
            {depth + 1} levels
          </span>
          <button type="button" onClick={() => setDepth((d) => Math.min(7, d + 1))}
                  aria-label="More levels"
                  className="rounded-md px-2 py-1 text-txt-muted hover:bg-white hover:text-navy">
            <Plus className="w-3.5 h-3.5" />
          </button>
        </span>
        <button type="button" onClick={() => window.print()}
                className="inline-flex items-center gap-1 rounded-lg border border-border-light
                           px-2.5 py-1.5 text-[11.5px] font-semibold text-txt-muted
                           hover:border-indigo-300 hover:text-navy">
          <Printer className="w-3.5 h-3.5" />Print
        </button>
        <button type="button" onClick={onClose}
                className="inline-flex items-center gap-1 rounded-lg bg-navy px-2.5 py-1.5
                           text-[11.5px] font-semibold text-white hover:bg-navy/90">
          <X className="w-3.5 h-3.5" />Close
        </button>
      </div>

      <div className="flex-1 overflow-auto p-8">
        <div className="mx-auto w-max">
          <Level p={root} d={0} />
        </div>
      </div>
    </div>
  );
}
