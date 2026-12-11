"use client";

/**
 * Pick a post title from the list the company keeps, or add one.
 *
 * Titles were a text box. 132 distinct titles across 134 posts is not a
 * vocabulary — it is 132 separate acts of typing, and "Dy Manager AI ML"
 * against "Deputy Manager AI/ML" are the same job to everybody here and two
 * different jobs to the database.
 *
 * So this searches what already exists first, and offers to add only when
 * nothing matches. Adding stays one click away rather than behind a trip to
 * another screen, because a picker that makes a genuinely new job hard to
 * enter is a picker people route around by picking something close enough —
 * which is worse than the text box it replaced.
 */

import React, { useEffect, useMemo, useRef, useState } from "react";
import { Check, Loader2, Plus, Search } from "lucide-react";
import api from "@/lib/api";

export interface TitleOption {
  title_id: number;
  title: string;
  status: string;
  posts: number;
}

interface Props {
  value: string;
  titleId: number | null;
  onPick: (t: { title: string; title_id: number | null }) => void;
  autoFocus?: boolean;
  id?: string;
}

export default function TitlePicker({ value, titleId, onPick, autoFocus, id }: Props) {
  const [query, setQuery] = useState(value);
  const [open, setOpen] = useState(false);
  const [titles, setTitles] = useState<TitleOption[]>([]);
  const [loading, setLoading] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  // Loaded once, searched here. The list is ~130 entries: a round trip per
  // keystroke would be slower than the user types and no more accurate.
  useEffect(() => {
    let alive = true;
    setLoading(true);
    api.get("/organisation/titles")
       .then((r) => { if (alive) setTitles(r.data?.titles ?? []); })
       .catch(() => { if (alive) setTitles([]); })
       .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, []);

  useEffect(() => { setQuery(value); }, [value]);

  useEffect(() => {
    const away = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, []);

  const q = query.trim().toLowerCase();
  const hits = useMemo(() => {
    const live = titles.filter((t) => t.status === "ACTIVE");
    if (!q) return live.slice(0, 40);
    return live
      .filter((t) => t.title.toLowerCase().includes(q))
      // What someone starts typing is usually the start of the title.
      .sort((a, b) => {
        const s = (t: TitleOption) => (t.title.toLowerCase().startsWith(q) ? 0 : 1);
        return s(a) - s(b) || b.posts - a.posts || a.title.localeCompare(b.title);
      })
      .slice(0, 40);
  }, [titles, q]);

  const exact = titles.some((t) => t.title.trim().toLowerCase() === q);
  const canAdd = q.length >= 2 && !exact;

  return (
    <div ref={box} className="relative">
      <div className="flex items-center gap-2 rounded-lg border border-border-light
                      px-3 py-2 focus-within:border-indigo-400">
        <Search className="w-3.5 h-3.5 shrink-0 text-txt-light" />
        <input
          id={id} value={query} autoFocus={autoFocus}
          placeholder="Search the title list, or type a new one"
          onFocus={() => setOpen(true)}
          onChange={(e) => {
            setQuery(e.target.value);
            setOpen(true);
            // Typing past a chosen title means it is no longer that title.
            // Keeping the id would save the old text straight back.
            onPick({ title: e.target.value, title_id: null });
          }}
          className="w-full bg-transparent text-[13px] outline-none" />
        {loading && <Loader2 className="w-3.5 h-3.5 animate-spin text-txt-light" />}
        {titleId != null && !loading && (
          <Check className="w-3.5 h-3.5 shrink-0 text-emerald-600" />
        )}
      </div>

      {open && (
        <div className="absolute z-10 mt-1 max-h-60 w-full overflow-y-auto rounded-lg
                        border border-border-light bg-white py-1 shadow-lg">
          {canAdd && (
            <button type="button"
              onClick={() => { onPick({ title: query.trim(), title_id: null }); setOpen(false); }}
              className="flex w-full items-start gap-2 px-3 py-2 text-left
                         hover:bg-indigo-50">
              <Plus className="mt-0.5 w-3.5 h-3.5 shrink-0 text-indigo-600" />
              <span className="min-w-0">
                <span className="block text-[13px] font-semibold text-navy">
                  Add “{query.trim()}”
                </span>
                <span className="block text-[10.5px] text-txt-light">
                  It joins the list and everyone else can pick it next time.
                </span>
              </span>
            </button>
          )}

          {hits.map((t) => (
            <button key={t.title_id} type="button"
              onClick={() => { onPick({ title: t.title, title_id: t.title_id }); setQuery(t.title); setOpen(false); }}
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left
                         hover:bg-slate-50">
              <span className="min-w-0 flex-1 truncate text-[13px] text-navy">
                {t.title}
              </span>
              <span className="shrink-0 text-[10.5px] text-txt-light">
                {t.posts === 0 ? "unused"
                  : t.posts === 1 ? "1 post" : `${t.posts} posts`}
              </span>
            </button>
          ))}

          {!hits.length && !canAdd && (
            <p className="px-3 py-2 text-[11.5px] text-txt-light">
              {loading ? "Loading the list…" : "Nothing matches."}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
