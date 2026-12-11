"use client";

/**
 * Change or remove a post, from the card it sits on.
 *
 * The functional line is set here rather than anywhere else because it only
 * makes sense next to the departmental one: the whole point of the dotted
 * line is that it is NOT the solid one, and a form that shows you one without
 * the other invites somebody to set them to the same person.
 *
 * Removing is retiring, not erasing, and the dialog says what will happen to
 * the reports before it happens — they go to this post's own manager. A
 * confirm that only says "are you sure" is asking about something the person
 * clicking it cannot see.
 */

import React, { useMemo, useState } from "react";
import { Loader2, Trash2, X, TriangleAlert } from "lucide-react";
import type { ChartPost } from "./PeopleChart";
import TitlePicker from "./TitlePicker";

interface Props {
  post: ChartPost;
  posts: ChartPost[];
  busy: boolean;
  error: string | null;
  onCancel: () => void;
  onSave: (body: Record<string, unknown>) => void;
  onRemove: () => void;
}

const TYPES: Array<[string, string]> = [
  ["MEMBER", "Member"],
  ["SECTION_INCHARGE", "Section incharge"],
  ["FUNCTIONAL_HEAD", "Functional head"],
  ["DEPARTMENT_HEAD", "Department head"],
  ["MATERIAL_CUSTODIAN", "Material custodian"],
  ["SITE_HEAD", "Site head"],
];

export default function EditPostDialog(
  { post, posts, busy, error, onCancel, onSave, onRemove }: Props,
) {
  const [title, setTitle] = useState(post.title);
  const [titleId, setTitleId] = useState<number | null>(null);
  const [postType, setPostType] = useState(post.post_type);
  const [fnId, setFnId] = useState<string>(
    post.functional_reports_to_post_id ? String(post.functional_reports_to_post_id) : "");
  const [repId, setRepId] = useState<string>(
    post.reports_to_post_id ? String(post.reports_to_post_id) : "");
  const [confirming, setConfirming] = useState(false);

  const byId = useMemo(() => new Map(posts.map((p) => [p.post_id, p])), [posts]);

  // Everything at or below this post is off limits for either line: pointing
  // a post at its own descendant cuts that whole branch off the root, and the
  // chart then simply stops drawing it with nothing to say why.
  const outside = useMemo(() => {
    const under = new Set<number>([post.post_id]);
    let grew = true;
    while (grew) {
      grew = false;
      posts.forEach((p) => {
        if (p.reports_to_post_id != null && under.has(p.reports_to_post_id)
            && !under.has(p.post_id)) { under.add(p.post_id); grew = true; }
      });
    }
    return posts
      .filter((p) => !under.has(p.post_id))
      .sort((a, b) => (a.person ?? a.title).localeCompare(b.person ?? b.title));
  }, [posts, post]);

  // The dotted line also excludes whoever the solid line points at, because
  // the database refuses a dotted line that lands on the same post — it would
  // draw a second line to a box already connected.
  const candidates = useMemo(
    () => outside.filter((p) => String(p.post_id) !== repId),
    [outside, repId]);

  const reports = posts.filter((p) => p.reports_to_post_id === post.post_id);
  const parent = post.reports_to_post_id != null ? byId.get(post.reports_to_post_id) : undefined;

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-navy/30 p-4">
      <div className="w-full max-w-lg rounded-2xl bg-white shadow-xl">
        <div className="flex items-start gap-3 border-b border-border-light px-5 py-3">
          <div className="min-w-0">
            <h3 className="text-[14px] font-bold text-navy">
              {post.person ?? post.title}
            </h3>
            <p className="text-[11.5px] text-txt-muted">
              {post.unit}
              {parent && ` · reports to ${parent.person ?? parent.title}`}
            </p>
          </div>
          <button type="button" onClick={onCancel} aria-label="Close"
                  className="ml-auto rounded p-1 text-txt-light hover:bg-slate-100">
            <X className="w-4 h-4" />
          </button>
        </div>

        {confirming ? (
          <div className="space-y-3 px-5 py-4">
            <div className="flex gap-2 rounded-lg bg-amber-50 px-3 py-2">
              <TriangleAlert className="mt-0.5 w-4 h-4 shrink-0 text-amber-600" />
              <div className="text-[12px] text-amber-900">
                <p className="font-semibold">Remove “{post.title}” from the chart?</p>
                <p className="mt-1 leading-snug">
                  It is retired, not erased — the record of who has held it stays.
                </p>
                {reports.length > 0 && (
                  <p className="mt-1 leading-snug">
                    {reports.length === 1 ? "One post" : `${reports.length} posts`} reporting
                    to it {reports.length === 1 ? "moves" : "move"} up to{" "}
                    <strong>{parent ? (parent.person ?? parent.title) : "the post above"}</strong>,
                    so nothing disappears from the chart.
                  </p>
                )}
              </div>
            </div>
            {error && (
              <p className="rounded-lg bg-rose-50 px-3 py-2 text-[11.5px] text-rose-700">
                {error}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setConfirming(false)}
                      className="rounded-lg px-3 py-1.5 text-[12px] font-semibold
                                 text-txt-muted hover:bg-slate-100">
                Keep it
              </button>
              <button type="button" onClick={onRemove} disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-3 py-1.5
                           text-[12px] font-semibold text-white hover:bg-rose-700
                           disabled:opacity-40">
                {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      : <Trash2 className="w-3.5 h-3.5" />}
                Remove the post
              </button>
            </div>
          </div>
        ) : (
          <>
            <div className="space-y-3 px-5 py-4">
              <label className="block">
                <span className="mb-1 block text-[11px] font-semibold uppercase
                                 tracking-wide text-txt-light">Title of the post</span>
                <TitlePicker id="edit-post-title" autoFocus
                  value={title} titleId={titleId}
                  onPick={(t) => { setTitle(t.title); setTitleId(t.title_id); }} />
              </label>

              <label className="block">
                <span className="mb-1 block text-[11px] font-semibold uppercase
                                 tracking-wide text-txt-light">What kind of post</span>
                <select value={postType} onChange={(e) => setPostType(e.target.value)}
                  id="edit-post-type"
                  className="w-full rounded-lg border border-border-light px-3 py-2
                             text-[13px] outline-none focus:border-indigo-400">
                  {TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </select>
              </label>

              <label className="block">
                <span className="mb-1 block text-[11px] font-semibold uppercase
                                 tracking-wide text-txt-light">
                  Reports to <span className="normal-case text-txt-light">
                    (the solid line — who runs the day)
                  </span>
                </span>
                <select value={repId} onChange={(e) => {
                    setRepId(e.target.value);
                    // A dotted line that just became the solid one is no
                    // longer a second line, so it goes rather than being
                    // refused on save with a message about a constraint.
                    if (e.target.value && e.target.value === fnId) setFnId("");
                  }}
                  id="edit-post-reports-to"
                  disabled={post.reports_to_post_id === null}
                  className="w-full rounded-lg border border-border-light px-3 py-2
                             text-[13px] outline-none focus:border-indigo-400
                             disabled:bg-slate-50 disabled:text-txt-light">
                  {post.reports_to_post_id === null
                    ? <option value="">Nobody — this is the top of the chart</option>
                    : outside.map((c) => (
                        <option key={c.post_id} value={c.post_id}>
                          {(c.person ?? "Vacant")} — {c.title} · {c.unit}
                        </option>
                      ))}
                </select>
                <span className="mt-1 block text-[10.5px] text-txt-light">
                  {post.reports_to_post_id === null
                    ? "The top post reports to nobody."
                    : "Anything reporting into this post moves with it."}
                </span>
              </label>

              <label className="block">
                <span className="mb-1 block text-[11px] font-semibold uppercase
                                 tracking-wide text-txt-light">
                  Also answers to <span className="normal-case text-txt-light">
                    (the dotted line — who sets how the work is done)
                  </span>
                </span>
                <select value={fnId} onChange={(e) => setFnId(e.target.value)}
                  id="edit-post-functional"
                  className="w-full rounded-lg border border-border-light px-3 py-2
                             text-[13px] outline-none focus:border-indigo-400">
                  <option value="">Nobody — only the line above</option>
                  {candidates.map((c) => (
                    <option key={c.post_id} value={c.post_id}>
                      {(c.person ?? "Vacant")} — {c.title}
                    </option>
                  ))}
                </select>
                <span className="mt-1 block text-[10.5px] text-txt-light">
                  Whoever the line above points at is left out of this list:
                  the two lines have to be different people to mean anything.
                </span>
              </label>

              {error && (
                <p className="rounded-lg bg-rose-50 px-3 py-2 text-[11.5px] text-rose-700">
                  {error}
                </p>
              )}
            </div>

            <div className="flex items-center gap-2 border-t border-border-light px-5 py-3">
              <button type="button" onClick={() => setConfirming(true)}
                className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5
                           text-[12px] font-semibold text-rose-600 hover:bg-rose-50">
                <Trash2 className="w-3.5 h-3.5" />Remove
              </button>
              <button type="button" onClick={onCancel}
                      className="ml-auto rounded-lg px-3 py-1.5 text-[12px] font-semibold
                                 text-txt-muted hover:bg-slate-100">
                Cancel
              </button>
              <button type="button" disabled={busy || !title.trim()}
                onClick={() => onSave({
                  title: title.trim(),
                  ...(titleId ? { title_id: titleId } : {}),
                  post_type: postType,
                  functional_reports_to_post_id: fnId ? Number(fnId) : null,
                  ...(post.reports_to_post_id !== null && repId
                    ? { reports_to_post_id: Number(repId) } : {}),
                })}
                className="inline-flex items-center gap-1.5 rounded-lg bg-navy px-3 py-1.5
                           text-[12px] font-semibold text-white hover:bg-navy/90
                           disabled:opacity-40">
                {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                Save
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
