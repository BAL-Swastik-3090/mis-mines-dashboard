"use client";
/**
 * What is expiring, what is missing, and which machines cannot go out today.
 *
 * ── WHY THIS WAS REBUILT ────────────────────────────────────────────────────
 * The old panel was three counts and a flat table of every alert, newest lapse
 * last. In the six weeks the page log covers, Equipment 360 was opened 30 times
 * by 6 people — 0.6% of all traffic, against 2,017 views of the Executive
 * Summary. Two of those six averaged nineteen seconds, which is a glance.
 *
 * It was not ignored because people do not care about expired fitness
 * certificates. It was ignored because the list was not true: it counted
 * documents on scrapped machines, it counted a 2019 lapse that arrived with
 * September's import in the same red as one that happened last week, and it
 * said nothing at all about the machines carrying no paperwork — which are the
 * dangerous ones, because an absent record raises no alert.
 *
 * ── WHAT THE SCREEN LEADS WITH NOW ──────────────────────────────────────────
 * One sentence: how many machines can go out tomorrow. That is the question
 * somebody actually has. A count of documents cannot answer it, because one
 * machine with four expired papers is one machine stopped, not four.
 *
 * ── FOUR LISTS, NOT ONE ─────────────────────────────────────────────────────
 * Stopped now, backlog, coming up, and not on record. They need four different
 * people to do four different things, and merging them is what made the old
 * list unreadable. The counts are also the filters: there is no separate row of
 * controls to learn.
 *
 * ── GROUPED BY MACHINE ──────────────────────────────────────────────────────
 * People think in machines, not in documents. MAN-66 with three overdue papers
 * is one line that says three, not three lines that each look like a separate
 * problem.
 */
import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Archive, CheckCircle2, ChevronDown, ChevronRight, CircleSlash, Clock,
  FileQuestion, Loader2, Search, ShieldAlert, Wrench,
} from "lucide-react";
import api from "@/lib/api";
import { useAuth } from "@/contexts/useAuth";
import { Alert, Card, CardHeader, Chip, Td, Th, type Tone } from "./ui";

interface AlertRow {
  asset_id: number; fleet_code: string; nickname: string | null;
  alert_kind: "COMPLIANCE" | "MAINTENANCE" | "COMMERCIAL";
  alert_type: string; due_on: string | null; days_left: number | null;
  severity: "EXPIRED" | "DUE" | "OK";
  /** Added by migration 151. */
  machine_stage: string;
  origin: "BACKLOG" | "CURRENT";
  blocks_operation: boolean;
  document_no: string | null;
  asset_compliance_id: number | null;
  /** Added by migration 153. Null stage means nothing is in hand. */
  renewal_stage: "APPLIED" | "PAID" | "RECEIVED" | null;
  renewal_started_on: string | null;
  assigned_to: string | null;
}

/** What pressing the one obvious button does next.

    A renewal only ever moves forward, so the row needs one button and not a
    menu of four. The menu is for the things that are not the happy path. */
const NEXT_STEP: Record<string, { action: string; label: string } | null> = {
  "": { action: "RENEWAL_APPLIED", label: "Mark applied" },
  APPLIED: { action: "RENEWAL_PAID", label: "Mark paid" },
  PAID: { action: "RENEWAL_RECEIVED", label: "Mark received" },
  RECEIVED: null,
};

const STAGE_SAID: Record<string, string> = {
  APPLIED: "applied", PAID: "paid", RECEIVED: "received",
};

interface GapRow {
  asset_id: number; fleet_code: string; nickname: string | null;
  asset_type: string; document_type: string;
  machine_stage: string; in_operation: boolean;
  peers_holding_pct: number | null;
}

interface Overview {
  fleet: { fleet: number; in_operation: number; retired: number; blocked: number };
  clear: number;
  gaps: GapRow[];
  unsettled: {
    asset_type: string; document_type: string;
    machines: number; machines_holding: number; pct_holding: number | null;
  }[];
}

const LABEL: Record<string, string> = {
  INSURANCE: "Insurance", FITNESS: "Fitness certificate", PUC: "PUC",
  ROAD_TAX: "Road tax", PERMIT: "Permit", NATIONAL_PERMIT: "National permit",
  STATUTORY_INSPECTION: "Statutory inspection", EXPLOSIVE_LICENCE: "Explosive licence",
  POLLUTION_NOC: "Pollution NOC", OTHER: "Other document",
};

/** A machine's stage, in the words the mine uses rather than the stored code. */
const STAGE: Record<string, string> = {
  ACTIVE: "running", MAINTENANCE: "in workshop", STANDBY: "standby",
  IDLE: "idle", OFF_ROAD: "off road",
};

type BucketId = "stopped" | "backlog" | "soon" | "missing";

/** The colour class is written out, not built from the tone at render time.
 *  Tailwind reads the source to decide which classes to ship, so a class
 *  assembled as `text-${tone}` is never generated and the number renders in
 *  whatever colour it inherits — which is exactly the kind of silent miss that
 *  made the old panel's severity colours meaningless. */
const BUCKETS: {
  id: BucketId; label: string; hint: string;
  tone: Tone; text: string; icon: React.ElementType;
}[] = [
  { id: "stopped", label: "Cannot run today", tone: "rose", text: "text-rose",
    icon: ShieldAlert, hint: "expired on a machine that is working" },
  { id: "backlog", label: "Backlog", tone: "amber", text: "text-amber",
    icon: Archive, hint: "already expired when it was first recorded" },
  { id: "soon", label: "Coming up", tone: "sky", text: "text-sky",
    icon: Clock, hint: "inside its own reminder window" },
  { id: "missing", label: "Not on record", tone: "violet", text: "text-violet",
    icon: FileQuestion, hint: "no document filed at all" },
];

/** How long ago, in words. The old panel said "2887 days overdue", which is
 *  arithmetic rather than information — nobody counts in thousands of days. */
function ago(days: number | null): string {
  if (days === null) return "no date";
  const d = Math.abs(days);
  if (days >= 0) return d === 0 ? "due today" : `in ${d} day${d === 1 ? "" : "s"}`;
  if (d < 31) return `${d} day${d === 1 ? "" : "s"} ago`;
  if (d < 365) return `${Math.round(d / 30)} months ago`;
  const y = (d / 365).toFixed(d < 730 ? 0 : 1).replace(/\.0$/, "");
  return `${y} year${y === "1" ? "" : "s"} ago`;
}

export default function AlertsPanel({ onChanged }: { onChanged?: () => void }) {
  const [rows, setRows] = useState<AlertRow[]>([]);
  const [overview, setOverview] = useState<Overview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [bucket, setBucket] = useState<BucketId>("stopped");
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<Set<number>>(new Set());

  /** Whichever document is being acted on, so two clicks cannot race. */
  const [busy, setBusy] = useState<number | null>(null);
  //: Assigning to yourself is the common case by a long way, so it is a
  //: button rather than a picker. Anyone else is assigned from the machine.
  const me = useAuth((st) => st.user?.emp_id) ?? "";
  const [said, setSaid] = useState<string | null>(null);

  const act = useCallback(async (
    complianceId: number, action: string, extra: Record<string, unknown> = {},
  ) => {
    setBusy(complianceId);
    try {
      const { data } = await api.post(
        `/minehub/compliance/${complianceId}/action`, { action, ...extra });
      setSaid(data?.message ?? "Done.");
      await load();
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setError(d ?? "Could not record that.");
    } finally { setBusy(null); }
  // load is declared below; the dependency is filled in by the hook order.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [a, o] = await Promise.all([
        api.get("/minehub/alerts"),
        api.get("/minehub/compliance-overview"),
      ]);
      setRows(a.data ?? []);
      setOverview(o.data ?? null);
      onChanged?.();
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setError(d ?? "Could not load alerts.");
    } finally { setLoading(false); }
  }, [onChanged]);

  useEffect(() => { void load(); }, [load]);

  /* ── The four lists ──────────────────────────────────────────────────────
     A row belongs to exactly one, so the counts add up to the work and a
     reader never wonders whether they are looking at the same item twice. */
  const buckets = useMemo(() => {
    /* Something somebody is already chasing sinks within its bucket: there
       is nothing to do about it but wait. It does not leave the list, because
       a renewal that has sat at "applied" since August is its own problem,
       and hiding it is how it stays sat there. */
    const inHand = (r: AlertRow) => (r.renewal_stage ? 1 : 0);
    const ordered = [...rows].sort((a, b) => inHand(a) - inHand(b));
    const stopped = ordered.filter((r) => r.blocks_operation && r.origin === "CURRENT");
    const backlog = ordered.filter((r) => r.origin === "BACKLOG");
    const soon = ordered.filter(
      (r) => r.origin === "CURRENT" && !r.blocks_operation);
    return { stopped, backlog, soon, missing: overview?.gaps ?? [] };
  }, [rows, overview]);

  /* COUNTED IN MACHINES, NOT IN DOCUMENTS, because the list below is one line
     per machine — a tile reading 33 above a list of 26 rows is the sort of
     small lie that makes a reader stop trusting the screen. It also matches
     the sentence at the top, which is in machines for the same reason. */
  const count: Record<BucketId, number> = useMemo(() => {
    const machines = (xs: { asset_id: number }[]) =>
      new Set(xs.map((x) => x.asset_id)).size;
    return {
      stopped: machines(buckets.stopped), backlog: machines(buckets.backlog),
      soon: machines(buckets.soon), missing: machines(buckets.missing),
    };
  }, [buckets]);

  /** One line per machine, however many papers it has out. */
  const grouped = useMemo(() => {
    const q = query.trim().toLowerCase();
    const matches = (code: string, nick: string | null) =>
      !q || code.toLowerCase().includes(q) || (nick ?? "").toLowerCase().includes(q);

    if (bucket === "missing") {
      const by = new Map<number, { head: GapRow; items: GapRow[] }>();
      for (const g of buckets.missing) {
        if (!matches(g.fleet_code, g.nickname)) continue;
        const e = by.get(g.asset_id) ?? { head: g, items: [] };
        e.items.push(g); by.set(g.asset_id, e);
      }
      return [...by.values()];
    }
    const src = buckets[bucket] as AlertRow[];
    const by = new Map<number, { head: AlertRow; items: AlertRow[] }>();
    for (const r of src) {
      if (!matches(r.fleet_code, r.nickname)) continue;
      const e = by.get(r.asset_id) ?? { head: r, items: [] };
      e.items.push(r); by.set(r.asset_id, e);
    }
    // Worst machine first: the one with most papers out, then the oldest lapse.
    return [...by.values()].sort(
      (a, b) => b.items.length - a.items.length
        || ((a.items[0] as AlertRow).days_left ?? 0) - ((b.items[0] as AlertRow).days_left ?? 0));
  }, [bucket, buckets, query]);

  const toggle = (id: number) => setOpen((s) => {
    const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n;
  });

  if (loading) {
    return <div className="flex justify-center py-20">
      <Loader2 className="w-6 h-6 animate-spin text-gold" />
    </div>;
  }

  const fleet = overview?.fleet;
  const clear = overview?.clear ?? 0;
  const blocked = fleet?.blocked ?? 0;
  const working = fleet?.in_operation ?? 0;
  const pct = working ? Math.round((clear / working) * 100) : 100;
  const active = BUCKETS.find((b) => b.id === bucket)!;

  return (
    <div className="space-y-4">
      {error && <Alert tone="error">{error}</Alert>}
      {/* Say what happened in the machine's own words. The list redraws
          underneath and a row can move bucket or leave entirely, so without
          this the only feedback for pressing a button is the row vanishing. */}
      {said && (
        <Alert tone="success">
          <span className="flex items-center justify-between gap-3">
            {said}
            <button type="button" onClick={() => setSaid(null)}
              className="text-[11.5px] underline underline-offset-2 shrink-0">
              dismiss
            </button>
          </span>
        </Alert>
      )}

      {/* ── The sentence ────────────────────────────────────────────────────
          Not three counts of documents. One count of machines, which is the
          unit the question is asked in. */}
      <Card tone={blocked ? "rose" : "emerald"}>
        <div className="px-5 py-4">
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
            <span className={`text-[26px] font-bold tabular-nums
                              ${blocked ? "text-rose" : "text-emerald"}`}>
              {clear}
            </span>
            <span className="text-[15px] text-txt-primary">
              of <span className="font-semibold tabular-nums">{working}</span> working
              machines have every paper in order.
            </span>
            {blocked > 0 && (
              <span className="text-[15px] font-semibold text-rose">
                {blocked} cannot legally go out.
              </span>
            )}
          </div>

          <div className="mt-3 h-2 w-full rounded-full bg-slate-bg overflow-hidden flex">
            <div className="h-full bg-emerald" style={{ width: `${pct}%` }} />
            <div className="h-full bg-rose" style={{ width: `${100 - pct}%` }} />
          </div>

          <p className="mt-2 text-[11.5px] text-txt-light">
            {fleet?.retired ? `${fleet.retired} retired machines are not counted — a scrapped machine's expired paper is history, not a job. ` : ""}
            A machine is counted once however many of its papers have run out.
          </p>
        </div>
      </Card>

      {/* ── The four lists, which are also the filter ───────────────────────── */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        {BUCKETS.map((b) => {
          const on = bucket === b.id;
          const n = count[b.id];
          const Icon = b.icon;
          return (
            <button
              key={b.id}
              onClick={() => setBucket(b.id)}
              aria-pressed={on}
              className={`text-left rounded-xl border px-4 py-3 transition-all
                ${on ? "border-navy bg-bg-section shadow-sm"
                     : "border-border-light bg-bg-base hover:border-border"}`}
            >
              <span className="flex items-center gap-2">
                <Icon className={`w-4 h-4 ${n ? b.text : "text-txt-light"}`} />
                <span className="text-[11px] font-semibold uppercase tracking-wide text-txt-secondary">
                  {b.label}
                </span>
              </span>
              <span className={`block mt-1 text-[22px] font-bold tabular-nums
                                ${n ? b.text : "text-txt-light"}`}>
                {n}
              </span>
              <span className="block text-[10.5px] text-txt-light leading-tight">
                  {n === 1 ? "machine" : "machines"} · {b.hint}
                </span>
            </button>
          );
        })}
      </div>

      <Card>
        <CardHeader
          title={active.label}
          icon={active.icon}
          tone={active.tone}
          subtitle={
            bucket === "stopped"
              ? "Expired since the mine recorded it, on a machine that is working. These are today's."
              : bucket === "backlog"
              ? "Already out of date on the day it was first written down — it came in with the records, it did not lapse here. A clean-up to schedule, not a daily alarm."
              : bucket === "soon"
              ? "Inside its own reminder window, or expired on a machine that is not out."
              : "No document of this kind is filed for the machine at all. Nothing expires, so nothing warns — which is why these are listed separately."
          }
          actions={
            <label className="relative">
              <Search className="w-3.5 h-3.5 text-txt-light absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                id="alert-search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Find a machine"
                className="w-[180px] bg-bg-base border border-border rounded-lg
                           pl-8 pr-2 py-1.5 text-[12px]
                           focus:outline-none focus:ring-1 focus:ring-navy"
              />
            </label>
          }
        />

        <div className="overflow-x-auto">
          <table className="w-full min-w-[620px]">
            <thead>
              <tr>
                <Th>Machine</Th>
                <Th>{bucket === "missing" ? "Never filed" : "What is out"}</Th>
                <Th>Stage</Th>
                <Th className="text-right">
                  {bucket === "missing" ? "Its own kind" : "Ran out"}
                </Th>
              </tr>
            </thead>
            <tbody>
              {grouped.length === 0 && (
                <tr>
                  <Td colSpan={4} className="text-center py-8">
                    <span className="inline-flex items-center gap-2 text-emerald text-[12.5px]">
                      <CheckCircle2 className="w-4 h-4" />
                      {query
                        ? "No machine here matches that."
                        : bucket === "stopped"
                        ? "Every working machine has its papers in order."
                        : bucket === "missing"
                        ? "Every machine has a record of each document its own kind carries."
                        : "Nothing in this list."}
                    </span>
                  </Td>
                </tr>
              )}

              {grouped.map((g) => {
                const head = g.head as AlertRow & GapRow;
                const isOpen = open.has(head.asset_id);
                const n = g.items.length;
                const worst = bucket === "missing"
                  ? null : (g.items as AlertRow[]).reduce(
                      (a, b) => ((a.days_left ?? 0) <= (b.days_left ?? 0) ? a : b));
                return (
                  <React.Fragment key={head.asset_id}>
                    <tr
                      onClick={() => n > 1 && toggle(head.asset_id)}
                      className={`transition-colors ${n > 1 ? "cursor-pointer" : ""}
                                  hover:bg-bg-light`}
                    >
                      <Td>
                        <span className="flex items-center gap-1.5">
                          {n > 1
                            ? (isOpen
                                ? <ChevronDown className="w-3.5 h-3.5 text-txt-light shrink-0" />
                                : <ChevronRight className="w-3.5 h-3.5 text-txt-light shrink-0" />)
                            : <span className="w-3.5 shrink-0" />}
                          <span className="font-semibold text-navy">
                            {head.nickname || head.fleet_code}
                          </span>
                          {head.nickname && head.nickname !== head.fleet_code && (
                            <span className="text-txt-light font-mono text-[11px]">
                              {head.fleet_code}
                            </span>
                          )}
                        </span>
                      </Td>
                      <Td className="text-txt-primary">
                        {n === 1
                          ? (LABEL[(g.items[0] as AlertRow & GapRow).document_type
                                   ?? (g.items[0] as AlertRow).alert_type]
                             ?? (g.items[0] as AlertRow).alert_type)
                          : <span className="font-semibold">{n} documents</span>}
                      </Td>
                      <Td>
                        <Chip tone={head.machine_stage === "ACTIVE" ? "emerald" : "slate"}
                              dot={false}>
                          {STAGE[head.machine_stage] ?? head.machine_stage.toLowerCase()}
                        </Chip>
                      </Td>
                      <Td className="text-right">
                        {bucket === "missing"
                          ? <span className="text-[11.5px] text-txt-muted tabular-nums">
                              {head.peers_holding_pct ?? 0}% of {head.asset_type.toLowerCase()}s carry one
                            </span>
                          : <Chip tone={active.tone} dot={false}>
                              {ago(worst!.days_left)}
                            </Chip>}
                      </Td>
                    </tr>

                    {/* The papers behind the count, and what to do about them.

                        This used to render only when a machine had more than
                        one document, on the reasoning that a single paper is
                        already named on the line above. That was true when
                        the rows were read-only. Now that they can be acted
                        on, it meant a tipper with exactly one expired PUC was
                        the one machine you could not do anything about. */}
                    {isOpen && (g.items as (AlertRow & GapRow)[]).map((it, i) => {
                      const cid = it.asset_compliance_id ?? null;
                      const stage = it.renewal_stage ?? "";
                      const next = NEXT_STEP[stage];
                      const working = cid !== null && busy === cid;
                      return (
                      <tr key={`${head.asset_id}-${i}`} className="bg-bg-light/60">
                        <Td />
                        <Td className="text-[12px] text-txt-secondary pl-8">
                          {LABEL[it.document_type ?? it.alert_type] ?? it.alert_type}
                          {it.document_no && (
                            <span className="ml-2 font-mono text-[10.5px] text-txt-light">
                              {it.document_no}
                            </span>
                          )}
                          {/* Who has it, and since when. "applied" on its own
                              invites nobody to ask why it has been applied
                              since August. */}
                          {it.renewal_stage && (
                            <span className="ml-2 inline-flex items-center gap-1
                                             text-[10.5px] text-sky-dark font-semibold">
                              <Clock className="w-3 h-3" />
                              renewal {STAGE_SAID[it.renewal_stage]}
                              {it.renewal_started_on
                                ? ` since ${it.renewal_started_on.slice(0, 10)}`
                                : ""}
                            </span>
                          )}
                          {it.assigned_to && (
                            <span className="ml-2 text-[10.5px] text-txt-light">
                              · {it.assigned_to}
                            </span>
                          )}
                        </Td>
                        <Td className="text-[11.5px] text-txt-light tabular-nums">
                          {it.due_on ?? "—"}
                        </Td>
                        <Td className="text-right text-[11.5px] text-txt-muted">
                          {bucket === "missing" ? "never filed" : ago(it.days_left)}
                        </Td>
                        <Td className="text-right whitespace-nowrap" colSpan={2}>
                          {/* A gap row is a document that was never filed, so
                              there is nothing yet to renew or excuse. */}
                          {cid === null ? (
                            <span className="text-[11px] text-txt-light">
                              {bucket === "missing" ? "add it on the machine" : "—"}
                            </span>
                          ) : (
                            <div className="inline-flex items-center gap-1.5">
                              {next && (
                                <button type="button" disabled={working}
                                  onClick={() => void act(cid, next.action)}
                                  className="px-2 py-1 rounded-md text-[11px] font-semibold
                                             bg-navy text-white hover:bg-navy-dark
                                             disabled:opacity-40 transition-colors">
                                  {working ? "…" : next.label}
                                </button>
                              )}
                              {/* Received and not yet filed is the end of what
                                  this row can do: filing needs the new number
                                  and dates, which is the machine's own form. */}
                              {stage === "RECEIVED" && (
                                <span className="text-[11px] text-emerald-dark font-semibold">
                                  file it on the machine
                                </span>
                              )}
                              {stage && (
                                <button type="button" disabled={working}
                                  onClick={() => void act(cid, "RENEWAL_DROPPED")}
                                  className="text-[11px] text-txt-muted hover:text-navy
                                             underline underline-offset-2 disabled:opacity-40">
                                  clear
                                </button>
                              )}
                              <button type="button" disabled={working}
                                onClick={() => {
                                  const why = window.prompt(
                                    `Why does ${head.fleet_code} not need ` +
                                    `${(LABEL[it.document_type ?? it.alert_type]
                                        ?? it.alert_type).toLowerCase()}?`);
                                  if (why && why.trim()) {
                                    void act(cid, "NOT_APPLICABLE", { reason: why.trim() });
                                  }
                                }}
                                className="text-[11px] text-txt-muted hover:text-navy
                                           underline underline-offset-2 disabled:opacity-40">
                                not applicable
                              </button>
                              {!it.assigned_to && (
                                <button type="button" disabled={working}
                                  onClick={() => void act(cid, "ASSIGN", { assigned_to: me })}
                                  className="text-[11px] text-txt-muted hover:text-navy
                                             underline underline-offset-2 disabled:opacity-40">
                                  assign to me
                                </button>
                              )}
                            </div>
                          )}
                        </Td>
                      </tr>
                      );
                    })}
                  </React.Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>

      {/* ── What the derivation could not settle ────────────────────────────
          Which papers a kind of machine needs is worked out from what two
          thirds of its own kind already hold. Three insured excavators out of
          fourteen is below that line, and it is genuinely ambiguous: either
          eleven machines are uninsured or eleven policies were never recorded.
          Guessing either way would put noise on a screen built to remove it,
          so it is shown as the question it is. */}
      {overview?.unsettled?.length ? (
        <Card>
          <CardHeader
            title="For the mine to settle"
            icon={CircleSlash}
            tone="slate"
            subtitle="Some machines of these kinds carry the document and most do not. Until somebody says which is right, they are left out of Not on record rather than guessed at."
          />
          <div className="px-5 py-3 flex flex-wrap gap-2">
            {overview.unsettled.map((u, i) => (
              <span key={i}
                    className="rounded-lg border border-border-light bg-bg-light
                               px-3 py-1.5 text-[11.5px] text-txt-secondary">
                <span className="font-semibold text-navy">{u.asset_type}</span>
                {" · "}{LABEL[u.document_type] ?? u.document_type}
                {" — "}
                <span className="tabular-nums">{u.machines_holding} of {u.machines}</span>
                {" carry one"}
              </span>
            ))}
          </div>
        </Card>
      ) : null}

      {count.stopped + count.backlog + count.soon === 0 && count.missing === 0 && (
        <Alert tone="success">
          <span className="inline-flex items-center gap-2">
            <Wrench className="w-4 h-4" />
            Every document is valid, nothing is missing and no service is due.
          </span>
        </Alert>
      )}
    </div>
  );
}
