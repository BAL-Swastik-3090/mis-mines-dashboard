"use client";
/**
 * Profit pyramid — "if we complete these projects, this is what the company
 * gains, and this is who delivers it".
 *
 *   apex      total profit gain, ₹ Cr a year, under the champion (Chief of Mines)
 *   level 2   each 1st-line KAM's share
 *   level 3   each 2nd-line KAM's share under them
 *   base      the projects themselves
 *
 * Every rupee is a project's own saving step (Committed = its short-term
 * target, Identified = its long-term target), computed on the server from
 * the LCM and AMIRA. Nothing here is a figure of its own: each block is the
 * sum of the blocks beneath it. Rows that restate tonnes the LCM already
 * prices (ore attainment) and non-financial rows sit on the base, greyed,
 * and are not added upward.
 */
import { useMemo, useState } from "react";
import { Crown, Triangle } from "lucide-react";
import type { PortfolioProject } from "./ProjectTrendPanel";
import { COL, ChartNote, fmt } from "./shared";

export type PyramidFocus = { first?: string; second?: string; key?: string } | null;
type Basis = "committed" | "identified";

const BELT_DOT: Record<string, string> = { "Black Belt": COL.violet, "Green Belt": COL.success, Kaizen: COL.warning };
/** Band colours, apex to base. */
const BAND = ["#c8960c", "#1a2744", "#2c4a7c", "#e8eef8"];

/** ₹ lakh a month -> ₹ crore a year. */
const cr = (lakhMonth: number) => (lakhMonth * 12) / 100;

export const firstKey = (p: PortfolioProject) =>
  p.kam_first?.name ?? `Vacant — ${p.kam_first?.title ?? "no 1st-line role"}`;
export const secondKey = (p: PortfolioProject) =>
  p.kam_second?.name ?? (p.kam_second?.vacant ? `Vacant — ${p.kam_second.title}` : "Head leads directly");

function value(p: PortfolioProject, basis: Basis): number | null {
  if (!p.savings || p.overlaps) return null;
  return Math.max(p.savings[basis] ?? 0, 0);
}

interface Node { name: string; title?: string | null; lakh: number; n: number; vacant: boolean }

function Block({ node, dark, active, dim, onClick, small }: {
  node: Node; dark: boolean; active: boolean; dim: boolean; onClick: () => void; small?: boolean;
}) {
  return (
    <button type="button" onClick={onClick} title={`${node.name}${node.title ? ` · ${node.title}` : ""}\n${node.n} project${node.n === 1 ? "" : "s"} · ₹${fmt(node.lakh, 1)} L a month`}
            className={`rounded-lg px-2.5 py-1.5 text-center leading-tight transition ring-offset-1
                        ${dark ? "bg-white/10 text-white hover:bg-white/20" : "bg-white text-navy shadow-sm hover:shadow"}
                        ${active ? "ring-2 ring-gold" : ""} ${dim ? "opacity-35" : ""}`}>
      <div className={`font-semibold ${small ? "text-[11.5px]" : "text-[12.5px]"} ${node.vacant ? (dark ? "text-rose-200" : "text-danger") : ""}`}>
        {node.name}
      </div>
      {node.title && <div className={`text-[10.5px] ${dark ? "text-white/70" : "text-txt-muted"}`}>{node.title}</div>}
      <div className={`font-mono font-bold ${small ? "text-[12px]" : "text-[13.5px]"} ${dark ? "text-[#f5c451]" : "text-gold-dark"}`}>
        ₹{fmt(cr(node.lakh), 2)} Cr
      </div>
      <div className={`text-[10px] ${dark ? "text-white/60" : "text-txt-light"}`}>{node.n} project{node.n === 1 ? "" : "s"}</div>
    </button>
  );
}

export default function ProfitPyramid({ projects, champion, championRole, focus, onFocus }: {
  projects: PortfolioProject[]; champion: string | null; championRole: string | null;
  focus: PyramidFocus; onFocus: (f: PyramidFocus) => void;
}) {
  const [basis, setBasis] = useState<Basis>("committed");

  const tree = useMemo(() => {
    const firsts = new Map<string, Node & { seconds: Map<string, Node & { projects: PortfolioProject[] }> }>();
    let total = 0, counted = 0;
    for (const p of projects) {
      const v = value(p, basis) ?? 0;
      const fk = firstKey(p), sk = secondKey(p);
      if (!firsts.has(fk)) firsts.set(fk, { name: fk, title: p.kam_first?.title, lakh: 0, n: 0,
        vacant: !p.kam_first?.name, seconds: new Map() });
      const f = firsts.get(fk)!;
      if (!f.seconds.has(sk)) f.seconds.set(sk, { name: sk, title: p.kam_second?.title ?? null, lakh: 0, n: 0,
        vacant: !!p.kam_second?.vacant, projects: [] });
      const s = f.seconds.get(sk)!;
      f.lakh += v; f.n += 1; s.lakh += v; s.n += 1; s.projects.push(p);
      total += v;
      if (value(p, basis) != null) counted += 1;
    }
    const list = [...firsts.values()].sort((a, b) => b.lakh - a.lakh);
    for (const f of list) {
      f.seconds = new Map([...f.seconds.entries()].sort((a, b) => b[1].lakh - a[1].lakh));
      for (const s of f.seconds.values()) s.projects.sort((a, b) => (value(b, basis) ?? -1) - (value(a, basis) ?? -1));
    }
    return { list, total, counted };
  }, [projects, basis]);

  const inFocus = (p: PortfolioProject) =>
    !focus || ((!focus.first || firstKey(p) === focus.first) && (!focus.second || secondKey(p) === focus.second)
               && (!focus.key || p.key === focus.key));
  const toggle = (f: PyramidFocus) =>
    onFocus(focus && JSON.stringify(focus) === JSON.stringify(f) ? null : f);

  const seconds = tree.list.flatMap((f) => [...f.seconds.values()].map((s) => ({ f, s })));
  const base = seconds.flatMap(({ f, s }) => s.projects.map((p) => ({ f, s, p })));
  const largest = tree.list[0];
  const skipped = projects.filter((p) => value(p, basis) == null);

  // A pyramid of four bands. Each band is a slice of one triangle, so its top
  // edge is narrower than its bottom; the content sits inside the top width.
  const N = 4;
  const band = (i: number) => {
    const top = ((i + 0.55) / (N + 0.55)) * 100, bot = ((i + 1.55) / (N + 0.55)) * 100;
    const inT = (100 - top) / 2, inB = (100 - bot) / 2;
    return { clip: `polygon(${inT}% 0, ${100 - inT}% 0, ${100 - inB}% 100%, ${inB}% 100%)`, pad: `${inT + 1}%` };
  };

  return (
    <div className="mt-4 rounded-xl border border-border-light p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-[13px] font-semibold text-navy">
          <Triangle size={15} className="text-gold" /> Profit pyramid — what completing these projects is worth, and who delivers it
        </div>
        <div className="inline-flex rounded-lg border border-border p-0.5 text-[12px]" role="group" aria-label="Profit basis">
          {([["committed", "Short-term target"], ["identified", "Full potential (long-term)"]] as const).map(([k, l]) => (
            <button key={k} type="button" onClick={() => setBasis(k)}
                    className={`rounded-md px-2.5 py-1 font-medium ${basis === k ? "bg-navy text-white" : "text-navy hover:bg-bg-light"}`}>
              {l}
            </button>
          ))}
        </div>
      </div>

      <div className="mt-3 space-y-1.5">
        {/* Apex — the company */}
        <div className="relative min-h-[96px] flex items-center justify-center" style={{ clipPath: band(0).clip, background: BAND[0] }}>
          <button type="button" onClick={() => onFocus(null)} className="text-center text-white px-2 py-2"
                  title="Show every project">
            <div className="flex items-center justify-center gap-1 text-[10.5px] font-semibold uppercase tracking-wide text-white/85">
              <Crown size={12} /> Profit gain
            </div>
            <div className="font-mono text-[20px] font-bold leading-none">₹{fmt(cr(tree.total), 2)} Cr</div>
            <div className="text-[10.5px] text-white/85">a year · ₹{fmt(tree.total, 1)} L a month</div>
            <div className="mt-0.5 text-[10.5px] text-white/90">Champion: <b>{champion ?? "—"}</b></div>
          </button>
        </div>

        {/* 1st-line KAMs */}
        <div className="relative py-3" style={{ clipPath: band(1).clip, background: BAND[1] }}>
          <div className="flex flex-wrap justify-center gap-2" style={{ paddingLeft: band(1).pad, paddingRight: band(1).pad }}>
            {tree.list.map((f) => (
              <Block key={f.name} node={f} dark
                     active={focus?.first === f.name && !focus.second}
                     dim={!!focus?.first && focus.first !== f.name}
                     onClick={() => toggle({ first: f.name })} />
            ))}
          </div>
        </div>

        {/* 2nd-line KAMs */}
        <div className="relative py-3" style={{ clipPath: band(2).clip, background: BAND[2] }}>
          <div className="flex flex-wrap justify-center gap-1.5" style={{ paddingLeft: band(2).pad, paddingRight: band(2).pad }}>
            {seconds.map(({ f, s }) => (
              <Block key={`${f.name}|${s.name}`} node={{ ...s, title: `under ${f.name.split(" ")[0]}` }} dark small
                     active={focus?.first === f.name && focus?.second === s.name}
                     dim={!!focus && !(focus.first === f.name && (!focus.second || focus.second === s.name))}
                     onClick={() => toggle({ first: f.name, second: s.name })} />
            ))}
          </div>
        </div>

        {/* Base — the projects */}
        <div className="relative py-3" style={{ clipPath: band(3).clip, background: BAND[3] }}>
          <div className="flex flex-wrap justify-center gap-1.5" style={{ paddingLeft: band(3).pad, paddingRight: band(3).pad }}>
            {base.map(({ f, s, p }) => {
              const v = value(p, basis);
              return (
                <button key={p.key} type="button" onClick={() => toggle({ first: f.name, second: s.name, key: p.key })}
                        title={`${p.title}\n${p.belt} · 1st ${f.name} · 2nd ${s.name}${v == null ? `\n${p.overlaps ? "Restates tonnes the LCM already prices — not added" : "Non-financial — no rupee value"}` : `\n₹${fmt(v, 1)} L a month`}`}
                        className={`max-w-[150px] rounded-md bg-white px-2 py-1 text-left shadow-sm ring-1 ring-border-light hover:shadow
                                    ${inFocus(p) ? "" : "opacity-30"} ${focus?.key === p.key ? "ring-2 ring-gold" : ""}`}>
                  <div className="flex items-start gap-1">
                    <span className="mt-[5px] h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: BELT_DOT[p.belt] ?? COL.muted }} />
                    <span className="text-[10.5px] leading-tight text-navy line-clamp-2">{p.title}</span>
                  </div>
                  <div className={`pl-2.5 font-mono text-[11px] ${v == null ? "text-txt-light" : "font-semibold text-gold-dark"}`}>
                    {v == null ? (p.overlaps ? "in LCM" : "non-financial") : `₹${fmt(cr(v), 2)} Cr`}
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      </div>

      <div className="mt-2 flex flex-wrap justify-center gap-x-4 gap-y-1 text-[11px] text-txt-muted">
        {Object.entries(BELT_DOT).map(([b, c]) => (
          <span key={b} className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full" style={{ background: c }} />{b}</span>
        ))}
        <span>· click any block to show its projects in the table below; click the top to clear</span>
      </div>

      <ChartNote
        what={<>The pyramid reads from the top down. The top is the profit the company gains in a year if every project here
          {basis === "committed" ? " reaches its short-term target" : " reaches its long-term target (full potential)"}. Under it, that
          gain is split by the 1st-line KAM who owns each project, then by the 2nd-line KAM who runs it day to day, down to the
          projects themselves at the base. Every block is the sum of the blocks beneath it, and every rupee comes from the
          project&apos;s own data: the Lost Cost Matrix (ore not mined) or AMIRA (chromium lost, priced as ferro-chrome contribution).
          Projects with no rupee value, or that restate tonnes the LCM already prices, sit on the base but add nothing upward.</>}
        now={<>Completing these projects is worth <b>₹{fmt(cr(tree.total), 2)} Cr a year</b> (₹{fmt(tree.total, 1)} L a month)
          {largest && largest.lakh > 0 && <>, the largest share with <b>{largest.name}</b> — ₹{fmt(cr(largest.lakh), 2)} Cr
            ({fmt((largest.lakh / (tree.total || 1)) * 100, 0)}%)</>}. {tree.counted} of {projects.length} projects carry a rupee value
          {skipped.length ? `; ${skipped.length} are non-financial or already counted in the LCM` : ""}.</>}
      />
    </div>
  );
}
