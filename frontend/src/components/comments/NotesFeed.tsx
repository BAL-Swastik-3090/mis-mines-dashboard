"use client";
/**
 * Everything anybody said, and everything still waiting on an answer.
 *
 * ── WHY THIS WAS REBUILT ────────────────────────────────────────────────────
 * On 9 December 2026 this screen read "No notes yet". There were three, all
 * written on 2 November: an eddy pump attachment fitted for bottom-pit silt
 * evacuation, an excavator bucket to be converted to a crusher mechanism, and
 * gravity sprinkling to be made pressurised. Three equipment modification
 * requests, open for five weeks, and the screen built to carry them said they
 * did not exist — because the feed asked for the last thirty days and they
 * were thirty-seven days old.
 *
 * Five people had opened a note thread. One had ever written one. That is not
 * a feature nobody wanted; it is a feature that answered nobody.
 *
 * ── WHAT CHANGED, AND WHY EACH ──────────────────────────────────────────────
 * An open note never ages out. The window selects recent chatter; a question
 * nobody has answered stays until somebody answers it. Resolving is what
 * takes a note off this list, which is the entire point of resolving.
 *
 * The tiles stopped being windowed. "Still open" is a state, not an event,
 * and counting it inside thirty days had the tile reading 0 directly above
 * three open notes.
 *
 * A note opens where it is. Clicking one unfolds the whole thread for that
 * machine — replies, mentions, resolve — rather than sending you to the
 * register to find it. The feed is where people read; it should also be where
 * they answer.
 *
 * And a note can start here. Until now, writing one meant finding the machine
 * in the register, expanding its row and scrolling past the identity aliases.
 * The thought "that bucket should be a crusher" does not arrive while you are
 * editing a chassis number.
 */
import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  MessageSquare, Loader2, AtSign, CircleDot, Cpu, User, CalendarClock,
  Plane, ArrowLeftRight, TriangleAlert, Repeat, Factory, Check, Pin,
  ChevronDown, ChevronRight, Plus, X, Clock,
} from "lucide-react";
import api from "@/lib/api";
import {
  Button, Card, CardHeader, Chip, Tile, Avatar, type Tone,
} from "@/components/minehub/ui";
import SearchSelect from "@/components/minehub/SearchSelect";
import CommentThread, { Body, said, type Note, type EntityKind } from "./CommentThread";

interface FeedNote extends Note {
  entity_type: EntityKind; entity_id: number; entity_label: string | null;
}

interface Summary {
  total?: number; open?: number; mentioning_me?: number;
  oldest_open_days?: number | null;
}

/** What each kind of thing looks like in a mixed list. */
const KIND: Record<EntityKind, { label: string; icon: React.ElementType; tone: Tone }> = {
  ASSET:      { label: "Machine",   icon: Cpu,             tone: "sky" },
  OPERATOR:   { label: "Operator",  icon: User,            tone: "violet" },
  SHIFT:      { label: "Shift",     icon: CalendarClock,   tone: "navy" },
  DEPLOYMENT: { label: "Deployment", icon: ArrowLeftRight, tone: "emerald" },
  HOTO:       { label: "Handover",  icon: ArrowLeftRight,  tone: "amber" },
  LEAVE:      { label: "Leave",     icon: Plane,           tone: "amber" },
  EXCEPTION:  { label: "Exception", icon: TriangleAlert,   tone: "rose" },
  PATTERN:    { label: "Pattern",   icon: Repeat,          tone: "slate" },
  PLANT:      { label: "Site",      icon: Factory,         tone: "teal" },
};

/** The two things somebody starts a note about from a standing start. The
 *  other seven are reached from the screen they belong to, where you already
 *  know which shift or which handover you mean. */
const CAN_START: EntityKind[] = ["ASSET", "OPERATOR"];

const VIEWS = [
  { id: "all", label: "Everything" },
  { id: "mine", label: "Me & mentions" },
  { id: "open", label: "Still open" },
];

const WINDOWS = [
  { value: 7, label: "Last week" },
  { value: 30, label: "Last month" },
  { value: 90, label: "Last quarter" },
  { value: 365, label: "Last year" },
  { value: 3650, label: "Everything ever" },
];

/** How long a question has gone unanswered, in whole days.
 *
 *  Calendar days, not elapsed hours. The server counts
 *  CURRENT_DATE - created_at::date for the tile; counting milliseconds here
 *  had the tile reading "oldest has waited 37 days" directly above three rows
 *  each marked "open 36 days", which makes a reader doubt both numbers. */
function openFor(iso: string): number {
  const then = new Date(iso); then.setHours(0, 0, 0, 0);
  const today = new Date(); today.setHours(0, 0, 0, 0);
  return Math.round((today.getTime() - then.getTime()) / 86400000);
}

export default function NotesFeed({ openAt }: {
  /** A thread to unfold on arrival, when something linked here — the bell,
   *  usually. Read once by the effect below and then left alone, so that
   *  closing it stays closed. */
  openAt?: { entity_type?: string; entity_id?: number } | null;
} = {}) {
  const [rows, setRows] = useState<FeedNote[]>([]);
  const [summary, setSummary] = useState<Summary>({});
  const [mayWrite, setMayWrite] = useState(false);
  const [view, setView] = useState("all");
  const [kind, setKind] = useState<string>("");
  const [days, setDays] = useState(30);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  /** The thread unfolded under a note, as entity_type:entity_id, and what
   *  that thing is called -- a compose box headed only "Notes" does not say
   *  which machine you are about to write on. */
  const [openThread, setOpenThread] = useState<string | null>(
    openAt?.entity_type && openAt?.entity_id
      ? `${openAt.entity_type}:${openAt.entity_id}` : null);
  const [openLabel, setOpenLabel] = useState<string>("");

  /** Starting a note from here: what kind of thing, and which one. */
  const [starting, setStarting] = useState(false);
  const [startKind, setStartKind] = useState<EntityKind>("ASSET");
  const [startId, setStartId] = useState("");
  const [choices, setChoices] = useState<Record<string, { value: string; label: string }[]>>({});

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const r = await api.get("/comments", {
        params: {
          days, limit: 150,
          entity_type: kind || undefined,
          mine: view === "mine" || undefined,
          unresolved: view === "open" || undefined,
        },
      });
      setRows(r.data?.comments ?? []);
      setSummary(r.data?.summary ?? {});
      setMayWrite(Boolean(r.data?.may_write));
      setError(null);
    } catch {
      setError("The notes could not be read.");
    } finally { setLoading(false); }
  }, [view, kind, days]);

  useEffect(() => { void load(); }, [load]);

  // The picker's list is fetched when somebody opens it, and once per kind.
  useEffect(() => {
    if (!starting || choices[startKind]) return;
    void api.get("/comments/meta/things", { params: { entity_type: startKind } })
      .then((r) => setChoices((c) => ({
        ...c,
        [startKind]: (r.data ?? []).map((t: { id: number; label: string }) =>
          ({ value: String(t.id), label: t.label })),
      })))
      .catch(() => setChoices((c) => ({ ...c, [startKind]: [] })));
  }, [starting, startKind, choices]);

  const present = useMemo(
    () => Array.from(new Set(rows.map((r) => r.entity_type))), [rows]);

  const oldest = summary.oldest_open_days ?? null;

  /* The window no longer governs whether an open note appears, so saying
     "in the last 30 days" over a list containing a five-week-old note would
     be the same lie in a different place. The tile owns the window; the list
     says what it is actually showing. */
  const windowLabel = WINDOWS.find((w) => w.value === days)?.label ?? `${days} days`;

  const startThread = () => {
    if (!startId) return;
    setOpenThread(`${startKind}:${startId}`);
    setOpenLabel((choices[startKind] ?? []).find((c) => c.value === startId)?.label
                 ?? `${KIND[startKind].label} ${startId}`);
    setStarting(false);
  };

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 lg:grid-cols-3 gap-3">
        <Tile label="Notes written" value={summary.total ?? 0} icon={MessageSquare}
              tone="violet" hint={windowLabel.toLowerCase()} />
        <Tile label="Waiting on you" value={summary.mentioning_me ?? 0} icon={AtSign}
              tone={(summary.mentioning_me ?? 0) ? "amber" : "slate"}
              hint={(summary.mentioning_me ?? 0)
                ? "Asked for you and not yet closed" : "Nothing waiting"}
              onClick={() => setView("mine")} active={view === "mine"} />
        <Tile label="Still open" value={summary.open ?? 0} icon={CircleDot}
              tone={(summary.open ?? 0) ? "rose" : "slate"}
              hint={oldest ? `Oldest has waited ${oldest} days`
                           : "Asked for, not yet closed"}
              onClick={() => setView("open")} active={view === "open"} />
      </div>

      <Card>
        <CardHeader
          title="Notes" icon={MessageSquare} tone="violet"
          subtitle="What people have said about machines, crews and shifts — and what is still open"
          actions={
            <div className="flex flex-wrap items-center gap-2">
              {mayWrite && (
                <Button variant="primary" size="sm"
                        onClick={() => { setStarting((v) => !v); setOpenThread(null); }}>
                  <Plus className="w-3.5 h-3.5" /> Write a note
                </Button>
              )}
              <div className="flex rounded-lg border border-border-light overflow-hidden">
                {VIEWS.map((v) => (
                  <button key={v.id} onClick={() => setView(v.id)}
                    className={`px-2.5 py-1.5 text-[11px] font-semibold transition
                      ${view === v.id ? "bg-navy text-white"
                                      : "bg-bg-base text-txt-muted hover:bg-bg-light"}`}>
                    {v.label}
                  </button>
                ))}
              </div>
              <select value={days} onChange={(e) => setDays(Number(e.target.value))}
                className="rounded-lg border border-border-light px-2 py-1.5 text-[11px]
                           font-semibold text-txt-muted bg-bg-base">
                {WINDOWS.map((w) => (
                  <option key={w.value} value={w.value}>{w.label}</option>
                ))}
              </select>
            </div>
          }
        />

        {/* ── Starting one from here ───────────────────────────────────── */}
        {starting && (
          <div className="px-5 py-4 border-b border-border-light bg-bg-light space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[11.5px] font-semibold text-txt-muted">About</span>
              {CAN_START.map((k) => {
                const Icon = KIND[k].icon;
                return (
                  <button key={k}
                    onClick={() => { setStartKind(k); setStartId(""); }}
                    className={`px-2.5 py-1.5 rounded-lg text-[11px] font-semibold border
                      inline-flex items-center gap-1 transition
                      ${startKind === k ? "bg-navy text-white border-navy"
                        : "bg-bg-base text-txt-muted border-border-light hover:bg-bg-light"}`}>
                    <Icon className="w-3 h-3" /> {KIND[k].label}
                  </button>
                );
              })}
              <div className="min-w-[230px]">
                <SearchSelect
                  value={startId} onChange={setStartId} field
                  options={choices[startKind] ?? []}
                  placeholder={choices[startKind]
                    ? `Which ${KIND[startKind].label.toLowerCase()}?`
                    : "Loading…"}
                  searchPlaceholder="Type a code or a name…" />
              </div>
              <Button variant="primary" size="sm" disabled={!startId} onClick={startThread}>
                Open its notes
              </Button>
              <button onClick={() => setStarting(false)}
                      className="text-txt-light hover:text-rose" aria-label="Close">
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-[11px] text-txt-light">
              The note is written on the thing it is about, so the next person
              to open that machine finds it without knowing to come here.
            </p>
          </div>
        )}

        {present.length > 1 && (
          <div className="px-5 py-2.5 border-b border-border-light flex flex-wrap gap-1.5">
            <button onClick={() => setKind("")}
              className={`px-2 py-1 rounded-lg text-[11px] font-semibold border transition
                ${!kind ? "bg-navy text-white border-navy"
                        : "bg-bg-base text-txt-muted border-border-light hover:bg-bg-light"}`}>
              All kinds
            </button>
            {present.map((k) => {
              const look = KIND[k];
              const Icon = look.icon;
              return (
                <button key={k} onClick={() => setKind(kind === k ? "" : k)}
                  className={`px-2 py-1 rounded-lg text-[11px] font-semibold border
                    inline-flex items-center gap-1 transition
                    ${kind === k ? "bg-navy text-white border-navy"
                      : "bg-bg-base text-txt-muted border-border-light hover:bg-bg-light"}`}>
                  <Icon className="w-3 h-3" /> {look.label}
                </button>
              );
            })}
          </div>
        )}

        {error && (
          <div className="px-5 py-3 text-[12px] text-rose bg-rose-bg border-b border-rose-ring">
            {error}
          </div>
        )}

        {/* A thread opened from the picker, for a thing with no notes yet —
            it has nothing in the list below to unfold from. */}
        {openThread && !rows.some(
          (r) => `${r.entity_type}:${r.entity_id}` === openThread) && (
          <div className="px-5 py-3 border-b border-border-light bg-bg-light">
            <div className="mb-1.5 flex items-center justify-end">
              <button onClick={() => { setOpenThread(null); setOpenLabel(""); }}
                className="text-[11px] font-semibold text-txt-light hover:text-rose
                           inline-flex items-center gap-1">
                <X className="w-3 h-3" /> Close
              </button>
            </div>
            <CommentThread
              entityType={openThread.split(":")[0] as EntityKind}
              entityId={Number(openThread.split(":")[1])}
              title={openLabel ? `Notes on ${openLabel}` : "Notes"}
              onChanged={() => void load()} />
          </div>
        )}

        {loading ? (
          <div className="px-5 py-14 text-center">
            <Loader2 className="w-5 h-5 animate-spin mx-auto text-txt-light" />
          </div>
        ) : rows.length === 0 ? (
          <div className="px-5 py-14 text-center text-[13px] text-txt-muted">
            {view === "mine"
              ? "Nothing addressed to you, and nothing you have written. Somebody types @ and your name to change the first."
              : view === "open"
              ? "Nothing outstanding — every note that asked for something has been closed."
              : kind
              ? `No notes on any ${KIND[kind as EntityKind]?.label.toLowerCase() ?? "thing"}, and none open elsewhere.`
              : (summary.total ?? 0) === 0 && (summary.open ?? 0) === 0
              ? "No notes yet. They are written on the machine, the operator or the shift they are about, and they all land here."
              : `Nothing written in the ${windowLabel.toLowerCase()}, and nothing left open.`}
          </div>
        ) : (
          <div className="divide-y divide-border-light">
            {rows.map((n) => {
              const look = KIND[n.entity_type] ?? KIND.ASSET;
              const Icon = look.icon;
              const key = `${n.entity_type}:${n.entity_id}`;
              const shown = openThread === key;
              const waiting = !n.is_resolved && !n.parent_id ? openFor(n.created_at) : 0;
              return (
                <div key={n.comment_id}>
                  <button
                    onClick={() => {
                      setOpenThread(shown ? null : key);
                      setOpenLabel("");
                    }}
                    className="w-full text-left px-5 py-3 flex items-start gap-3
                               hover:bg-bg-light transition-colors">
                    <span className="pt-1 text-txt-light">
                      {shown ? <ChevronDown className="w-3.5 h-3.5" />
                             : <ChevronRight className="w-3.5 h-3.5" />}
                    </span>
                    <Avatar name={n.author_name} size="sm" />
                    <span className="min-w-0 flex-1">
                      <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
                        <span className="text-[12.5px] font-semibold text-navy">
                          {n.author_name}
                        </span>
                        <span className="text-[11px] text-txt-light">{said(n.created_at)}</span>
                        <Chip tone={look.tone} dot={false}>
                          <Icon className="w-3 h-3" />
                          {n.entity_label || `${look.label} ${n.entity_id}`}
                        </Chip>
                        {n.parent_id && (
                          <span className="text-[10.5px] text-txt-light">reply</span>
                        )}
                        {n.is_pinned && (
                          <Chip tone="gold" dot={false}><Pin className="w-3 h-3" /></Chip>
                        )}
                        {n.is_resolved ? (
                          <Chip tone="emerald" dot={false}>
                            <Check className="w-3 h-3" /> closed
                          </Chip>
                        ) : waiting >= 7 ? (
                          /* A question that has waited five weeks should not
                             look like one asked this morning. Seven days is
                             where "recent" stops meaning anything. */
                          <Chip tone={waiting >= 30 ? "rose" : "amber"} dot={false}>
                            <Clock className="w-3 h-3" /> open {waiting} days
                          </Chip>
                        ) : null}
                      </span>
                      <span className={`mt-0.5 block ${n.is_resolved ? "opacity-60" : ""}`}>
                        <Body text={n.body} names={n.mention_names ?? {}}
                              machines={n.asset_mention_names ?? {}} />
                      </span>
                    </span>
                  </button>

                  {shown && (
                    <div className="px-5 pb-4 pl-12 bg-bg-light border-t border-border-light">
                      <CommentThread
                        entityType={n.entity_type} entityId={n.entity_id}
                        title={`Notes on ${n.entity_label
                                || `${look.label} ${n.entity_id}`}`}
                        onChanged={() => void load()} />
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </Card>
    </div>
  );
}
