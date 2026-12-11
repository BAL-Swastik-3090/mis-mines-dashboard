"use client";

/**
 * The title list, in one place.
 *
 * Titles were typed into each post, so nobody could see the vocabulary as a
 * whole — which meant nobody could see it drifting. This screen is the whole
 * list with how many posts use each entry, because that count is what turns
 * a list into something you can act on: an entry on nothing is a typo or an
 * abandoned idea, and an entry on nine posts is a real job that should not be
 * renamed on a hunch.
 *
 * Renaming here reaches every post holding the title. That is the point of
 * keeping a list at all — fixing a spelling in one place fixes it everywhere
 * — so the screen says how many posts a rename will move before it happens.
 */

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Check, Loader2, Pencil, Plus, RotateCcw, Search, Tag, Trash2, X,
} from "lucide-react";
import api from "@/lib/api";

interface Title {
  title_id: number; title: string; status: string; remarks: string | null;
  created_by: string; created_on: string;
  posts: number; retired_posts: number; people: number;
}

export default function TitleManager({ mayManage }: { mayManage: boolean }) {
  const [titles, setTitles] = useState<Title[]>([]);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [showRetired, setShowRetired] = useState(false);
  const [adding, setAdding] = useState("");
  const [editing, setEditing] = useState<Title | null>(null);
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setBusy(true);
    try {
      const r = await api.get("/organisation/titles",
                              { params: { include_retired: true } });
      setTitles(r.data?.titles ?? []);
      setError(null);
    } catch {
      setError("Could not load the title list.");
    } finally { setBusy(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return titles
      .filter((t) => showRetired || t.status === "ACTIVE")
      .filter((t) => !q || t.title.toLowerCase().includes(q));
  }, [titles, query, showRetired]);

  const unused = titles.filter((t) => t.status === "ACTIVE" && t.posts === 0).length;

  const act = async (fn: () => Promise<string>) => {
    setSaving(true); setError(null);
    try { setNotice(await fn()); await load(); }
    catch (e) {
      const m = e as { response?: { data?: { detail?: string } } };
      setError(m.response?.data?.detail ?? "That did not work.");
    } finally { setSaving(false); }
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex min-w-[220px] flex-1 items-center gap-2 rounded-lg
                        border border-border-light px-3 py-2">
          <Search className="w-3.5 h-3.5 shrink-0 text-txt-light" />
          <input value={query} onChange={(e) => setQuery(e.target.value)}
            id="title-search" placeholder="Search the titles"
            className="w-full bg-transparent text-[13px] outline-none" />
        </div>
        <label className="flex items-center gap-1.5 text-[11.5px] text-txt-muted">
          <input type="checkbox" checked={showRetired} id="title-show-retired"
            onChange={(e) => setShowRetired(e.target.checked)} />
          Show retired
        </label>
      </div>

      <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11.5px] text-txt-muted">
        <span><strong className="text-navy">{titles.length}</strong> titles</span>
        <span><strong className="text-navy">{shown.length}</strong> shown</span>
        {unused > 0 && (
          <span className="text-amber-700">
            <strong>{unused}</strong> on no post
          </span>
        )}
      </div>

      {mayManage && (
        <div className="flex gap-2">
          <input value={adding} onChange={(e) => setAdding(e.target.value)}
            id="title-add" placeholder="Add a title to the list"
            onKeyDown={(e) => {
              if (e.key === "Enter" && adding.trim().length >= 2) {
                void act(async () => {
                  await api.post("/organisation/titles", { title: adding.trim() });
                  const t = adding.trim(); setAdding("");
                  return `${t} is on the list.`;
                });
              }
            }}
            className="flex-1 rounded-lg border border-border-light px-3 py-2
                       text-[13px] outline-none focus:border-indigo-400" />
          <button type="button" disabled={saving || adding.trim().length < 2}
            onClick={() => void act(async () => {
              await api.post("/organisation/titles", { title: adding.trim() });
              const t = adding.trim(); setAdding("");
              return `${t} is on the list.`;
            })}
            className="inline-flex items-center gap-1.5 rounded-lg bg-navy px-3 py-2
                       text-[12px] font-semibold text-white hover:bg-navy/90
                       disabled:opacity-40">
            <Plus className="w-3.5 h-3.5" /> Add
          </button>
        </div>
      )}

      {notice && (
        <p className="rounded-lg bg-emerald-50 px-3 py-2 text-[11.5px] text-emerald-800">
          {notice}
        </p>
      )}
      {error && (
        <p className="rounded-lg bg-rose-50 px-3 py-2 text-[11.5px] text-rose-700">
          {error}
        </p>
      )}

      {busy ? (
        <p className="flex items-center gap-2 px-1 py-6 text-[12px] text-txt-light">
          <Loader2 className="w-4 h-4 animate-spin" /> Loading the title list…
        </p>
      ) : (
        <div className="divide-y divide-border-light rounded-lg border border-border-light">
          {shown.map((t) => (
            <div key={t.title_id} className="flex flex-wrap items-center gap-2 px-3 py-2">
              <Tag className={`w-3.5 h-3.5 shrink-0 ${
                t.status === "RETIRED" ? "text-txt-light" : "text-indigo-500"}`} />

              {editing?.title_id === t.title_id ? (
                <>
                  <input value={draft} autoFocus
                    onChange={(e) => setDraft(e.target.value)}
                    id={`title-edit-${t.title_id}`}
                    className="min-w-[180px] flex-1 rounded border border-indigo-300
                               px-2 py-1 text-[13px] outline-none" />
                  <span className="text-[10.5px] text-amber-700">
                    {t.posts === 0 ? "on no post"
                      : `moves ${t.posts} post${t.posts > 1 ? "s" : ""}`}
                  </span>
                  <button type="button" disabled={saving || !draft.trim()}
                    onClick={() => void act(async () => {
                      const r = await api.patch(`/organisation/titles/${t.title_id}`,
                                                { title: draft.trim() });
                      setEditing(null);
                      const n = r.data?.posts_moved ?? 0;
                      return n ? `Renamed. ${n} post${n > 1 ? "s" : ""} followed.`
                               : "Renamed.";
                    })}
                    className="rounded bg-navy px-2 py-1 text-[11px] font-semibold
                               text-white disabled:opacity-40">
                    <Check className="w-3.5 h-3.5" />
                  </button>
                  <button type="button" onClick={() => setEditing(null)}
                    className="rounded px-2 py-1 text-[11px] text-txt-muted
                               hover:bg-slate-100">
                    <X className="w-3.5 h-3.5" />
                  </button>
                </>
              ) : (
                <>
                  <span className={`min-w-0 flex-1 truncate text-[13px] ${
                    t.status === "RETIRED"
                      ? "text-txt-light line-through" : "text-navy"}`}>
                    {t.title}
                  </span>
                  <span className="shrink-0 text-[10.5px] text-txt-light">
                    {t.posts === 0 ? "no post"
                      : `${t.posts} post${t.posts > 1 ? "s" : ""}`}
                    {t.people > 0 && ` · ${t.people} held`}
                  </span>

                  {mayManage && (
                    <span className="flex shrink-0 gap-1">
                      <button type="button" title="Rename"
                        onClick={() => { setEditing(t); setDraft(t.title); }}
                        className="rounded p-1 text-txt-muted hover:bg-slate-100">
                        <Pencil className="w-3.5 h-3.5" />
                      </button>
                      <button type="button"
                        title={t.status === "RETIRED"
                          ? "Put it back in the picker"
                          : "Take it out of the picker, leave the posts alone"}
                        onClick={() => void act(async () => {
                          const next = t.status === "RETIRED" ? "ACTIVE" : "RETIRED";
                          await api.patch(`/organisation/titles/${t.title_id}`,
                                          { status: next });
                          return next === "RETIRED"
                            ? `${t.title} is out of the picker. The ${t.posts} post${
                                t.posts === 1 ? "" : "s"} using it are unchanged.`
                            : `${t.title} is back in the picker.`;
                        })}
                        className="rounded p-1 text-txt-muted hover:bg-slate-100">
                        <RotateCcw className="w-3.5 h-3.5" />
                      </button>
                      {t.posts === 0 && t.retired_posts === 0 && (
                        <button type="button" title="Delete — nothing uses it"
                          onClick={() => void act(async () => {
                            await api.delete(`/organisation/titles/${t.title_id}`);
                            return `${t.title} is gone.`;
                          })}
                          className="rounded p-1 text-rose-500 hover:bg-rose-50">
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      )}
                    </span>
                  )}
                </>
              )}
            </div>
          ))}

          {!shown.length && (
            <p className="px-3 py-6 text-center text-[12px] text-txt-light">
              Nothing matches “{query}”.
            </p>
          )}
        </div>
      )}
    </div>
  );
}
