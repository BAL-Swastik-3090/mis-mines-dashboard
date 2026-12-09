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
  subject: string | null;
  enabled: boolean;
  updated_by: string | null;
  updated_at: string | null;
}
interface ViewState {
  plant_output: { loc: string; picked: string[]; param: string };
}
interface Recipient {
  recipient_id: number;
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
  security: string;
  from: string | null;
  allowed_domains: string[];
}
interface Overview {
  report: { key: string; label: string };
  schedule: Schedule;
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
export default function EmailAccessPanel() {
  const [data, setData] = useState<Overview | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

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

  const may = data?.may_manage ?? false;
  const dirty = useMemo(
    () => Boolean(draft && data) && JSON.stringify(draft) !== JSON.stringify(data!.schedule),
    [draft, data],
  );

  const save = async (patch: Partial<Schedule>) => {
    setSaving(true); setErr(null); setNote(null);
    try {
      const r = await api.put<Schedule>("/report-email/schedule", patch);
      setData((d) => (d ? { ...d, schedule: r.data } : d));
      setDraft(r.data);
      setNote("Saved.");
    } catch (e) {
      setErr(errOf(e, "Could not save the schedule."));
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
  const undeliverable = live.filter((r) => !r.deliverable).length;

  return (
    <div className="space-y-5">
      {err && <Alert tone="error">{err}</Alert>}
      {note && <Alert tone="success">{note}</Alert>}

      <StateBanner data={data} live={live.length} undeliverable={undeliverable} />

      {!may && (
        <Alert tone="info">
          You can see who is on the list, but not change it. Changing it needs
          the <strong>report.email.manage</strong> permission, which is granted
          from People &amp; Access.
        </Alert>
      )}

      <ScheduleCard
        draft={draft} setDraft={setDraft} windows={data.date_windows}
        may={may} dirty={dirty} saving={saving}
        onSave={() => save({
          send_at: draft.send_at, days: draft.days,
          date_window: draft.date_window, view_state: draft.view_state,
          subject: draft.subject,
        })}
        onReset={() => setDraft(data.schedule)}
        onToggle={(on) => save({ enabled: on })}
      />

      <RecipientsCard
        recipients={live} may={may} mail={data.mail}
        onChanged={load} onError={setErr} onNote={setNote}
      />

      <RunsCard runs={data.runs} />
    </div>
  );
}

/* ── The one-line answer to "is this working" ─────────────────────────────── */
function StateBanner({ data, live, undeliverable }: {
  data: Overview; live: number; undeliverable: number;
}) {
  const s = data.schedule;
  const last = data.runs[0];
  const blocked = !data.mail.configured || live === 0;

  return (
    <Card tone={s.enabled && !blocked ? "emerald" : "amber"}>
      <div className="px-5 py-4 flex flex-wrap items-center gap-x-6 gap-y-3">
        <div className="flex items-center gap-2.5 min-w-0">
          {s.enabled
            ? <MailCheck className="w-5 h-5 text-emerald shrink-0" />
            : <MailX className="w-5 h-5 text-amber shrink-0" />}
          <div className="min-w-0">
            <p className="text-[13.5px] font-semibold text-navy">
              {s.enabled
                ? `${data.report.label} is posted at ${s.send_at}`
                : `${data.report.label} is not being posted`}
            </p>
            <p className="text-[11.5px] text-txt-muted">
              {s.enabled
                ? `${live} recipient${live === 1 ? "" : "s"} · ${
                    DAYS.filter((d) => s.days.includes(d.n)).map((d) => d.label).join(", ")}`
                : "Switch it on below once the list is right."}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 ml-auto">
          {!data.mail.configured && (
            <Chip tone="rose" title={`Missing: ${data.mail.missing.join(", ")}`}>
              Mail not configured
            </Chip>
          )}
          {data.mail.configured && (
            <Chip tone="slate" title={`${data.mail.host}:${data.mail.port} · ${data.mail.security}`}>
              {data.mail.from}
            </Chip>
          )}
          {live === 0 && <Chip tone="amber">Nobody on the list</Chip>}
          {undeliverable > 0 && (
            <Chip tone="rose" title="Outside the allowed domains — these will not be sent to">
              {undeliverable} undeliverable
            </Chip>
          )}
          {last && (
            <Chip tone={STATUS[last.status]?.tone ?? "slate"}>
              Last run {STATUS[last.status]?.label ?? last.status} · {when(last.started_at)}
            </Chip>
          )}
          {!last && <Chip tone="slate" dot={false}>Never run</Chip>}
        </div>
      </div>
    </Card>
  );
}

/* ── When, over what dates, and what the file opens on ────────────────────── */
function ScheduleCard({ draft, setDraft, windows, may, dirty, saving,
                        onSave, onReset, onToggle }: {
  draft: Schedule; setDraft: (s: Schedule) => void;
  windows: { key: string; label: string }[];
  may: boolean; dirty: boolean; saving: boolean;
  onSave: () => void; onReset: () => void; onToggle: (on: boolean) => void;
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
    <Card>
      <CardHeader
        title="When it goes out" icon={Clock} tone="sky"
        subtitle="The time is read in the mine's own clock. A day the schedule does not cover is simply skipped."
        actions={
          <>
            {dirty && may && (
              <Button variant="ghost" size="sm" onClick={onReset} disabled={saving}>
                Discard
              </Button>
            )}
            {may && (
              <Button variant="primary" size="sm" onClick={onSave} disabled={!dirty || saving}>
                {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        : <Save className="w-3.5 h-3.5" />}
                Save changes
              </Button>
            )}
            <label className="flex items-center gap-2 pl-2 ml-1 border-l border-border">
              <input type="checkbox" checked={draft.enabled} disabled={!may || saving}
                     onChange={(e) => onToggle(e.target.checked)}
                     className="w-4 h-4 accent-emerald cursor-pointer disabled:cursor-not-allowed" />
              <span className="text-[12px] font-semibold text-txt-secondary">
                {draft.enabled ? "On" : "Off"}
              </span>
            </label>
          </>
        }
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
          <Field label="Subject line"
                 hint="Left blank, the report's own name and its dates are used.">
            <input type="text" value={draft.subject ?? ""} disabled={!may}
                   placeholder="Kaliapani Executive Summary — 1 to 7 Dec 2026"
                   onChange={(e) => setDraft({ ...draft, subject: e.target.value })}
                   className={inputClass} />
          </Field>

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
    </Card>
  );
}

/* ── Who receives it ──────────────────────────────────────────────────────── */
function RecipientsCard({ recipients, may, mail, onChanged, onError, onNote }: {
  recipients: Recipient[]; may: boolean; mail: MailConfig;
  onChanged: () => Promise<void>;
  onError: (s: string | null) => void; onNote: (s: string | null) => void;
}) {
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState<number | "add" | "test" | null>(null);

  return (
    <Card>
      <CardHeader
        title="Who receives it" icon={Users} tone="violet"
        subtitle={`Addresses must end in ${mail.allowed_domains.join(" or ") || "an allowed domain"} — the report carries production and cost figures, and nothing checks permissions once it is in an inbox.`}
        actions={may && (
          <Button variant="accent" size="sm" onClick={() => setAdding((v) => !v)}>
            <Plus className="w-3.5 h-3.5" /> Add someone
          </Button>
        )}
      />

      {adding && may && (
        <AddRecipient
          onCancel={() => setAdding(false)}
          onAdded={async (msg) => { setAdding(false); onNote(msg); await onChanged(); }}
          onError={onError}
          busy={busy === "add"} setBusy={(b) => setBusy(b ? "add" : null)}
        />
      )}

      <div className="overflow-x-auto">
        <table className="w-full border-collapse">
          <thead>
            <tr>
              <Th>Name</Th>
              <Th>Address</Th>
              <Th>Employee ID</Th>
              <Th>Added</Th>
              <Th className="text-right">{may ? "Remove" : ""}</Th>
            </tr>
          </thead>
          <tbody>
            {recipients.length === 0 && (
              <EmptyRow colSpan={5}>
                Nobody is on the list yet. Nothing will be sent until somebody is.
              </EmptyRow>
            )}
            {recipients.map((r) => (
              <tr key={r.recipient_id} className="hover:bg-bg-light/60">
                <Td className="font-medium text-txt-primary">
                  {r.display_name || "—"}
                  {r.source === "manual" && (
                    <span className="ml-2 text-[10.5px] text-txt-light">typed in</span>
                  )}
                </Td>
                <Td>
                  <span className={r.deliverable ? "" : "line-through text-txt-light"}>
                    {r.email}
                  </span>
                  {!r.deliverable && (
                    <Chip tone="rose" className="ml-2"
                          title="Outside the allowed domains. This address is not sent to.">
                      <AlertTriangle className="w-3 h-3" /> blocked
                    </Chip>
                  )}
                </Td>
                <Td className="font-mono text-[11.5px]">{r.emp_id || "—"}</Td>
                <Td className="text-[11.5px] text-txt-muted">
                  {when(r.added_at)}{r.added_by ? ` · ${r.added_by}` : ""}
                </Td>
                <Td className="text-right">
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
                </Td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {may && mail.configured && (
        <TestSend busy={busy === "test"} setBusy={(b) => setBusy(b ? "test" : null)}
                  onError={onError} onNote={onNote} />
      )}
    </Card>
  );
}

/* ── Name search, with the address where HR has one ───────────────────────── */
function AddRecipient({ onCancel, onAdded, onError, busy, setBusy }: {
  onCancel: () => void;
  onAdded: (msg: string) => Promise<void>;
  onError: (s: string | null) => void;
  busy: boolean; setBusy: (b: boolean) => void;
}) {
  const [term, setTerm] = useState("");
  const [hits, setHits] = useState<Employee[]>([]);
  const [searching, setSearching] = useState(false);
  const [chosen, setChosen] = useState<Employee | null>(null);
  const [typed, setTyped] = useState("");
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

  const address = chosen ? (chosen.email ?? typed.trim()) : "";
  const needsTyping = Boolean(chosen && !chosen.email);

  const add = async () => {
    if (!chosen || !address) return;
    setBusy(true); onError(null);
    try {
      await api.post("/report-email/recipients", {
        email: address,
        emp_id: chosen.emp_id,
        display_name: chosen.name,
        // Said plainly: an address HR holds, or one somebody typed. The two are
        // not equally trustworthy and the list should not pretend they are.
        source: chosen.email ? "master" : "manual",
      });
      await onAdded(`${chosen.name} added — ${address}`);
    } catch (e) {
      onError(errOf(e, "Could not add that recipient."));
    } finally { setBusy(false); }
  };

  return (
    <div className="px-5 py-4 bg-bg-light/70 border-b border-border space-y-3">
      <Field label="Search the employee master" hint="Name or employee ID, at least two characters.">
        <div className="relative">
          <Search className="w-4 h-4 text-txt-light absolute left-3 top-1/2 -translate-y-1/2" />
          <input autoFocus value={term} onChange={(e) => { setTerm(e.target.value); setChosen(null); }}
                 placeholder="e.g. SAHU, or 10234"
                 className={`${inputClass} pl-9`} />
          {searching && (
            <Loader2 className="w-4 h-4 text-txt-light animate-spin absolute right-3 top-1/2 -translate-y-1/2" />
          )}
        </div>
      </Field>

      {!chosen && hits.length > 0 && (
        <ul className="max-h-60 overflow-y-auto rounded-lg border border-border divide-y divide-border-light bg-bg-base">
          {hits.map((h) => (
            <li key={h.emp_id}>
              <button type="button" onClick={() => { setChosen(h); setTyped(""); }}
                className="w-full text-left px-3 py-2 hover:bg-bg-light flex items-center justify-between gap-3">
                <span className="min-w-0">
                  <span className="block text-[12.5px] font-medium text-txt-primary truncate">
                    {h.name}
                  </span>
                  <span className="block text-[11px] text-txt-muted truncate">
                    {h.emp_id}{h.department ? ` · ${h.department}` : ""}
                  </span>
                </span>
                {h.email
                  ? <Chip tone={h.deliverable ? "emerald" : "rose"}>{h.email}</Chip>
                  : <Chip tone="amber" dot={false}>no address on file</Chip>}
              </button>
            </li>
          ))}
        </ul>
      )}

      {!chosen && term.trim().length >= 2 && !searching && hits.length === 0 && (
        <p className="text-[12px] text-txt-muted">Nobody on the master matches that.</p>
      )}

      {chosen && (
        <div className="rounded-lg border border-border bg-bg-base px-4 py-3 space-y-3">
          <div className="flex items-center justify-between gap-3">
            <div className="min-w-0">
              <p className="text-[13px] font-semibold text-navy truncate">{chosen.name}</p>
              <p className="text-[11.5px] text-txt-muted truncate">
                {chosen.emp_id}
                {chosen.designation ? ` · ${chosen.designation}` : ""}
                {chosen.department ? ` · ${chosen.department}` : ""}
              </p>
            </div>
            <Button variant="ghost" size="sm" onClick={() => setChosen(null)}>Change</Button>
          </div>

          {chosen.email ? (
            <Alert tone={chosen.deliverable ? "success" : "error"}>
              {chosen.deliverable
                ? <>Address from HR: <strong>{chosen.email}</strong></>
                : <>HR holds <strong>{chosen.email}</strong>, which is outside the
                    allowed domains. It cannot be added.</>}
            </Alert>
          ) : (
            <Field label="Email address" required
                   hint="HR holds no address for this person — most of the master has none. Type one.">
              <input type="email" value={typed} autoFocus
                     onChange={(e) => setTyped(e.target.value)}
                     placeholder="name@balasorealloys.com"
                     className={inputClass} />
            </Field>
          )}

          <div className="flex justify-end gap-2">
            <Button variant="ghost" size="sm" onClick={onCancel}>Cancel</Button>
            <Button variant="primary" size="sm" onClick={add}
                    disabled={busy || !address || (chosen.email ? !chosen.deliverable : false)
                              || (needsTyping && !typed.includes("@"))}>
              {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    : <Plus className="w-3.5 h-3.5" />}
              Add to the list
            </Button>
          </div>
        </div>
      )}

      {!chosen && (
        <div className="flex justify-end">
          <Button variant="ghost" size="sm" onClick={onCancel}>Cancel</Button>
        </div>
      )}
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
    <Card>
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
    </Card>
  );
}
