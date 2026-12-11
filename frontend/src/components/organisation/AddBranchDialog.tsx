"use client";

/**
 * Add a post relative to one already on the chart.
 *
 * Reached from the card, not from a form somewhere else, because the thing
 * that makes a new post meaningful is where it hangs — and you only know that
 * while you are looking at the chart. A page that asks "which post does this
 * report to?" against a list of 134 titles is the same feature made useless.
 *
 * ABOVE moves only the anchor under the new post, never its siblings.
 * Promoting somebody over their whole peer group is a different decision, and
 * the dialog says so rather than letting the convenient reading win silently.
 */

import React, { useEffect, useState } from "react";
import { Loader2, X, Search, TriangleAlert, UserRound } from "lucide-react";
import api from "@/lib/api";

interface PersonHit {
  emp_id: string | null; name: string; party_id: number | null;
  designation: string | null; unit: string | null; location: string | null;
  is_new: boolean;
  // Where they already sit. Shown because nothing stops one person holding
  // two posts and twelve people currently do.
  holdings: Array<{ post_id: number; title: string; unit: string }>;
}

export interface BranchAnchor {
  post_id: number;
  label: string;
  parent_label: string | null;
  unit: string;
}

interface Props {
  anchor: BranchAnchor;
  // Which handle was clicked. The edge you reach for already says where the
  // post goes, so re-asking would be the dialog ignoring you.
  initial?: "ABOVE" | "BELOW";
  busy: boolean;
  error: string | null;
  onCancel: () => void;
  onSave: (body: {
    anchor_post_id: number; placement: "ABOVE" | "BELOW";
    title: string; post_type: string; remarks: string;
    emp_id?: string; move_from_post_ids?: number[];
  }) => void;
}

const TYPES: Array<[string, string]> = [
  ["MEMBER", "Member — somebody in the team"],
  ["SECTION_INCHARGE", "Section incharge — runs a section"],
  ["FUNCTIONAL_HEAD", "Functional head — runs a function"],
  ["DEPARTMENT_HEAD", "Department head — one only, per department"],
  ["MATERIAL_CUSTODIAN", "Material custodian — answers for stock"],
];

export default function AddBranchDialog(
  { anchor, initial, busy, error, onCancel, onSave }: Props,
) {
  const [placement, setPlacement] = useState<"ABOVE" | "BELOW">(initial ?? "BELOW");
  const [title, setTitle] = useState("");
  const [postType, setPostType] = useState("MEMBER");
  const [remarks, setRemarks] = useState("");
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<PersonHit[]>([]);
  const [searching, setSearching] = useState(false);
  const [pick, setPick] = useState<PersonHit | null>(null);
  const [moveFrom, setMoveFrom] = useState<number[]>([]);

  useEffect(() => {
    if (pick) return;
    const term = q.trim();
    if (term.length < 2) { setHits([]); return; }
    let live = true;
    setSearching(true);
    const t = setTimeout(async () => {
      try {
        const r = await api.get("/organisation/people", { params: { q: term, limit: 12 } });
        if (live) setHits(r.data ?? []);
      } catch { if (live) setHits([]); }
      finally { if (live) setSearching(false); }
    }, 250);
    return () => { live = false; clearTimeout(t); };
  }, [q, pick]);

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-navy/30 p-4">
      <div className="w-full max-w-lg rounded-2xl bg-white shadow-xl">
        <div className="flex items-start gap-3 border-b border-border-light px-5 py-3">
          <div className="min-w-0">
            <h3 className="text-[14px] font-bold text-navy">Add a post</h3>
            <p className="text-[11.5px] text-txt-muted">
              Relative to {anchor.label} · {anchor.unit}
            </p>
          </div>
          <button type="button" onClick={onCancel} aria-label="Close"
                  className="ml-auto rounded p-1 text-txt-light hover:bg-slate-100">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="space-y-3 px-5 py-4">
          <div>
            <p className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-txt-light">
              Where it goes
            </p>
            <div className="grid gap-2 sm:grid-cols-2">
              <button type="button" onClick={() => setPlacement("BELOW")}
                className={`rounded-lg border px-3 py-2 text-left text-[12px] transition
                  ${placement === "BELOW" ? "border-indigo-400 bg-indigo-50/60"
                                          : "border-border-light hover:border-indigo-200"}`}>
                <span className="block font-semibold text-navy">Below</span>
                <span className="block text-[10.5px] leading-tight text-txt-muted">
                  Reports to {anchor.label}
                </span>
              </button>
              <button type="button" onClick={() => setPlacement("ABOVE")}
                className={`rounded-lg border px-3 py-2 text-left text-[12px] transition
                  ${placement === "ABOVE" ? "border-indigo-400 bg-indigo-50/60"
                                          : "border-border-light hover:border-indigo-200"}`}>
                <span className="block font-semibold text-navy">Above</span>
                <span className="block text-[10.5px] leading-tight text-txt-muted">
                  {anchor.parent_label
                    ? `Between ${anchor.parent_label} and ${anchor.label}`
                    : `A new top, above ${anchor.label}`}
                </span>
              </button>
            </div>
            {placement === "ABOVE" && (
              <p className="mt-1.5 rounded bg-amber-50 px-2 py-1 text-[10.5px] text-amber-800">
                Only {anchor.label} moves under the new post. Anybody reporting
                alongside them stays where they are.
              </p>
            )}
          </div>

          <label className="block">
            <span className="mb-1 block text-[11px] font-semibold uppercase
                             tracking-wide text-txt-light">Title of the post</span>
            <input value={title} onChange={(e) => setTitle(e.target.value)}
              id="branch-title" autoFocus
              placeholder="Shift Incharge, Safety Officer, Head of…"
              className="w-full rounded-lg border border-border-light px-3 py-2
                         text-[13px] outline-none focus:border-indigo-400" />
          </label>

          <label className="block">
            <span className="mb-1 block text-[11px] font-semibold uppercase
                             tracking-wide text-txt-light">What kind of post</span>
            <select value={postType} onChange={(e) => setPostType(e.target.value)}
              id="branch-type"
              className="w-full rounded-lg border border-border-light px-3 py-2
                         text-[13px] outline-none focus:border-indigo-400">
              {TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>

          <label className="block">
            <span className="mb-1 block text-[11px] font-semibold uppercase
                             tracking-wide text-txt-light">
              Why it exists <span className="normal-case text-txt-light">(optional)</span>
            </span>
            <input value={remarks} onChange={(e) => setRemarks(e.target.value)}
              id="branch-remarks"
              placeholder="What this post is for, so the next person knows"
              className="w-full rounded-lg border border-border-light px-3 py-2
                         text-[13px] outline-none focus:border-indigo-400" />
          </label>

          <div>
            <p className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-txt-light">
              Who is in it <span className="normal-case text-txt-light">(optional)</span>
            </p>

            {pick ? (
              <div className="rounded-lg border border-indigo-300 bg-indigo-50/50 px-3 py-2">
                <div className="flex items-start gap-2">
                  <UserRound className="mt-0.5 w-3.5 h-3.5 shrink-0 text-indigo-600" />
                  <div className="min-w-0 flex-1">
                    <p className="text-[12.5px] font-semibold text-navy">{pick.name}</p>
                    <p className="text-[10.5px] text-txt-muted">
                      {[pick.emp_id, pick.designation, pick.location]
                        .filter(Boolean).join(" · ")}
                    </p>
                  </div>
                  <button type="button"
                    onClick={() => { setPick(null); setMoveFrom([]); setQ(""); }}
                    className="rounded px-1.5 py-0.5 text-[10.5px] font-semibold
                               text-indigo-700 hover:bg-indigo-100">
                    Change
                  </button>
                </div>

                {/* The whole point of the search: say where they already are
                    BEFORE a second holding exists, not after the chart has
                    drawn them twice. */}
                {pick.holdings.length > 0 && (
                  <div className="mt-2 rounded-md bg-amber-50 px-2 py-1.5">
                    <p className="flex items-center gap-1 text-[10.5px] font-semibold
                                  text-amber-900">
                      <TriangleAlert className="w-3 h-3" />
                      Already in {pick.holdings.length === 1 ? "a post"
                                 : `${pick.holdings.length} posts`}
                    </p>
                    {pick.holdings.map((h) => (
                      <label key={h.post_id}
                        className="mt-1 flex cursor-pointer items-start gap-1.5 text-[10.5px]
                                   text-amber-900">
                        <input type="checkbox" className="mt-0.5"
                          checked={moveFrom.includes(h.post_id)}
                          onChange={(e) => setMoveFrom((m) => e.target.checked
                            ? [...m, h.post_id] : m.filter((x) => x !== h.post_id))} />
                        <span>
                          Leave <strong>{h.title}</strong> · {h.unit}
                        </span>
                      </label>
                    ))}
                    <p className="mt-1 text-[10px] leading-snug text-amber-800">
                      {moveFrom.length === 0
                        ? "Unticked, they hold both. That is allowed, and the chart draws them in both places."
                        : "Ticked posts are dated out today. The record of having held them stays."}
                    </p>
                  </div>
                )}
              </div>
            ) : (
              <>
                <div className="relative">
                  <Search className="absolute left-2.5 top-1/2 w-3.5 h-3.5 -translate-y-1/2
                                     text-txt-light" />
                  <input value={q} onChange={(e) => setQ(e.target.value)}
                    id="branch-person"
                    placeholder="Search a name or employee number — or leave empty"
                    className="w-full rounded-lg border border-border-light py-2 pl-8 pr-3
                               text-[13px] outline-none focus:border-indigo-400" />
                  {searching && (
                    <Loader2 className="absolute right-2.5 top-1/2 w-3.5 h-3.5
                                        -translate-y-1/2 animate-spin text-txt-light" />
                  )}
                </div>
                {hits.length > 0 && (
                  <div className="mt-1 max-h-44 overflow-y-auto rounded-lg border
                                  border-border-light">
                    {hits.map((h) => (
                      <button type="button" key={h.emp_id ?? `p${h.party_id}`}
                        onClick={() => { setPick(h); setMoveFrom([]); }}
                        className="block w-full border-b border-border-light px-3 py-1.5
                                   text-left last:border-0 hover:bg-slate-50">
                        <span className="block text-[12px] font-semibold text-navy">
                          {h.name}
                          {h.holdings.length > 0 && (
                            <span className="ml-1.5 rounded bg-amber-100 px-1 text-[9px]
                                             font-bold text-amber-800">
                              in {h.holdings.length} post{h.holdings.length > 1 ? "s" : ""}
                            </span>
                          )}
                        </span>
                        <span className="block text-[10px] text-txt-light">
                          {[h.emp_id, h.designation, h.location].filter(Boolean).join(" · ")}
                          {h.holdings.length > 0 &&
                            ` — ${h.holdings.map((x) => x.title).join(", ")}`}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
                <p className="mt-1 text-[10.5px] text-txt-light">
                  Leave this empty to create the post and fill it later.
                </p>
              </>
            )}
          </div>

          {error && (
            <p className="rounded-lg bg-rose-50 px-3 py-2 text-[11.5px] text-rose-700">
              {error}
            </p>
          )}
        </div>

        <div className="flex justify-end gap-2 border-t border-border-light px-5 py-3">
          <button type="button" onClick={onCancel}
                  className="rounded-lg px-3 py-1.5 text-[12px] font-semibold text-txt-muted
                             hover:bg-slate-100">
            Cancel
          </button>
          <button type="button" disabled={busy || !title.trim()}
            onClick={() => onSave({
              anchor_post_id: anchor.post_id, placement,
              title: title.trim(), post_type: postType, remarks: remarks.trim(),
              ...(pick?.emp_id ? { emp_id: pick.emp_id } : {}),
              ...(moveFrom.length ? { move_from_post_ids: moveFrom } : {}),
            })}
            className="inline-flex items-center gap-1.5 rounded-lg bg-navy px-3 py-1.5
                       text-[12px] font-semibold text-white hover:bg-navy/90
                       disabled:cursor-not-allowed disabled:opacity-40">
            {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            {pick ? "Add and assign" : "Add the post"}
          </button>
        </div>
      </div>
    </div>
  );
}
