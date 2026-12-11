"use client";
/**
 * Email Access — who is posted the Executive Summary, and when.
 *
 * WHY THIS LIVES IN ACCESS CONTROL. Deciding who receives the mine's figures
 * by mail is an access decision. It is just not one the roles screen can
 * express: a permission governs who may open a page, and an exported report
 * has left the dashboard. Nothing checks a permission once an attachment is
 * sitting in somebody's inbox, and the attachment is the whole report.
 *
 * TWO PERMISSIONS, NOT ONE. `report.email.view` reads this screen;
 * `report.email.manage` changes it, and is marked sensitive in migration 150.
 * Reading the list tells you who gets the report. Holding the other one lets
 * you add yourself — or anyone — to it.
 *
 * WHY AN ADDRESS CAN BE TYPED. Of the 959 people on the employee master who
 * are not Withdrawn, 545 carry no email at all and 102 carry the literal
 * string 'NA'. A name search that only offered people who already had an
 * address would hide the majority of the mine, so the box accepts one typed
 * by hand and records that it was typed (source=manual) rather than taken
 * from HR.
 *
 * WHAT THE ALLOWLIST IS FOR. The master also carries addresses outside the
 * company — projects@balaji-castings.com is on it today. The report carries
 * production and cost figures, so an address outside the allowed domains is
 * refused by the server and shown here as undeliverable rather than quietly
 * dropped at 14:00.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Loader2, Mail, MailCheck, MailX, Clock, Users, Search, Plus, Trash2,
  AlertTriangle, CheckCircle2, XCircle, History, Send, Eye, Save,
  FileText, AtSign, CornerUpRight, Bold, Italic, List, ListOrdered,
  Eraser, Link as LinkIcon, X,
} from "lucide-react";
import api from "@/lib/api";
import {
  Alert, Button, Card, CardHeader, Chip, EmptyRow, Field, Td, Th,
  filterSelectClass, inputClass, type Tone,
} from "./ui";

/* ── Shapes, as the server sends them ─────────────────────────────────────── */
interface Schedule {
  schedule_id: number;
  report_key: string;
  send_at: string | null;
  days: number[];
  date_window: string;
  view_state: ViewState;
  enabled: boolean;
  updated_by: string | null;
  updated_at: string | null;
}
interface ViewState {
  plant_output: { loc: string; picked: string[]; param: string };
}
/** ONE OUTGOING MAIL: its own subject, covering note, To and Cc.
 *
 *  A mail has exactly one body, so giving the HODs and management different
 *  words means two mails. The attachment is rendered once per run and shared
 *  by all of them — see migration 175. */
interface Circulation {
  circulation_id: number;
  name: string;
  subject: string | null;
  body_html: string | null;
  sort_order: number;
  enabled: boolean;
  people: number;
  to_count: number;
  cc_count: number;
}

interface Recipient {
  recipient_id: number;
  circulation_id: number;
  circulation: string;
  emp_id: string | null;
  email: string;
  display_name: string | null;
  kind: string;
  source: string;
  active: boolean;
  added_by: string | null;
  added_at: string;
  deliverable: boolean;
}
interface Employee {
  emp_id: string;
  name: string;
  department: string | null;
  designation: string | null;
  email: string | null;
  deliverable: boolean;
}
interface Run {
  run_id: number;
  run_for: string;
  trigger_kind: string;
  status: string;
  started_at: string;
  finished_at: string | null;
  bytes: number | null;
  recipients: number | null;
  attempt: number | null;
  error: string | null;
}
interface MailConfig {
  configured: boolean;
  missing: string[];
  host: string | null;
  port: number | null;
  /* These three are spelled as mailer.describe() spells them. The panel used
     to read `security` and `from`, which have never existed on the wire. */
  secure: string;
  from_name: string | null;
  from_address: string | null;
  authenticated: boolean;
  allowed_domains: string[];
}
/** Somebody picked but not yet committed. `deliverable` is null for a typed
 *  address -- only the server knows whether it passes the domain rule. */
interface Staged {
  key: string;
  emp_id: string | null;
  name: string;
  email: string;
  source: "master" | "manual";
  deliverable: boolean | null;
  kind: "to" | "cc";
}

interface Preview {
  circulation_id: number;
  circulation: string;
  subject: string;
  html: string;
  from: string | null;
  to: string[];
  cc: string[];
  covers: { from: string; to: string };
  placeholders: Record<string, string>;
  defaults: { subject: string; body_html: string };
  using_default: { subject: boolean; body_html: boolean };
}

interface Overview {
  report: { key: string; label: string };
  schedule: Schedule;
  circulations: Circulation[];
  recipients: Recipient[];
  runs: Run[];
  mail: MailConfig;
  date_windows: { key: string; label: string }[];
  may_manage: boolean;
}

/* ── The chart's own vocabulary ───────────────────────────────────────────
   Mirrors frontend/src/lib/plantOutputTrend.ts and the server's PLANT_CODES /
   PARAM_KEYS. Written out rather than imported so this panel does not pull the
   whole chart module (and ECharts with it) into the Access Control bundle. */
const LOCATIONS = [
  { code: "ALL", label: "All locations" },
  { code: "1100", label: "Balasore" },
  { code: "1110", label: "Sukinda" },
];
const PARAMS = [
  { key: "cr", label: "Cr%" }, { key: "si", label: "Si%" },
  { key: "c", label: "C%" }, { key: "p", label: "P%" }, { key: "s", label: "S%" },
];
const DAYS = [
  { n: 1, label: "Mon" }, { n: 2, label: "Tue" }, { n: 3, label: "Wed" },
  { n: 4, label: "Thu" }, { n: 5, label: "Fri" }, { n: 6, label: "Sat" },
  { n: 7, label: "Sun" },
];

const STATUS: Record<string, { label: string; tone: Tone; icon: React.ElementType }> = {
  sent:    { label: "Sent",    tone: "emerald", icon: CheckCircle2 },
  failed:  { label: "Failed",  tone: "rose",    icon: XCircle },
  running: { label: "Running", tone: "sky",     icon: Loader2 },
  queued:  { label: "Queued",  tone: "amber",   icon: Clock },
};

function errOf(e: unknown, fallback: string): string {
  const d = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
  return typeof d === "string" && d ? d : fallback;
}

function when(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("en-IN", {
    day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: false,
  });
}

function sizeOf(b: number | null): string {
  if (!b) return "—";
  return b >= 1024 * 1024 ? `${(b / 1024 / 1024).toFixed(1)} MB` : `${Math.round(b / 1024)} KB`;
}

/* ─────────────────────────────────────────────────────────────────────────── */
/* ── The panel ────────────────────────────────────────────────────────────────
 *
 *  ONE card, a status strip, four tabs, one Save.
 *
 *  It was five stacked cards, each with its own Save button, and the two
 *  send actions buried at the bottom of the recipient list. That shape caused
 *  real losses, not just clutter:
 *
 *    - Each card saved only ITS fields but the response replaced the whole
 *      draft, so editing the wording and then saving the schedule threw the
 *      wording away without a word.
 *    - The On/Off switch saved immediately, with the same effect on anything
 *      half-typed beside it.
 *
 *  One draft, one dirty flag, one Save makes both impossible rather than
 *  unlikely. The switch stays instant -- a switch that needs a Save press is
 *  not a switch -- but it is held while there are unsaved edits, and says so.
 */
type TabId = "recipients" | "message" | "schedule" | "history";

export default function EmailAccessPanel() {
  const [data, setData] = useState<Overview | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [tab, setTab] = useState<TabId>("recipients");
  /* WHICH MAIL is being looked at. Shared by the Recipients and Message tabs
     so switching between them does not also switch audience — "who gets this
     one" and "what this one says" are two views of the same object. */
  const [circId, setCircId] = useState<number | null>(null);

  /* The schedule being edited. Held separately from `data` so a half-typed
     time is never what the rest of the screen reads. */
  const [draft, setDraft] = useState<Schedule | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setErr(null);
    try {
      const r = await api.get<Overview>("/report-email/overview");
      setData(r.data);
      setDraft(r.data.schedule);
    } catch (e) {
      setErr(errOf(e, "Could not load the email settings."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  /* A success message is news for a moment and furniture after that. */
  useEffect(() => {
    if (!note) return;
    const t = setTimeout(() => setNote(null), 6000);
    return () => clearTimeout(t);
  }, [note]);

  const may = data?.may_manage ?? false;

  /* EVERY editable field, in one place. Adding a field to the schedule and
     forgetting it here is how an edit silently fails to save, so the list is
     deliberately exhaustive rather than clever. */
  const changed = useMemo<(keyof Schedule)[]>(() => {
    if (!draft || !data) return [];
    const s = data.schedule;
    const out: (keyof Schedule)[] = [];
    if (draft.send_at !== s.send_at) out.push("send_at");
    if (JSON.stringify(draft.days) !== JSON.stringify(s.days)) out.push("days");
    if (draft.date_window !== s.date_window) out.push("date_window");
    if (JSON.stringify(draft.view_state) !== JSON.stringify(s.view_state)) out.push("view_state");
    return out;
  }, [draft, data]);
  const dirty = changed.length > 0;

  /* Only the Schedule tab edits the schedule now. The wording belongs to a
     circulation and saves itself, through its own endpoint. */
  const dirtyTabs = useMemo(
    () => (changed.length ? new Set<TabId>(["schedule"]) : new Set<TabId>()),
    [changed]);

  const save = async () => {
    if (!draft || !dirty) return;
    setSaving(true); setErr(null); setNote(null);
    try {
      const patch: Partial<Schedule> = {};
      for (const f of changed) (patch as Record<string, unknown>)[f] = draft[f];
      const r = await api.put<Schedule>("/report-email/schedule", patch);
      setData((d) => (d ? { ...d, schedule: r.data } : d));
      setDraft(r.data);
      setNote("Saved.");
    } catch (e) {
      setErr(errOf(e, "Could not save."));
    } finally {
      setSaving(false);
    }
  };

  const toggle = async (on: boolean) => {
    setSaving(true); setErr(null); setNote(null);
    try {
      const r = await api.put<Schedule>("/report-email/schedule", { enabled: on });
      setData((d) => (d ? { ...d, schedule: r.data } : d));
      setDraft((d) => (d ? { ...d, enabled: r.data.enabled } : d));
      setNote(on ? "The report will now be posted on schedule."
                 : "Switched off. Nothing will be posted until it is switched back on.");
    } catch (e) {
      setErr(errOf(e, "Could not change that."));
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <div className="py-16 flex items-center justify-center gap-2 text-txt-muted text-[13px]">
        <Loader2 className="w-4 h-4 animate-spin" /> Loading email settings…
      </div>
    );
  }
  if (!data || !draft) {
    return <Alert tone="error">{err || "The email settings are unavailable."}</Alert>;
  }

  const live = data.recipients.filter((r) => r.active);
  const to = live.filter((r) => r.kind === "to");
  const cc = live.filter((r) => r.kind === "cc");
  const undeliverable = live.filter((r) => !r.deliverable).length;

  /* The mail being looked at. Falls back to the first, which is what a report
     with only one circulation always has. */
  const circs = data.circulations ?? [];
  const circ = circs.find((c) => c.circulation_id === circId) ?? circs[0] ?? null;

  const tabs: { id: TabId; label: string; count?: number; icon: React.ElementType }[] = [
    { id: "recipients", label: "Recipients", count: live.length, icon: Users },
    { id: "message",    label: "Message",    count: circs.length > 1 ? circs.length : undefined,
                                                             icon: FileText },
    { id: "schedule",   label: "Schedule",                       icon: Clock },
    { id: "history",    label: "History",  count: data.runs.length, icon: History },
  ];

  return (
    <div className="space-y-4">
      {err && <Alert tone="error">{err}</Alert>}
      {note && <Alert tone="success">{note}</Alert>}

      {!may && (
        <Alert tone="info">
          You can see who is on the list, but not change it. Changing it needs
          the <strong>report.email.manage</strong> permission, which is granted
          from People &amp; Access.
        </Alert>
      )}

      <Card>
        <StatusStrip data={data} to={to.length} cc={cc.length}
                     undeliverable={undeliverable} may={may} saving={saving}
                     dirty={dirty} onToggle={toggle} />

        {/* ── Tabs, and the one Save ──────────────────────────────────── */}
        <div className="border-t border-border flex flex-wrap items-center
                        gap-y-2 px-2 bg-bg-light/60">
          <div className="flex flex-wrap">
            {tabs.map((t) => {
              const on = tab === t.id;
              return (
                <button key={t.id} type="button" onClick={() => setTab(t.id)}
                  className={`relative flex items-center gap-1.5 px-3.5 py-2.5
                              text-[12.5px] font-semibold transition-colors
                              border-b-2 -mb-px
                    ${on ? "border-navy text-navy"
                         : "border-transparent text-txt-muted hover:text-txt-secondary"}`}>
                  <t.icon className="w-3.5 h-3.5" />
                  {t.label}
                  {t.count !== undefined && (
                    <span className={`text-[10.5px] font-bold rounded-full px-1.5 py-px
                      ${on ? "bg-navy text-white" : "bg-border-light text-txt-muted"}`}>
                      {t.count}
                    </span>
                  )}
                  {/* An unsaved edit on a tab you are not looking at is the
                      thing the old screen lost. Here it is marked. */}
                  {dirtyTabs.has(t.id) && (
                    <span title="Unsaved changes"
                          className="w-1.5 h-1.5 rounded-full bg-gold" />
                  )}
                </button>
              );
            })}
          </div>

          {may && (
            <div className="ml-auto flex items-center gap-2 pr-2">
              {dirty && (
                <>
                  <span className="text-[11.5px] text-gold-dark font-semibold">
                    {changed.length} unsaved {changed.length === 1 ? "change" : "changes"}
                  </span>
                  <Button variant="ghost" size="sm" disabled={saving}
                          onClick={() => setDraft(data.schedule)}>
                    Discard
                  </Button>
                </>
              )}
              <Button variant="primary" size="sm" disabled={!dirty || saving} onClick={save}>
                {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        : <Save className="w-3.5 h-3.5" />}
                Save
              </Button>
            </div>
          )}
        </div>

        {(tab === "recipients" || tab === "message") && circ && (
          <CirculationBar circs={circs} active={circ} may={may}
                          onPick={setCircId} onChanged={load}
                          onError={setErr} onNote={setNote} />
        )}

        {tab === "recipients" && (
          circ
            ? <RecipientsCard
                circ={circ} may={may} mail={data.mail}
                recipients={live.filter((r) => r.circulation_id === circ.circulation_id)}
                allEmails={live.map((r) => r.email)} circs={circs}
                onChanged={load} onError={setErr} onNote={setNote} />
            : <div className="px-5 py-6 text-[12.5px] text-txt-muted">
                This report has no circulation to put anybody on.
              </div>
        )}
        {tab === "message" && circ && (
          <MessageCard circ={circ} may={may}
                       onChanged={load} onError={setErr} onNote={setNote} />
        )}
        {tab === "schedule" && (
          <ScheduleCard draft={draft} setDraft={setDraft}
                        windows={data.date_windows} may={may} />
        )}
        {tab === "history" && <RunsCard runs={data.runs} />}

        {/* ── What you can do right now ───────────────────────────────────
            Sending is an action on the REPORT, not on the recipient list it
            used to be buried inside. It stays visible whichever tab is open,
            because "check the list, then send" was two scrolls apart. */}
        {may && data.mail.configured && (
          <div className="border-t border-border bg-bg-light/60">
            <TestSend busy={saving} setBusy={setSaving}
                      onError={setErr} onNote={setNote} />
            <SendNow recipients={live.filter((r) => r.deliverable).length}
                     busy={saving} setBusy={setSaving}
                     onError={setErr} onNote={setNote} onDone={load} />
          </div>
        )}
      </Card>
    </div>
  );
}

/* ── Is this working, and what happens next ───────────────────────────────── */
/** The four things somebody opening this tab wants to know before anything
 *  else: is it on, who gets it, when is the next one, and did the last one
 *  arrive. Everything else is a tab away. */
function StatusStrip({ data, to, cc, undeliverable, may, saving, dirty, onToggle }: {
  data: Overview; to: number; cc: number; undeliverable: number;
  may: boolean; saving: boolean; dirty: boolean;
  onToggle: (on: boolean) => void;
}) {
  const s = data.schedule;
  const last = data.runs[0];
  const blocked = !data.mail.configured || to === 0;
  /* TODAY MAY ALREADY BE SPOKEN FOR. One scheduled run per business day is
     the idempotency key from migration 150 — it is what stops two workers
     mailing the mine's figures twice. So moving the time forward does NOT
     buy another run today, and saying "next today 16:10" when 16:10 can
     never fire is the screen telling a lie somebody then waits on. */
  const todayISO = new Date().toISOString().slice(0, 10);
  const todayDone = data.runs.find(
    (r) => r.run_for === todayISO && r.trigger_kind === "schedule"
        && (r.status === "sent" || r.status === "running"));
  const next = s.enabled && !blocked
    ? nextRun(s.send_at, s.days, Boolean(todayDone)) : null;

  return (
    <div className={`px-5 py-4 ${s.enabled && !blocked
                     ? "bg-emerald-bg/40" : "bg-amber-bg/40"}`}>
      <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
        <div className="flex items-start gap-3 min-w-0 flex-1">
          {s.enabled && !blocked
            ? <MailCheck className="w-5 h-5 text-emerald shrink-0 mt-0.5" />
            : <MailX className="w-5 h-5 text-amber shrink-0 mt-0.5" />}
          <div className="min-w-0">
            <p className="text-[14px] font-semibold text-navy">
              {!s.enabled
                ? `${data.report.label} is switched off`
                : blocked
                  ? `${data.report.label} cannot go out`
                  : `${data.report.label} goes out at ${s.send_at}`}
            </p>
            <p className="text-[12px] text-txt-secondary mt-0.5">
              {!s.enabled ? "Nothing is posted until it is switched on."
               : blocked ? (!data.mail.configured
                   ? `The mail server is not configured — missing ${data.mail.missing.join(", ")}.`
                   : "Nobody is in To, so there is nobody to address it to.")
               : <>
                   <strong className="text-navy">{to}</strong> in To
                   {cc > 0 && <> · <strong className="text-navy">{cc}</strong> in Cc</>}
                   {" · "}
                   {DAYS.filter((d) => s.days.includes(d.n)).map((d) => d.label).join(", ")}
                   {next && <> · next {next}</>}
                   {todayDone && (
                     <> · <span className="text-txt-muted">today&rsquo;s run
                       already went at {when(todayDone.started_at).split(", ")[1]
                                        ?? when(todayDone.started_at)}</span></>
                   )}
                 </>}
            </p>
          </div>
        </div>

        {may && (
          <label className={`flex items-center gap-2.5 shrink-0 ${
                  dirty ? "cursor-not-allowed" : "cursor-pointer"}`}
                 title={dirty
                   ? "Save or discard your changes first — switching reloads the schedule from the server."
                   : s.enabled ? "Stop posting this report" : "Start posting this report"}>
            <span className="text-[12px] font-semibold text-txt-secondary">
              {s.enabled ? "On" : "Off"}
            </span>
            <input type="checkbox" checked={s.enabled} disabled={saving || dirty}
                   onChange={(e) => onToggle(e.target.checked)}
                   className="w-4 h-4 accent-emerald disabled:opacity-40" />
          </label>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2 mt-3">
        {data.mail.configured ? (
          <Chip tone="slate" dot={false}
                title={`${data.mail.host}:${data.mail.port} · ${data.mail.secure}`}>
            from {fromLine(data.mail)}
          </Chip>
        ) : (
          <Chip tone="rose" title={`Missing: ${data.mail.missing.join(", ")}`}>
            Mail server not configured
          </Chip>
        )}
        {undeliverable > 0 && (
          <Chip tone="rose" title="Outside the allowed domains — these are not sent to">
            {undeliverable} undeliverable
          </Chip>
        )}
        {last ? (
          <Chip tone={STATUS[last.status]?.tone ?? "slate"}>
            Last run {STATUS[last.status]?.label ?? last.status} · {when(last.started_at)}
            {last.bytes ? ` · ${sizeOf(last.bytes)}` : ""}
          </Chip>
        ) : <Chip tone="slate" dot={false}>Never run</Chip>}
      </div>
    </div>
  );
}

/** The From line as the recipient's mail client will show it.
 *
 *  This read `mail.from` and `mail.security`, and the server has never sent
 *  either -- describe() returns from_name / from_address / secure. Both came
 *  out `undefined`: an empty chip, and a tooltip reading "host:587 ·
 *  undefined". Nothing errored, so nothing said so. */
function fromLine(m: MailConfig): string {
  const addr = (m.from_address ?? "").trim();
  if (!addr) return "— not configured —";
  const name = (m.from_name ?? "").trim();
  return name ? `${name} <${addr}>` : addr;
}

/** The next time the schedule actually fires, in the mine's own clock.
 *
 *  `todayDone` means today's scheduled run has already been sent, so today is
 *  skipped however the clock reads. */
function nextRun(sendAt: string | null, days: number[],
                 todayDone = false): string | null {
  if (!sendAt || !days.length) return null;
  const [h, m] = sendAt.split(":").map(Number);
  if (Number.isNaN(h) || Number.isNaN(m)) return null;
  const now = new Date();
  for (let i = 0; i < 8; i++) {
    const d = new Date(now);
    d.setDate(now.getDate() + i);
    d.setHours(h, m, 0, 0);
    /* The server stores ISO weekdays, 1 = Monday; getDay() puts Sunday at 0. */
    const iso = d.getDay() === 0 ? 7 : d.getDay();
    if (!days.includes(iso) || d <= now) continue;
    const today = d.toDateString() === now.toDateString();
    if (today && todayDone) continue;
    const tomorrow = i === 1;
    const at = d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
    if (today) return `today ${at}`;
    if (tomorrow) return `tomorrow ${at}`;
    return `${d.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" })} ${at}`;
  }
  return null;
}

/* ── Which mail ───────────────────────────────────────────────────────────── */
/** The report's circulations as a row of pills, above both tabs that care.
 *
 *  A circulation is ONE OUTGOING MAIL. A mail has exactly one body, so the
 *  mine's "different wording for the HODs and for management" is two mails,
 *  not one mail with two notes in it. The attachment is rendered once per run
 *  and shared by all of them — the browser does not run three times.
 *
 *  With a single circulation this bar still shows, deliberately: it is the
 *  only thing on the screen that says a second one is possible.
 */
function CirculationBar({ circs, active, may, onPick, onChanged, onError, onNote }: {
  circs: Circulation[]; active: Circulation; may: boolean;
  onPick: (id: number) => void;
  onChanged: () => Promise<void>;
  onError: (s: string | null) => void; onNote: (s: string | null) => void;
}) {
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);

  const create = async () => {
    const n = name.trim();
    if (!n) return;
    setBusy(true); onError(null);
    try {
      const r = await api.post<{ circulation_id: number; name: string }>(
        "/report-email/circulations", { name: n });
      onNote(`“${r.data.name}” added. It has nobody on it yet, so it will not be sent.`);
      setName(""); setAdding(false);
      await onChanged();
      onPick(r.data.circulation_id);
    } catch (e) {
      onError(errOf(e, "Could not add that circulation."));
    } finally { setBusy(false); }
  };

  return (
    <div className="px-5 py-3 border-t border-border bg-bg-base
                    flex flex-wrap items-center gap-2">
      <span className="text-[11px] font-bold uppercase tracking-wider text-txt-light mr-1">
        Mail
      </span>

      {circs.map((c) => {
        const on = c.circulation_id === active.circulation_id;
        return (
          <button key={c.circulation_id} type="button"
            onClick={() => onPick(c.circulation_id)}
            title={c.enabled
              ? `${c.to_count} in To, ${c.cc_count} in Cc`
              : "Switched off — this one is not sent"}
            className={`flex items-center gap-2 px-3 py-1.5 rounded-lg border
                        text-[12px] font-semibold transition-colors
              ${on ? "border-navy bg-navy text-white"
                   : "border-border bg-bg-light text-txt-secondary hover:border-navy/40"}`}>
            {!c.enabled && <MailX className="w-3.5 h-3.5 opacity-70" />}
            <span className={c.enabled ? "" : "line-through opacity-70"}>{c.name}</span>
            <span className={`text-[10.5px] font-bold rounded-full px-1.5 py-px
              ${on ? "bg-white/20" : c.people ? "bg-border-light" : "bg-amber-bg text-amber-dark"}`}>
              {c.people}
            </span>
          </button>
        );
      })}

      {may && !adding && (
        <Button variant="secondary" size="sm" onClick={() => setAdding(true)}>
          <Plus className="w-3.5 h-3.5" /> New mail
        </Button>
      )}

      {may && adding && (
        <span className="flex items-center gap-2">
          <input autoFocus value={name} onChange={(e) => setName(e.target.value)}
                 onKeyDown={(e) => {
                   if (e.key === "Enter") { e.preventDefault(); void create(); }
                   if (e.key === "Escape") { setAdding(false); setName(""); }
                 }}
                 placeholder="e.g. Management"
                 className={`${inputClass} h-8 w-[190px] text-[12px]`} />
          <Button variant="primary" size="sm" disabled={!name.trim() || busy}
                  onClick={create}>
            {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Plus className="w-3.5 h-3.5" />}
            Add
          </Button>
          <Button variant="ghost" size="sm"
                  onClick={() => { setAdding(false); setName(""); }}>
            Cancel
          </Button>
        </span>
      )}

      {circs.length > 1 && (
        <span className="ml-auto text-[11px] text-txt-muted max-w-[34ch]">
          {circs.filter((c) => c.enabled && c.people > 0).length} mails go out
          each run, all carrying the same attachment.
        </span>
      )}
    </div>
  );
}

/* ── When, over what dates, and what the file opens on ────────────────────── */
function ScheduleCard({ draft, setDraft, windows, may }: {
  draft: Schedule; setDraft: (s: Schedule) => void;
  windows: { key: string; label: string }[];
  may: boolean;
}) {
  const po = draft.view_state?.plant_output
          ?? { loc: "ALL", picked: [], param: "cr" };
  const setPo = (patch: Partial<ViewState["plant_output"]>) =>
    setDraft({ ...draft, view_state: { plant_output: { ...po, ...patch } } });

  const toggleDay = (n: number) => {
    const has = draft.days.includes(n);
    // At least one day, or the server refuses it — say so here rather than
    // letting the save fail.
    if (has && draft.days.length === 1) return;
    setDraft({ ...draft, days: has ? draft.days.filter((d) => d !== n)
                                   : [...draft.days, n].sort((a, b) => a - b) });
  };

  return (
    <>
      <CardHeader
        title="When it goes out" icon={Clock} tone="sky" subtitleOnIcon
        subtitle="The time is read in the mine's own clock. A day the schedule does not cover is simply skipped."
      />
      <div className="px-5 py-4 grid gap-5 md:grid-cols-2">
        <div className="space-y-4">
          <Field label="Time of day" hint="24-hour, the mine's local clock.">
            <input type="time" value={draft.send_at ?? "14:00"} disabled={!may}
                   onChange={(e) => setDraft({ ...draft, send_at: e.target.value })}
                   className={inputClass} />
          </Field>

          <Field label="Days" hint="At least one.">
            <div className="flex flex-wrap gap-1.5">
              {DAYS.map((d) => {
                const on = draft.days.includes(d.n);
                return (
                  <button key={d.n} type="button" disabled={!may}
                    onClick={() => toggleDay(d.n)}
                    className={`px-2.5 py-1.5 rounded-lg text-[11.5px] font-semibold border transition-colors
                      disabled:opacity-50 disabled:cursor-not-allowed
                      ${on ? "border-gold bg-gold/10 text-gold-dark"
                           : "border-border bg-bg-base text-txt-muted hover:border-navy/30"}`}>
                    {d.label}
                  </button>
                );
              })}
            </div>
          </Field>

          <Field label="Dates the report covers"
                 hint="Month to date ends on the last day that has ENDED — a run at 14:00 asking for today would be asking for a day still in progress.">
            <select value={draft.date_window} disabled={!may}
                    onChange={(e) => setDraft({ ...draft, date_window: e.target.value })}
                    className={`${filterSelectClass(true)} w-full`}>
              {windows.map((w) => <option key={w.key} value={w.key}>{w.label}</option>)}
            </select>
          </Field>
        </div>

        <div className="space-y-4">
          {/* ── THE OPENING VIEW ───────────────────────────────────────────
              Not a filter on the contents. The file carries every row either
              way; this is only where the chart's controls are parked when the
              mail is opened, and the reader moves them afterwards. */}
          <div className="rounded-xl ring-1 ring-sky-ring bg-sky-bg/40 px-4 py-3.5">
            <div className="flex items-center gap-2 mb-1">
              <Eye className="w-4 h-4 text-sky" />
              <h3 className="text-[12.5px] font-semibold text-navy">What the file opens on</h3>
            </div>
            <p className="text-[11.5px] text-txt-muted mb-3 max-w-[52ch]">
              The Plant Output chart in the emailed file is live — every location
              and every furnace travels with it. This is only where its controls
              start; whoever opens the mail can change them.
            </p>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Location">
                <select value={po.loc} disabled={!may}
                        onChange={(e) => setPo({ loc: e.target.value, picked: [] })}
                        className={`${filterSelectClass(po.loc !== "ALL")} w-full`}>
                  {LOCATIONS.map((l) => <option key={l.code} value={l.code}>{l.label}</option>)}
                </select>
              </Field>
              <Field label="Analysis">
                <select value={po.param} disabled={!may}
                        onChange={(e) => setPo({ param: e.target.value })}
                        className={`${filterSelectClass(po.param !== "cr")} w-full`}>
                  {PARAMS.map((p) => <option key={p.key} value={p.key}>{p.label}</option>)}
                </select>
              </Field>
            </div>
            <p className="text-[11px] text-txt-light mt-2.5">
              {po.picked.length === 0
                ? "Furnaces: all of them."
                : `Furnaces pinned: ${po.picked.join(", ")}`}
              {po.picked.length > 0 && may && (
                <button type="button" onClick={() => setPo({ picked: [] })}
                        className="ml-2 text-sky font-semibold hover:underline">
                  show all furnaces
                </button>
              )}
            </p>
          </div>
        </div>
      </div>
    </>
  );
}

/* ── The note editor ──────────────────────────────────────────────────────── */
/** A WRITING SURFACE, NOT A MARKUP BOX.
 *
 *  The first version of this screen put the body in a monospace textarea full
 *  of `<p style="margin:0 0 14px">`. The people who write this note run the
 *  mine's MIS; asking them to hand-edit HTML to change a sentence is asking
 *  them never to change it. So: a toolbar, a surface that shows what it will
 *  look like, and the tags kept out of sight.
 *
 *  `contentEditable` is deliberately uncontrolled — React must not re-render
 *  its children from state on every keystroke, or the caret jumps to the
 *  start of the line on the second character. The DOM is written once on
 *  mount and whenever the value changes from OUTSIDE (a reset, or "start from
 *  the standard wording"); everything the user types flows one way, out.
 */
function RichNote({ value, fallback, disabled, onChange, insertRef }: {
  value: string; fallback: string; disabled: boolean;
  onChange: (html: string) => void;
  insertRef: React.MutableRefObject<((t: string) => void) | null>;
}) {
  const box = useRef<HTMLDivElement | null>(null);
  const [raw, setRaw] = useState(false);
  const mine = useRef(false);          // this change came from typing here

  const shown = value || fallback;

  useEffect(() => {
    if (mine.current) { mine.current = false; return; }
    if (box.current && box.current.innerHTML !== shown) {
      box.current.innerHTML = shown;
    }
  }, [shown]);

  const emit = useCallback(() => {
    if (!box.current) return;
    mine.current = true;
    onChange(box.current.innerHTML);
  }, [onChange]);

  const cmd = useCallback((name: string, arg?: string) => {
    if (disabled) return;
    box.current?.focus();
    document.execCommand(name, false, arg);
    emit();
  }, [disabled, emit]);

  /* Dropping text at the caret, for the placeholder chips. Falls back to the
     end of the note when the user has not clicked into it yet. */
  useEffect(() => {
    insertRef.current = (t: string) => {
      if (disabled || !box.current) return;
      box.current.focus();
      const sel = window.getSelection();
      if (!sel || !sel.rangeCount || !box.current.contains(sel.anchorNode)) {
        box.current.innerHTML += t;
      } else {
        document.execCommand("insertText", false, t);
      }
      emit();
    };
    return () => { insertRef.current = null; };
  }, [disabled, emit, insertRef]);

  const TOOLS: Array<[string, string, React.ElementType, string?]> = [
    ["bold", "Bold", Bold],
    ["italic", "Italic", Italic],
    ["insertUnorderedList", "Bulleted list", List],
    ["insertOrderedList", "Numbered list", ListOrdered],
    ["removeFormat", "Clear formatting", Eraser],
  ];

  return (
    <div className="rounded-lg border border-border overflow-hidden bg-bg-base">
      <div className="flex items-center gap-0.5 px-2 py-1.5 border-b border-border-light
                      bg-bg-light flex-wrap">
        {TOOLS.map(([name, label, Icon]) => (
          <button key={name} type="button" disabled={disabled} title={label}
            /* onMouseDown, not onClick: a click steals focus from the editor
               first and execCommand then has no selection to act on. */
            onMouseDown={(e) => { e.preventDefault(); cmd(name); }}
            className="p-1.5 rounded text-txt-muted hover:bg-bg-base hover:text-navy
                       disabled:opacity-40 transition-colors">
            <Icon className="w-3.5 h-3.5" />
          </button>
        ))}
        <span className="w-px h-4 bg-border mx-1" />
        <button type="button" disabled={disabled} title="Add a link"
          onMouseDown={(e) => {
            e.preventDefault();
            const url = window.prompt("Link address (https://…)");
            if (url && /^https?:\/\//i.test(url)) cmd("createLink", url);
            else if (url) window.alert("Only http:// and https:// links are allowed.");
          }}
          className="p-1.5 rounded text-txt-muted hover:bg-bg-base hover:text-navy
                     disabled:opacity-40 transition-colors">
          <LinkIcon className="w-3.5 h-3.5" />
        </button>
        <span className="flex-1" />
        <button type="button" onClick={() => setRaw((v) => !v)}
          title="For anyone who would rather edit the HTML directly"
          className={`px-2 py-1 rounded text-[10.5px] font-semibold transition-colors
            ${raw ? "bg-navy text-white" : "text-txt-light hover:bg-bg-base"}`}>
          HTML
        </button>
      </div>

      {raw ? (
        <textarea disabled={disabled} rows={15} value={value}
          placeholder={fallback}
          onChange={(e) => onChange(e.target.value)}
          className="w-full px-3 py-2.5 font-mono text-[11.5px] leading-[1.6]
                     bg-bg-base text-txt-primary outline-none resize-y" />
      ) : (
        <div ref={box} contentEditable={!disabled} suppressContentEditableWarning
          onInput={emit} onBlur={emit}
          data-placeholder="Write the covering note…"
          className="min-h-[300px] max-h-[460px] overflow-y-auto px-4 py-3
                     text-[13.5px] leading-[1.65] text-txt-primary outline-none
                     focus:ring-2 focus:ring-navy/15
                     [&_p]:mb-3 [&_strong]:font-semibold
                     [&_ul]:list-disc [&_ul]:pl-5 [&_ul]:mb-3
                     [&_ol]:list-decimal [&_ol]:pl-5 [&_ol]:mb-3
                     [&_a]:text-indigo [&_a]:underline" />
      )}
    </div>
  );
}

/* ── The covering note ────────────────────────────────────────────────────── */
/** The subject line and the body, with a preview rendered by the SERVER.
 *
 *  The preview is fetched rather than assembled here on purpose. The same
 *  module that renders the sent mail renders this, so the two cannot disagree
 *  — and they would disagree exactly on the day somebody has just edited the
 *  wording, which is the day they are looking at the preview.
 *
 *  The letterhead and the footer are not editable. The footer carries the
 *  do-not-reply and where to change the distribution, which is the one part of
 *  this mail that has to survive any rewording.
 */
/** The wording of ONE circulation — one outgoing mail.
 *
 *  It saves itself, through its own endpoint, rather than riding on the
 *  panel's Save. The schedule and the wording are different rows now and
 *  sharing one Save button is what made the old screen throw an unsaved note
 *  away when somebody saved the time. */
function MessageCard({ circ, may, onChanged, onError, onNote }: {
  circ: Circulation; may: boolean;
  onChanged: () => Promise<void>;
  onError: (s: string | null) => void; onNote: (s: string | null) => void;
}) {
  const [pv, setPv] = useState<Preview | null>(null);
  const [showing, setShowing] = useState(true);
  /* The editor hands back a function that drops text at the cursor, so the
     placeholder chips can write into the note instead of asking the user to
     copy, click into the right spot and paste. */
  const insertRef = useRef<((t: string) => void) | null>(null);
  const [pvErr, setPvErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  /* The circulation being edited. Keyed on its id, so picking a different
     mail loads that mail's words instead of carrying the last one's over. */
  const [draft, setDraft] = useState({
    subject: circ.subject ?? "", body_html: circ.body_html ?? "" });
  useEffect(() => {
    setDraft({ subject: circ.subject ?? "", body_html: circ.body_html ?? "" });
  }, [circ.circulation_id, circ.subject, circ.body_html]);

  const dirty = draft.subject !== (circ.subject ?? "")
             || draft.body_html !== (circ.body_html ?? "");

  const refresh = useCallback(async () => {
    setLoading(true); setPvErr(null);
    try {
      const r = await api.get<Preview>("/report-email/preview",
                  { params: { circulation_id: circ.circulation_id } });
      setPv(r.data);
    } catch (e) {
      setPvErr(errOf(e, "Could not render the preview."));
    } finally { setLoading(false); }
  }, [circ.circulation_id]);

  useEffect(() => { void refresh(); }, [refresh]);

  const save = async () => {
    setSaving(true); onError(null);
    try {
      await api.patch(`/report-email/circulations/${circ.circulation_id}`, {
        subject: draft.subject, body_html: draft.body_html });
      onNote(`Wording saved for ${circ.name}.`);
      await onChanged();
      await refresh();
    } catch (e) {
      onError(errOf(e, "Could not save the wording."));
    } finally { setSaving(false); }
  };

  const usingDefaultSubject = !draft.subject.trim();
  const usingDefaultBody = !draft.body_html.trim();

  return (
    <>
      <CardHeader
        title={`What “${circ.name}” says`} icon={FileText} tone="indigo" subtitleOnIcon
        subtitle="The subject line and the message body of this one mail. Left untouched, the standard wording is used — and stays up to date, rather than freezing today's copy of it."
        actions={may && (
          <>
            {dirty && (
              <Button variant="ghost" size="sm" disabled={saving}
                onClick={() => setDraft({ subject: circ.subject ?? "",
                                          body_html: circ.body_html ?? "" })}>
                Discard
              </Button>
            )}
            <Button variant="primary" size="sm" disabled={!dirty || saving} onClick={save}>
              {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      : <Save className="w-3.5 h-3.5" />}
              Save wording
            </Button>
          </>
        )}
      />
      <CirculationSettings circ={circ} may={may} onChanged={onChanged}
                           onError={onError} onNote={onNote} />
      <div className="px-5 py-4 grid gap-5 lg:grid-cols-2">
        <div className="space-y-4">
          <Field label="Subject line"
                 hint="Leave blank for the standard wording.">
            <input type="text" disabled={!may}
                   value={draft.subject}
                   placeholder={pv?.defaults.subject ?? ""}
                   onChange={(e) => setDraft({ ...draft, subject: e.target.value })}
                   className={inputClass} />
          </Field>

          <Field label="Message body"
                 hint="Type it as you would in Outlook. Use the buttons for bold, italics and lists.">
            <RichNote key={circ.circulation_id} value={draft.body_html} disabled={!may}
                      fallback={pv?.defaults.body_html ?? ""}
                      onChange={(html) => setDraft({ ...draft, body_html: html })}
                      insertRef={insertRef} />
          </Field>

          {may && (usingDefaultSubject || usingDefaultBody) && pv && (
            <div className="flex flex-wrap gap-2">
              {usingDefaultSubject && (
                <Button variant="secondary" size="sm"
                        onClick={() => setDraft({ ...draft, subject: pv.defaults.subject })}>
                  Start from the standard subject
                </Button>
              )}
              {usingDefaultBody && (
                <Button variant="secondary" size="sm"
                        onClick={() => setDraft({ ...draft, body_html: pv.defaults.body_html })}>
                  Start from the standard wording
                </Button>
              )}
            </div>
          )}

          {/* THE DATES CHANGE EVERY DAY. Text alone would be written in
              December and still say December in March — a covering note that
              contradicts its own attachment. */}
          <div className="rounded-lg bg-bg-light ring-1 ring-border-light px-4 py-3">
            <p className="text-[11.5px] font-semibold text-txt-secondary mb-2">
              These fill themselves in when the mail goes out
            </p>
            <div className="grid gap-1.5">
              {Object.entries(pv?.placeholders ?? {}).map(([k, why]) => (
                <div key={k} className="flex gap-2 items-baseline text-[11px]">
                  <button type="button" disabled={!may}
                        title={may ? "Click to put this in the message"
                                   : "You may not edit the wording"}
                        onClick={() => insertRef.current?.(`{${k}}`)}
                        className="font-mono text-[11px] text-indigo bg-indigo-bg
                                   ring-1 ring-indigo-ring rounded px-1.5 py-0.5
                                   shrink-0 hover:bg-indigo hover:text-white
                                   transition-colors disabled:opacity-50
                                   disabled:hover:bg-indigo-bg disabled:hover:text-indigo">
                    {`{${k}}`}
                  </button>
                  <span className="text-txt-muted">{why}</span>
                </div>
              ))}
            </div>
            <p className="text-[10.5px] text-txt-light mt-2">
              Click one to put it where the cursor is. Anything else in braces
              is refused when you save, so a typo can never reach the
              circulation list.
            </p>
          </div>
        </div>

        {/* ── Preview ───────────────────────────────────────────────── */}
        <div className="space-y-2 min-w-0">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] font-semibold text-txt-secondary">
              Exactly as it will arrive
            </span>
            <span className="flex items-center gap-2">
              {loading && <Loader2 className="w-3.5 h-3.5 animate-spin text-txt-light" />}
              <Button variant="ghost" size="sm" onClick={() => setShowing((v) => !v)}>
                {showing ? "Hide" : "Show"}
              </Button>
            </span>
          </div>

          {pvErr && <Alert tone="error">{pvErr}</Alert>}

          {dirty && (
            <Alert tone="info">
              This preview shows the <strong>saved</strong> wording. Save to see
              your changes here.
            </Alert>
          )}

          {showing && pv && (
            <div className="rounded-lg border border-border overflow-hidden bg-bg-base">
              <div className="px-4 py-2.5 border-b border-border-light bg-bg-light space-y-1">
                <Row label="From" value={pv.from ?? "—"} />
                <Row label="To" value={pv.to.join(", ") || "— nobody —"}
                     warn={pv.to.length === 0} />
                {pv.cc.length > 0 && <Row label="Cc" value={pv.cc.join(", ")} />}
                <Row label="Subject" value={pv.subject} strong />
                <Row label="Attached"
                     value={`kaliapani-executive-summary-….html · about 1 MB`} />
              </div>
              {/* srcDoc, not dangerouslySetInnerHTML: the mail's own CSS is
                  written for Outlook and would otherwise inherit — and leak
                  into — the dashboard's styles. An iframe is the only honest
                  preview of a document meant to be rendered on its own. */}
              <iframe title="Covering note preview" srcDoc={pv.html}
                      sandbox="" className="w-full h-[460px] bg-white border-0" />
            </div>
          )}
        </div>
      </div>
    </>
  );
}

/* ── This mail's own settings ─────────────────────────────────────────────── */
/** Rename it, stand it down, or delete it.
 *
 *  Deleting is NOT a soft delete, unlike removing one person: the recipients
 *  go with it, by ON DELETE CASCADE. So the confirmation says how many people
 *  that is, out loud, rather than asking "are you sure?" about a number the
 *  person would have to go and count.
 */
function CirculationSettings({ circ, may, onChanged, onError, onNote }: {
  circ: Circulation; may: boolean;
  onChanged: () => Promise<void>;
  onError: (s: string | null) => void; onNote: (s: string | null) => void;
}) {
  const [name, setName] = useState(circ.name);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);

  useEffect(() => { setName(circ.name); setConfirming(false); },
            [circ.circulation_id, circ.name]);

  if (!may) return null;

  const patch = async (body: Record<string, unknown>, what: string, msg: string) => {
    setBusy(what); onError(null);
    try {
      await api.patch(`/report-email/circulations/${circ.circulation_id}`, body);
      onNote(msg); await onChanged();
    } catch (e) {
      onError(errOf(e, "Could not change that."));
    } finally { setBusy(null); }
  };

  return (
    <div className="px-5 py-3 border-t border-border-light bg-bg-light/60
                    flex flex-wrap items-end gap-3">
      <Field label="What this mail is called" hint="On this screen only — never sent.">
        <input value={name} onChange={(e) => setName(e.target.value)}
               onKeyDown={(e) => {
                 if (e.key === "Enter" && name.trim() && name !== circ.name) {
                   e.preventDefault();
                   void patch({ name: name.trim() }, "name", `Renamed to ${name.trim()}.`);
                 }
               }}
               className={`${inputClass} h-9 w-[230px] text-[12.5px]`} />
      </Field>
      {name.trim() !== circ.name && (
        <Button variant="primary" size="sm"
                disabled={!name.trim() || busy === "name"}
                onClick={() => patch({ name: name.trim() }, "name",
                                     `Renamed to ${name.trim()}.`)}>
          {busy === "name" ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
                           : <Save className="w-3.5 h-3.5" />}
          Rename
        </Button>
      )}

      <label className="flex items-center gap-2 cursor-pointer pb-1.5"
             title={circ.enabled
               ? "Stop sending this one, keeping everybody on it"
               : "Start sending this one again"}>
        <input type="checkbox" checked={circ.enabled} disabled={busy !== null}
               onChange={(e) => patch({ enabled: e.target.checked },
                 "enabled",
                 e.target.checked
                   ? `${circ.name} will be sent again.`
                   : `${circ.name} is stood down. Its ${circ.people} recipient${circ.people === 1 ? "" : "s"} stay on the list.`)}
               className="w-4 h-4 accent-emerald" />
        <span className="text-[12px] font-semibold text-txt-secondary">
          {circ.enabled ? "Sent each run" : "Stood down"}
        </span>
      </label>

      <span className="ml-auto pb-1" />

      {!confirming ? (
        <Button variant="danger" size="sm" onClick={() => setConfirming(true)}>
          <Trash2 className="w-3.5 h-3.5" /> Delete this mail
        </Button>
      ) : (
        <Alert tone="warning">
          <div className="flex flex-wrap items-center gap-3">
            <span className="text-[12px]">
              Deleting <strong>{circ.name}</strong> also removes{" "}
              <strong>{circ.people}</strong> {circ.people === 1 ? "person" : "people"} from
              the list — they are not kept the way a removed recipient is.
              {" "}To stop sending it without losing them, switch it off instead.
            </span>
            <span className="flex gap-2 ml-auto">
              <Button variant="ghost" size="sm" onClick={() => setConfirming(false)}>
                Keep it
              </Button>
              <Button variant="danger" size="sm" disabled={busy === "del"}
                onClick={async () => {
                  setBusy("del"); onError(null);
                  try {
                    const r = await api.delete<{ removed_people: number }>(
                      `/report-email/circulations/${circ.circulation_id}`);
                    onNote(`${circ.name} deleted, with ${r.data.removed_people} recipient(s).`);
                    await onChanged();
                  } catch (e) {
                    onError(errOf(e, "Could not delete that circulation."));
                  } finally { setBusy(null); setConfirming(false); }
                }}>
                {busy === "del" ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                : <Trash2 className="w-3.5 h-3.5" />}
                Delete it and its {circ.people}
              </Button>
            </span>
          </div>
        </Alert>
      )}
    </div>
  );
}

function Row({ label, value, strong, warn }: {
  label: string; value: string; strong?: boolean; warn?: boolean;
}) {
  return (
    <div className="flex gap-2 text-[11.5px] min-w-0">
      <span className="text-txt-light w-[58px] shrink-0">{label}</span>
      <span className={`min-w-0 break-words ${warn ? "text-rose font-semibold"
                        : strong ? "text-navy font-semibold" : "text-txt-secondary"}`}>
        {value}
      </span>
    </div>
  );
}

/* ── Who receives it ──────────────────────────────────────────────────────── */
/** Laid out as the mail itself is: a To line and a Cc line, each a block you
 *  add straight into.
 *
 *  It was one table with a TO/CC switch in the first column, which is the same
 *  capability and nobody found it — a two-state chip beside a name reads as a
 *  label, not a control, and a column headed "Field" explains nothing. The
 *  shape of the thing being built is the explanation, so the screen is now
 *  that shape: the Cc block sits there empty and asks to be filled.
 */
function RecipientsCard({ circ, circs, recipients, allEmails, may, mail,
                         onChanged, onError, onNote }: {
  circ: Circulation; circs: Circulation[];
  recipients: Recipient[];
  /* EVERY address on the report, not just this mail's. The duplicate rule is
     schedule-wide — one person cannot be on two mails of the same report —
     so the search has to grey out somebody who is on a different one. */
  allEmails: string[];
  may: boolean; mail: MailConfig;
  onChanged: () => Promise<void>;
  onError: (s: string | null) => void; onNote: (s: string | null) => void;
}) {
  const [adding, setAdding] = useState<null | "to" | "cc">(null);
  const [busy, setBusy] = useState<number | string | null>(null);

  /* Closed when the mail being looked at changes, so a half-filled Add form
     cannot land on an audience the person has since switched away from. */
  useEffect(() => { setAdding(null); }, [circ.circulation_id]);

  const to = recipients.filter((r) => r.kind === "to");
  const cc = recipients.filter((r) => r.kind === "cc");

  const field = (kind: "to" | "cc") => {
    const people = kind === "to" ? to : cc;
    const Icon = kind === "to" ? AtSign : CornerUpRight;
    return (
      <div className="border-t border-border-light">
        <div className="px-5 py-3 bg-bg-light flex flex-wrap items-center gap-x-3 gap-y-2">
          <Icon className={`w-4 h-4 shrink-0 ${kind === "to" ? "text-navy" : "text-txt-light"}`} />
          <span className={`text-[13px] font-bold tracking-wide
                            ${kind === "to" ? "text-navy" : "text-txt-secondary"}`}>
            {kind === "to" ? "To" : "Cc"}
          </span>
          <span className="text-[11.5px] text-txt-muted flex-1 min-w-[200px]">
            {kind === "to"
              ? `Addressed directly. ${people.length || "No"} ${people.length === 1 ? "person" : "people"} — typically the department HODs.`
              : `Copied in. ${people.length || "No"} ${people.length === 1 ? "person" : "people"} — typically the Mines Head and IT, who should see it but need not act on it.`}
          </span>
          {may && (
            <Button variant={kind === "to" ? "accent" : "secondary"} size="sm"
                    onClick={() => setAdding((v) => (v === kind ? null : kind))}>
              <Plus className="w-3.5 h-3.5" /> Add to {kind === "to" ? "To" : "Cc"}
            </Button>
          )}
        </div>

        {adding === kind && may && (
          <AddRecipient
            defaultKind={kind}
            circulationId={circ.circulation_id}
            onCancel={() => setAdding(null)}
            onAdded={async (msg) => { setAdding(null); onNote(msg); await onChanged(); }}
            onError={onError}
            busy={busy === "add"} setBusy={(b) => setBusy(b ? "add" : null)}
            existing={recipients} allEmails={allEmails}
          />
        )}

        {people.length === 0 ? (
          <div className="px-5 py-4 text-[12px] text-txt-muted">
            {kind === "to" ? (
              <span className="text-rose font-semibold">
                Nobody is in To. Nothing will be sent until somebody is — a mail
                addressed only to Cc looks like a leak of someone else&rsquo;s post.
              </span>
            ) : (
              <>Nobody is copied in. Put the Mines Head and IT here if they should
                 see the report without being the ones it is addressed to.</>
            )}
          </div>
        ) : people.map((r) => (
          <div key={r.recipient_id}
               className="px-5 py-2.5 flex flex-wrap items-center gap-x-4 gap-y-1.5
                          border-t border-border-light/70 hover:bg-bg-light/60">
            <div className="min-w-[190px] flex-1">
              <div className="text-[13px] font-medium text-txt-primary">
                {r.display_name || "—"}
                {r.source === "manual" && (
                  <span className="ml-2 text-[10.5px] text-txt-light font-normal">typed in</span>
                )}
              </div>
              <div className="text-[11.5px] text-txt-muted">
                <span className={r.deliverable ? "" : "line-through text-txt-light"}>
                  {r.email}
                </span>
                {!r.deliverable && (
                  <Chip tone="rose" className="ml-2"
                        title="Outside the allowed domains. This address is not sent to.">
                    <AlertTriangle className="w-3 h-3" /> blocked
                  </Chip>
                )}
              </div>
            </div>
            <div className="text-[11px] text-txt-light whitespace-nowrap">
              {r.emp_id ? `${r.emp_id} · ` : ""}{when(r.added_at)}
              {r.added_by ? ` · ${r.added_by}` : ""}
            </div>
            {may && circs.length > 1 && (
              <MoveMail r={r} circs={circs}
                busy={busy === `mail-${r.recipient_id}`}
                setBusy={(b) => setBusy(b ? `mail-${r.recipient_id}` : null)}
                onChanged={onChanged} onError={onError} onNote={onNote} />
            )}
            {may && (
              <MoveButton r={r}
                busy={busy === `kind-${r.recipient_id}`}
                setBusy={(b) => setBusy(b ? `kind-${r.recipient_id}` : null)}
                onChanged={onChanged} onError={onError} onNote={onNote} />
            )}
            {may && (
              <Button variant="danger" size="sm" disabled={busy === r.recipient_id}
                onClick={async () => {
                  setBusy(r.recipient_id); onError(null); onNote(null);
                  try {
                    await api.delete(`/report-email/recipients/${r.recipient_id}`);
                    onNote(`${r.email} removed from the list.`);
                    await onChanged();
                  } catch (e) {
                    onError(errOf(e, "Could not remove that recipient."));
                  } finally { setBusy(null); }
                }}>
                {busy === r.recipient_id
                  ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  : <Trash2 className="w-3.5 h-3.5" />}
                Remove
              </Button>
            )}
          </div>
        ))}
      </div>
    );
  };

  return (
    <>
      <CardHeader
        title={`Who “${circ.name}” goes to`} icon={Users} tone="violet" subtitleOnIcon
        subtitle={`One mail goes out: everybody in To is addressed, everybody in Cc is copied, and each person sees the whole list. Addresses must end in ${mail.allowed_domains.join(" or ") || "an allowed domain"} — the report carries production and cost figures, and nothing checks permissions once it is in an inbox.`}
      />

      {field("to")}
      {field("cc")}
    </>
  );
}

/* ── Moving somebody to a different mail ──────────────────────────────────── */
/** Shown only when there IS more than one mail, because otherwise it offers a
 *  choice of one and reads as something broken.
 *
 *  The same reasoning as the To/Cc move: the row keeps its identity, so the
 *  list goes on showing when this person joined the distribution rather than
 *  the day somebody reorganised it. */
function MoveMail({ r, circs, busy, setBusy, onChanged, onError, onNote }: {
  r: Recipient; circs: Circulation[]; busy: boolean; setBusy: (b: boolean) => void;
  onChanged: () => Promise<void>;
  onError: (s: string | null) => void; onNote: (s: string | null) => void;
}) {
  return (
    <select value={r.circulation_id} disabled={busy}
      title="Which mail this person is on"
      onChange={async (e) => {
        const id = Number(e.target.value);
        if (id === r.circulation_id) return;
        setBusy(true); onError(null); onNote(null);
        try {
          await api.patch(`/report-email/recipients/${r.recipient_id}`,
                          { circulation_id: id });
          const to = circs.find((c) => c.circulation_id === id);
          onNote(`${r.display_name || r.email} moved to ${to?.name ?? "another mail"}.`);
          await onChanged();
        } catch (err) {
          onError(errOf(err, "Could not move them to that mail."));
        } finally { setBusy(false); }
      }}
      className={`${filterSelectClass(false)} h-8 text-[11.5px] max-w-[170px]`}>
      {circs.map((c) => (
        <option key={c.circulation_id} value={c.circulation_id}>{c.name}</option>
      ))}
    </select>
  );
}

/* ── Moving somebody between the two fields ───────────────────────────────── */
/** Moves a recipient between To and Cc WITHOUT removing and re-adding them.
 *
 *  Re-adding would close the original row and open a new one, so the list
 *  would show everybody as having joined the distribution on the day somebody
 *  tidied up the Cc field — and the history is the point of keeping the rows.
 *
 *  Labelled with the verb, not the destination state: "Move to Cc" can only be
 *  read one way, where a TO|CC pair has to be decoded before it can be used.
 */
function MoveButton({ r, busy, setBusy, onChanged, onError, onNote }: {
  r: Recipient; busy: boolean; setBusy: (b: boolean) => void;
  onChanged: () => Promise<void>;
  onError: (s: string | null) => void; onNote: (s: string | null) => void;
}) {
  const other = r.kind === "to" ? "cc" : "to";
  const label = other === "cc" ? "Move to Cc" : "Move to To";
  return (
    <Button variant="secondary" size="sm" disabled={busy} title={
      other === "cc"
        ? "Copy them in instead of addressing them"
        : "Address them directly instead of copying them in"}
      onClick={async () => {
        setBusy(true); onError(null); onNote(null);
        try {
          await api.patch(`/report-email/recipients/${r.recipient_id}`, { kind: other });
          onNote(`${r.display_name || r.email} moved to ${other.toUpperCase()}.`);
          await onChanged();
        } catch (e) {
          onError(errOf(e, "Could not change that."));
        } finally { setBusy(false); }
      }}>
      {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
            : <CornerUpRight className="w-3.5 h-3.5" />}
      {label}
    </Button>
  );
}

/* ── Send the real thing, now ─────────────────────────────────────────────── */
/** Deliberately separate from Send test, and worded so the two cannot be
 *  confused. The test proves the mail server is reachable; this proves the
 *  whole path — render, attach, deliver — and it goes to the real list. The
 *  confirm step is because it does, and because a report posted by accident
 *  cannot be recalled. */
function SendNow({ recipients, busy, setBusy, onError, onNote, onDone }: {
  recipients: number; busy: boolean; setBusy: (b: boolean) => void;
  onError: (s: string | null) => void; onNote: (s: string | null) => void;
  onDone: () => Promise<void>;
}) {
  const [confirming, setConfirming] = useState(false);

  const go = async () => {
    setBusy(true); setConfirming(false); onError(null); onNote(null);
    try {
      await api.post("/report-email/send-now");
      onNote("Asked for. The reporter picks it up within a minute and the "
             + "outcome appears in Recent runs below — it does not need this "
             + "page to stay open.");
    } catch (e) {
      onError(errOf(e, "The report could not be sent."));
    } finally {
      setBusy(false);
      await onDone();      // shows the queued row straight away
    }
  };

  return (
    <div className="px-5 py-4 border-t border-border-light">
      {!confirming ? (
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="primary" size="md" disabled={busy || recipients === 0}
                  onClick={() => setConfirming(true)}>
            {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  : <Send className="w-3.5 h-3.5" />}
            {busy ? "Asking…" : "Send the report now"}
          </Button>
          <p className="text-[11.5px] text-txt-muted max-w-[52ch]">
            {recipients === 0
              ? "Nobody on the list has a deliverable address."
              : <>The real report, to the real list. The reporter picks it up
                  within a minute and runs the same export the button on the
                  screen runs; the History tab shows the outcome.</>}
          </p>
        </div>
      ) : (
        <Alert tone="warning">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <span>
              This sends the Executive Summary, with this month&apos;s figures,
              to <strong>{recipients} recipient{recipients === 1 ? "" : "s"}</strong>.
              It cannot be recalled.
            </span>
            <span className="flex gap-2">
              <Button variant="ghost" size="sm" onClick={() => setConfirming(false)}>
                Cancel
              </Button>
              <Button variant="primary" size="sm" onClick={go}>Send it</Button>
            </span>
          </div>
        </Alert>
      )}
    </div>
  );
}

/* ── Name search, with the address where HR has one ───────────────────────── */
function AddRecipient({ onCancel, onAdded, onError, busy, setBusy, existing,
                        allEmails, defaultKind, circulationId }: {
  onCancel: () => void;
  onAdded: (msg: string) => Promise<void>;
  onError: (s: string | null) => void;
  busy: boolean; setBusy: (b: boolean) => void;
  existing: Recipient[];
  allEmails: string[];
  /* Which field the person pressed "Add to" on. Everyone staged here lands
     there unless they say otherwise, so filling Cc is one press, not two. */
  defaultKind: "to" | "cc";
  /* WHICH MAIL. Without it the server files everybody onto the report's first
     circulation, which is the wrong one the moment there are two. */
  circulationId: number;
}) {
  const [term, setTerm] = useState("");
  const [hits, setHits] = useState<Employee[]>([]);
  const [searching, setSearching] = useState(false);
  const [staged, setStaged] = useState<Staged[]>([]);
  const [manual, setManual] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  /* Debounced. The master is 1,340 rows and the search runs an ILIKE over two
     columns; a request per keystroke is the pattern that makes a shared
     Postgres slow for everybody else on it. */
  useEffect(() => {
    if (timer.current) clearTimeout(timer.current);
    if (term.trim().length < 2) { setHits([]); return; }
    timer.current = setTimeout(async () => {
      setSearching(true);
      try {
        const r = await api.get<Employee[]>("/report-email/employees", {
          params: { q: term.trim() },
        });
        setHits(r.data);
      } catch {
        setHits([]);
      } finally { setSearching(false); }
    }, 300);
    return () => { if (timer.current) clearTimeout(timer.current); };
  }, [term]);

  const taken = useMemo(() => new Set([
    ...allEmails.map((e) => e.toLowerCase()),
    ...existing.map((r) => r.email.toLowerCase()),
    ...staged.map((r) => r.email.trim().toLowerCase()).filter(Boolean),
  ]), [existing, staged]);

  const pick = (h: Employee) => {
    const addr = (h.email ?? "").trim();
    if (addr && taken.has(addr.toLowerCase())) {
      onError(`${h.name} is already on the list.`);
      return;
    }
    setStaged((cur) => [...cur, {
      key: `${h.emp_id}-${cur.length}`,
      emp_id: h.emp_id,
      name: h.name,
      email: addr,
      /* An address HR holds, or one somebody typed. The two are not equally
         trustworthy and the list should not pretend they are. */
      source: addr ? "master" : "manual",
      deliverable: addr ? h.deliverable : null,
      kind: defaultKind,
    }]);
    /* THE SEARCH STAYS PUT. It used to clear itself on every pick, so copying
       in a seven-person department meant typing the same search seven times.
       The person just picked greys out as "already on the list" instead,
       because `taken` counts the basket as well as the live list. */
    onError(null);
  };

  /* The whole result list at once -- what "copy in the IT team" actually is.
     Only people with a usable address: the rest need one typed, which is a
     decision per person and not something to do in bulk by accident. */
  const pickAll = () => {
    const fresh = hits.filter((h) => h.email && h.deliverable
                                  && !taken.has(h.email.toLowerCase()));
    if (!fresh.length) return;
    setStaged((cur) => [...cur, ...fresh.map((h, i) => ({
      key: `${h.emp_id}-${cur.length + i}`,
      emp_id: h.emp_id, name: h.name, email: (h.email ?? "").trim(),
      source: "master" as const, deliverable: h.deliverable, kind: defaultKind,
    }))]);
    onError(null);
  };

  /* Accepts a LIST, not one address. Somebody copying a distribution out of
     Outlook pastes "a@x; b@x, c@x" in one go; splitting it here is the
     difference between that working and it being rejected as "not an email
     address". Commas, semicolons, newlines and spaces all separate. */
  const addTyped = () => {
    const parts = manual.split(/[,;\s]+/).map((x) => x.trim()).filter(Boolean);
    if (!parts.length) return;
    const bad = parts.filter((x) => !x.includes("@"));
    if (bad.length) { onError(`Not an email address: ${bad.join(", ")}`); return; }
    const seen = new Set(taken);
    const fresh: string[] = [];
    const dupes: string[] = [];
    for (const a of parts) {
      if (seen.has(a.toLowerCase())) { dupes.push(a); continue; }
      seen.add(a.toLowerCase()); fresh.push(a);
    }
    if (!fresh.length) {
      onError(`Already on the list: ${dupes.join(", ")}`);
      return;
    }
    setStaged((cur) => [...cur, ...fresh.map((addr, i) => ({
      key: `typed-${cur.length + i}-${addr}`,
      emp_id: null, name: "", email: addr,
      source: "manual" as const, deliverable: null, kind: defaultKind,
    }))]);
    setManual("");
    onError(dupes.length ? `Already on the list, skipped: ${dupes.join(", ")}` : null);
  };

  const patch = (key: string, p: Partial<Staged>) =>
    setStaged((cur) => cur.map((r) => (r.key === key ? { ...r, ...p } : r)));
  const drop = (key: string) =>
    setStaged((cur) => cur.filter((r) => r.key !== key));

  const incomplete = staged.some((r) => !r.email.trim().includes("@")
                                     || r.deliverable === false);
  const noTo = staged.length > 0
            && !staged.some((r) => r.kind === "to")
            && !existing.some((r) => r.kind === "to");

  /* ADDED ONE AT A TIME, ON PURPOSE. The endpoint takes a single recipient and
     enforces the duplicate rule per row; posting a batch would mean inventing
     a second, partially-applied path through the same checks. If one fails the
     rest still stand, and the message says which went on before it. */
  const commit = async () => {
    if (!staged.length) return;
    setBusy(true); onError(null);
    const done: string[] = [];
    try {
      for (const r of staged) {
        await api.post("/report-email/recipients", {
          email: r.email.trim(),
          emp_id: r.emp_id,
          display_name: r.name || null,
          kind: r.kind,
          source: r.source,
          circulation_id: circulationId,
        });
        done.push(`${r.name || r.email} (${r.kind.toUpperCase()})`);
      }
      await onAdded(`Added ${done.join(", ")}`);
    } catch (e) {
      onError(errOf(e, "Could not add that recipient.")
              + (done.length ? ` — ${done.join(", ")} went on before it failed.` : ""));
      if (done.length) await onAdded("");
    } finally { setBusy(false); }
  };

  return (
    <div className="px-5 py-4 bg-bg-light/70 border-b border-border space-y-3">
      {/* BUILD THE WHOLE DISTRIBUTION, THEN COMMIT IT. The first version added
          one person and closed, so composing "Akash in To, somebody else in Cc"
          meant reopening the form and remembering what you had already done. */}
      <Field label="Search the employee master"
             hint="Name, employee ID, or a department \u2014 typing IT lists the IT department. Keep picking; the results stay open.">
        <div className="relative">
          <Search className="w-4 h-4 text-txt-light absolute left-3 top-1/2 -translate-y-1/2" />
          <input autoFocus value={term} onChange={(e) => setTerm(e.target.value)}
                 placeholder="e.g. SAHU, 10234, or IT"
                 className={`${inputClass} pl-9`} />
          {searching && (
            <Loader2 className="w-4 h-4 text-txt-light animate-spin absolute right-3 top-1/2 -translate-y-1/2" />
          )}
        </div>
      </Field>

      {hits.length > 0 && (() => {
        const fresh = hits.filter((h) => h.email && h.deliverable
                                      && !taken.has(h.email!.toLowerCase()));
        return (
          <div className="flex flex-wrap items-center justify-between gap-2
                          text-[11.5px] text-txt-muted">
            <span>
              {hits.length} {hits.length === 1 ? "person" : "people"} found
              {fresh.length < hits.length
                && ` \u00b7 ${hits.length - fresh.length} already on the list or without an address`}
            </span>
            {fresh.length > 1 && (
              <Button variant="secondary" size="sm" onClick={pickAll}>
                <Plus className="w-3.5 h-3.5" />
                Add all {fresh.length} to {defaultKind === "to" ? "To" : "Cc"}
              </Button>
            )}
          </div>
        );
      })()}

      {hits.length > 0 && (
        <ul className="max-h-52 overflow-y-auto rounded-lg border border-border divide-y divide-border-light bg-bg-base">
          {hits.map((h) => {
            const already = Boolean(h.email && taken.has(h.email.toLowerCase()));
            return (
              <li key={h.emp_id}>
                <button type="button" onClick={() => pick(h)} disabled={already}
                  className="w-full text-left px-3 py-2 hover:bg-bg-light flex items-center
                             justify-between gap-3 disabled:opacity-45 disabled:hover:bg-transparent">
                  <span className="min-w-0">
                    <span className="block text-[12.5px] font-medium text-txt-primary truncate">
                      {h.name}
                    </span>
                    <span className="block text-[11px] text-txt-muted truncate">
                      {h.emp_id}
                      {h.designation ? ` · ${h.designation}` : ""}
                      {h.department ? ` · ${h.department}` : ""}
                    </span>
                  </span>
                  {already
                    ? <Chip tone="slate" dot={false}>already on the list</Chip>
                    : h.email
                      ? <Chip tone={h.deliverable ? "emerald" : "rose"}>{h.email}</Chip>
                      : <Chip tone="amber" dot={false}>no address on file</Chip>}
                </button>
              </li>
            );
          })}
        </ul>
      )}

      {term.trim().length >= 2 && !searching && hits.length === 0 && (
        <p className="text-[12px] text-txt-muted">Nobody on the master matches that.</p>
      )}

      <Field label="Or type an address that is not on the master"
             hint="Most of the employee master has no email on file. Several at once is fine \u2014 separate them with commas, semicolons or spaces.">
        <div className="flex gap-2">
          <input type="text" value={manual}
                 onChange={(e) => setManual(e.target.value)}
                 onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addTyped(); } }}
                 placeholder="one@balasorealloys.com, two@balasorealloys.com"
                 className={inputClass} />
          <Button variant="secondary" size="sm" onClick={addTyped} disabled={!manual.trim()}>
            <Plus className="w-3.5 h-3.5" /> Add
          </Button>
        </div>
      </Field>

      {staged.length > 0 && (
        <div className="rounded-lg border border-border bg-bg-base divide-y divide-border-light">
          <div className="px-4 py-2 text-[11px] font-semibold text-txt-secondary bg-bg-light">
            About to be added &mdash; set To or Cc for each
          </div>
          {staged.map((r) => (
            <div key={r.key} className="px-4 py-2.5 flex items-center gap-3 flex-wrap">
              <span className="min-w-0 flex-1">
                <span className="block text-[12.5px] font-medium text-txt-primary truncate">
                  {r.name || "(typed address)"}
                  {r.emp_id && <span className="text-txt-light font-normal"> &middot; {r.emp_id}</span>}
                </span>
                {r.source === "master" ? (
                  <span className="block text-[11.5px] text-txt-muted truncate">{r.email}</span>
                ) : (
                  <input type="email" value={r.email}
                         onChange={(e) => patch(r.key, { email: e.target.value })}
                         placeholder="name@balasorealloys.com"
                         className={`${inputClass} mt-1 h-8 text-[12px]`} />
                )}
                {r.deliverable === false && (
                  <span className="block text-[11px] text-rose mt-0.5">
                    Outside the allowed domains &mdash; remove this one.
                  </span>
                )}
              </span>

              <span className="inline-flex rounded-lg border border-border overflow-hidden shrink-0">
                {([["to", "To", AtSign], ["cc", "Cc", CornerUpRight]] as const).map(
                  ([k, label, Icon]) => (
                    <button key={k} type="button" onClick={() => patch(r.key, { kind: k })}
                      title={k === "to" ? "A direct recipient" : "Copied in"}
                      className={`flex items-center gap-1 px-2.5 py-1 text-[11px] font-bold
                        tracking-wide transition-colors
                        ${r.kind === k ? "bg-navy text-white"
                                       : "bg-bg-base text-txt-muted hover:bg-bg-light"}`}>
                      <Icon className="w-3 h-3" />{label}
                    </button>
                  ))}
              </span>

              <button type="button" onClick={() => drop(r.key)} title="Remove"
                className="p-1.5 rounded text-txt-light hover:text-rose hover:bg-rose-bg shrink-0">
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          ))}
        </div>
      )}

      {noTo && (
        <Alert tone="warning">
          Everybody here is on Cc and nobody is in To. A mail addressed only to
          Cc reads as somebody else&rsquo;s correspondence &mdash; put at least
          one person in To.
        </Alert>
      )}

      <div className="flex justify-between items-center gap-2 flex-wrap">
        <span className="text-[11.5px] text-txt-muted">
          {staged.length === 0 ? "Nobody picked yet." : (
            <>
              <strong className="text-navy">
                {staged.filter((r) => r.kind === "to").length}
              </strong> in To,{" "}
              <strong className="text-txt-secondary">
                {staged.filter((r) => r.kind === "cc").length}
              </strong> in Cc
            </>
          )}
        </span>
        <span className="flex gap-2">
          <Button variant="ghost" size="sm" onClick={onCancel}>Cancel</Button>
          <Button variant="primary" size="sm" onClick={commit}
                  disabled={busy || staged.length === 0 || incomplete || noTo}>
            {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  : <Plus className="w-3.5 h-3.5" />}
            Add {staged.length || ""} to the list
          </Button>
        </span>
      </div>
    </div>
  );
}

/* ── Can this platform reach the mail server at all ───────────────────────── */
function TestSend({ busy, setBusy, onError, onNote }: {
  busy: boolean; setBusy: (b: boolean) => void;
  onError: (s: string | null) => void; onNote: (s: string | null) => void;
}) {
  const [to, setTo] = useState("");
  return (
    <div className="px-5 py-4 border-t border-border-light bg-bg-light/40">
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex-1 min-w-[16rem]">
          <Field label="Send a test message"
                 hint="Carries no figures and no attachment. It answers one question: can this platform reach the mail server and get a message delivered.">
            <input type="email" value={to} onChange={(e) => setTo(e.target.value)}
                   placeholder="name@balasorealloys.com" className={inputClass} />
          </Field>
        </div>
        <Button variant="secondary" size="md" disabled={busy || !to.includes("@")}
          onClick={async () => {
            setBusy(true); onError(null); onNote(null);
            try {
              const r = await api.post<{ sent_to: string[] }>(
                "/report-email/test-connection", { email: to.trim() });
              onNote(`Test message accepted for ${r.data.sent_to.join(", ") || to}.`);
            } catch (e) {
              onError(errOf(e, "The test message could not be sent."));
            } finally { setBusy(false); }
          }}>
          {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
                : <Send className="w-3.5 h-3.5" />}
          Send test
        </Button>
      </div>
    </div>
  );
}

/* ── What actually happened ───────────────────────────────────────────────── */
function RunsCard({ runs }: { runs: Run[] }) {
  return (
    <>
      <CardHeader
        title="Recent runs" icon={History} tone="slate" subtitleOnIcon
        subtitle="Every attempt writes a row before it does anything and closes that row with what became of it. A mail that silently did not arrive looks exactly like one you have not read yet — this is how you tell the difference."
      />
      <div className="overflow-x-auto">
        <table className="w-full border-collapse">
          <thead>
            <tr>
              <Th>Started</Th>
              <Th>Covers</Th>
              <Th>Trigger</Th>
              <Th>Outcome</Th>
              <Th>Recipients</Th>
              <Th>Size</Th>
              <Th>Detail</Th>
            </tr>
          </thead>
          <tbody>
            {runs.length === 0 && (
              <EmptyRow colSpan={7}>
                It has not run yet.
              </EmptyRow>
            )}
            {runs.map((r) => {
              const s = STATUS[r.status] ?? { label: r.status, tone: "slate" as Tone, icon: Mail };
              return (
                <tr key={r.run_id} className="hover:bg-bg-light/60">
                  <Td>{when(r.started_at)}</Td>
                  <Td>{r.run_for}</Td>
                  <Td className="text-[11.5px] text-txt-muted">
                    {r.trigger_kind === "schedule" ? "Scheduled" : r.trigger_kind}
                    {(r.attempt ?? 1) > 1 ? ` · attempt ${r.attempt}` : ""}
                  </Td>
                  <Td><Chip tone={s.tone}>{s.label}</Chip></Td>
                  <Td>{r.recipients ?? "—"}</Td>
                  <Td>{sizeOf(r.bytes)}</Td>
                  <Td className="text-[11.5px] text-rose max-w-[28rem] truncate" title={r.error ?? ""}>
                    {r.error ?? ""}
                  </Td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}
