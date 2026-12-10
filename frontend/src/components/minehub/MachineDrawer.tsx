"use client";

/**
 * One machine, everything known about it, in a drawer beside the list.
 *
 * ── WHY ──────────────────────────────────────────────────────────────────────
 * Every screen that lists machines eventually produces the same question —
 * what has actually been going on with this one? — and the only way to answer
 * it was to leave the screen you were on and open four others: the register
 * for what the machine is, the fleet board for what it is doing, the handover
 * log for what the fitter found, the papers for whether it may legally leave
 * the yard. Nobody does that mid-shift, so nobody asks, so a breakdown quietly
 * in its fifth week looks exactly like one reported at breakfast.
 *
 * A drawer costs the list nothing: it opens over the right-hand side, the rows
 * stay where they were, and closing it puts you back exactly where you were
 * looking.
 *
 * ── WHY IT IS NOT PART OF THE PRE-DEPLOYMENT SHEET ───────────────────────────
 * The sheet opened it first, but the register, the fleet board and the
 * handover list all show machines too. It takes an asset_id and nothing else
 * so all of them can open the same drawer over the same machine, rather than
 * each growing its own half-version of this.
 *
 * ── WHAT IS DELIBERATELY NOT DONE HERE ───────────────────────────────────────
 * Nothing is merged into a single status. Every availability row keeps the
 * source that wrote it, because the sheet and the handover are kept apart on
 * purpose and the gap between them is the one thing on this screen worth
 * reading. Resolving them into one word would throw it away.
 */

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import {
  Activity, AlertTriangle, ClipboardList, FileText, Gauge, Loader2,
  ShieldCheck, Truck, Wrench, X,
} from "lucide-react";

import api from "@/lib/api";
import { ago, exactly } from "./when";
import { Alert, Chip, EmptyRow, Td, Th, type Tone } from "./ui";

// ── the register's words, in the mine's ─────────────────────────────────────
//
// availability_event.state is a database word. Nobody says "UNDER_MAINTENANCE"
// out loud, and a column of them reads as a dump rather than a history.
const STATE: Record<string, { label: string; tone: Tone }> = {
  AVAILABLE:           { label: "Available",        tone: "emerald" },
  BREAKDOWN:           { label: "Breakdown",        tone: "rose" },
  UNDER_MAINTENANCE:   { label: "Maintenance",      tone: "sky" },
  MAINTENANCE:         { label: "Maintenance",      tone: "sky" },
  LOCKED:              { label: "Held",             tone: "violet" },
  RESTRICTED:          { label: "Restricted",       tone: "slate" },
  INSPECTION_HOLD:     { label: "Inspection hold",  tone: "amber" },
  COMPLIANCE_HOLD:     { label: "Papers hold",      tone: "amber" },
  FUEL_REQUIRED:       { label: "Needs fuel",       tone: "amber" },
  LOCATION_RESTRICTED: { label: "Location limited", tone: "slate" },
  PLANNED_DOWN:        { label: "Planned down",     tone: "indigo" },
};

// Who wrote the row. Said as an activity rather than a system name: "the
// handover says" is a fact about the mine, "HOTO says" is a fact about us.
const WHO: Record<string, string> = {
  PRE_DEPLOYMENT: "pre-deployment sheet",
  HOTO:           "handover",
  TELEMATICS:     "tracker",
  MANUAL:         "entered by hand",
  HRMS:           "HR record",
};

const SEVERITY: Record<string, Tone> = {
  CRITICAL: "rose", HIGH: "amber", MEDIUM: "gold", LOW: "slate",
};

const HANDOVER: Record<string, string> = {
  START_HANDOVER: "Taken on",
  MID_SHIFT:      "Mid-shift check",
  END_HANDOVER:   "Handed off",
};

function prettify(word: string | null): string {
  if (!word) return "—";
  return word.charAt(0) + word.slice(1).toLowerCase().replace(/_/g, " ");
}

function stateOf(state: string | null, downKind?: string | null) {
  const known = state ? STATE[state] : undefined;
  const base = known ?? { label: prettify(state), tone: "slate" as Tone };
  return downKind === "LONG"
    ? { label: `Long ${base.label.toLowerCase()}`, tone: base.tone }
    : base;
}

function day(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return `${String(d.getDate()).padStart(2, "0")}-`
       + `${String(d.getMonth() + 1).padStart(2, "0")}-${d.getFullYear()}`;
}

// ── what the endpoint returns ───────────────────────────────────────────────

interface Asset {
  asset_id: number; fleet_code: string; asset_ref: string | null;
  registration_no: string | null; nickname: string | null;
  make: string | null; model: string | null; year_of_make: number | null;
  capacity: string | null; capacity_uom: string | null;
  ownership: string | null; status: string | null;
  current_reading: string | null; reading_uom: string | null;
  reading_as_on: string | null; commissioned_on: string | null;
  sap_equipment_no: string | null; contract_no: string | null;
  po_valid_to: string | null; remarks: string | null;
  type_name: string | null; category: string | null;
  owner: string | null; supplier: string | null;
  home_location: string | null; plant: string | null; department: string | null;
}

interface Episode {
  availability_event_id: number;
  state: string; down_kind: string | null;
  reason: string | null; remarks: string | null;
  source: string; started_at: string; ended_at: string | null;
  declared_for: string | null;
  recorded_by: string | null; released_by: string | null;
  days: number | null;
}

interface Defect {
  defect_id: number; defect_ref: string | null;
  severity: string; description: string; state: string;
  blocks_operation: boolean; item_label: string | null;
  raised_by: string; raised_at: string;
  rectified_at: string | null; rectification_note: string | null;
  verified_at: string | null; closed_at: string | null;
  target_date: string | null; open: boolean;
}

interface Handover {
  session_id: number; session_ref: string | null;
  session_type: string; status: string;
  shift_code: string | null; production_day: string | null;
  captured_at: string; meter_reading: string | null; meter_uom: string | null;
  fuel_level: string | null; operator_emp_id: string | null;
  operator: string | null;
  blocked_reason: string | null; reject_reason: string | null;
  remarks: string | null;
}

interface Paper {
  asset_compliance_id: number; document_type: string;
  document_no: string | null; provider: string | null;
  valid_from: string | null; valid_upto: string | null;
  status: string | null; days_left: number | null;
}

interface Logged {
  // A uuid, not a number — the event log keys itself so an event captured in
  // the field can be written once from two places.
  event_id: string; event_type: string; occurred_at: string;
  recorded_by: string | null; source: string | null;
  payload: Record<string, unknown> | null;
}

interface Story {
  asset: Asset; availability: Episode[]; defects: Defect[];
  handovers: Handover[]; papers: Paper[]; activity: Logged[];
}

type Page = "status" | "defects" | "handovers" | "papers" | "log";

export default function MachineDrawer({ assetId, onClose }: {
  assetId: number | null;
  onClose: () => void;
}) {
  const [story, setStory] = useState<Story | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState<Page>("status");

  const load = useCallback(async (id: number) => {
    setBusy(true); setError(null);
    try {
      const r = await api.get(`/minehub/assets/${id}/history`);
      setStory(r.data);
    } catch {
      setError("This machine's history could not be read.");
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    if (assetId === null) { setStory(null); return; }
    setPage("status");
    void load(assetId);
  }, [assetId, load]);

  // Escape closes, as it does for the dialog. The handler goes on once per
  // opening rather than per render, so a parent re-render cannot drop it.
  useEffect(() => {
    if (assetId === null) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [assetId, onClose]);

  // What is holding the machine right now, from every record that has an
  // opinion. Shown together and never resolved — two open rows from two
  // sources IS the finding.
  const openNow = useMemo(
    () => (story?.availability ?? []).filter(
      (e) => !e.ended_at && e.state !== "AVAILABLE"),
    [story]);

  const openDefects = (story?.defects ?? []).filter((d) => d.open);
  const expiring = (story?.papers ?? []).filter(
    (p) => p.days_left !== null && p.days_left < 30);

  if (assetId === null || typeof document === "undefined") return null;

  const a = story?.asset;
  const pages: { id: Page; label: string; icon: React.ElementType; count?: number }[] = [
    { id: "status",    label: "Status",    icon: Activity,
      count: story?.availability.length },
    { id: "defects",   label: "Defects",   icon: AlertTriangle,
      count: openDefects.length || story?.defects.length },
    { id: "handovers", label: "Handovers", icon: ClipboardList,
      count: story?.handovers.length },
    { id: "papers",    label: "Papers",    icon: ShieldCheck,
      count: story?.papers.length },
    { id: "log",       label: "Log",       icon: FileText,
      count: story?.activity.length },
  ];

  return createPortal(
    <div
      className="fixed inset-0 z-[10000] flex justify-end bg-navy/30
                 motion-safe:animate-[toastIn_.15s_ease-out]"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <aside
        role="dialog"
        aria-label={a ? `${a.fleet_code} — machine history` : "Machine history"}
        className="h-full w-full sm:w-[34rem] max-w-full bg-bg-base
                   border-l border-border-light shadow-xl
                   flex flex-col min-h-0"
      >
        {/* ── who this is ───────────────────────────────────────────────── */}
        <header className="px-5 py-4 border-b border-border-light shrink-0">
          <div className="flex items-start gap-3">
            <span className="w-10 h-10 rounded-xl bg-gold/10 text-gold-dark
                             flex items-center justify-center shrink-0">
              {a?.category === "HAULAGE"
                ? <Truck className="w-5 h-5" />
                : <Wrench className="w-5 h-5" />}
            </span>
            <div className="min-w-0 flex-1">
              <h2 className="text-[17px] font-semibold text-navy truncate">
                {a?.fleet_code ?? "…"}
              </h2>
              <p className="text-[12px] text-txt-muted truncate">
                {[a?.type_name, a?.make, a?.model].filter(Boolean).join(" · ")
                  || "—"}
              </p>
            </div>
            <button
              type="button" onClick={onClose} aria-label="Close"
              className="p-2 -m-1 rounded-lg text-txt-light
                         hover:text-navy hover:bg-bg-light transition-colors"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 mt-3">
            {a?.ownership && (
              <Chip tone={a.ownership === "HIRED" ? "sky" : "slate"} dot={false}>
                {prettify(a.ownership)}
              </Chip>
            )}
            {a?.status && (
              <Chip tone={a.status === "ACTIVE" ? "emerald" : "amber"}>
                {prettify(a.status)}
              </Chip>
            )}
            {a?.registration_no && (
              <Chip tone="navy" dot={false}>{a.registration_no}</Chip>
            )}
            {a?.home_location && (
              <Chip tone="slate" dot={false}>{a.home_location}</Chip>
            )}
          </div>
        </header>

        {/* ── what is true right now ────────────────────────────────────── */}
        {!busy && story && (
          <div className="px-5 py-3 border-b border-border-light shrink-0
                          bg-surface-sunken">
            {openNow.length === 0 ? (
              <p className="text-[12.5px] text-emerald font-medium">
                Nothing is holding this machine.
              </p>
            ) : (
              <div className="space-y-1.5">
                {openNow.map((e) => {
                  const s = stateOf(e.state, e.down_kind);
                  return (
                    <div key={e.availability_event_id}
                         className="flex items-start gap-2 text-[12px]">
                      <Chip tone={s.tone}>{s.label}</Chip>
                      <div className="min-w-0 flex-1">
                        <span className="text-txt-primary">
                          {e.reason || e.remarks || "no reason recorded"}
                        </span>
                        <div className="text-[10.5px] text-txt-light">
                          {WHO[e.source] ?? prettify(e.source)}
                          {" · "}
                          <span title={exactly(e.started_at)}>
                            {e.days === 0 ? "since today"
                              : `${e.days}d — since ${day(e.started_at)}`}
                          </span>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            {/* The two things that change what you do with a machine today,
                said once at the top rather than hidden behind a tab. */}
            {(openDefects.length > 0 || expiring.length > 0) && (
              <div className="flex flex-wrap gap-1.5 mt-2.5">
                {openDefects.length > 0 && (
                  <button onClick={() => setPage("defects")}>
                    <Chip tone={openDefects.some((d) => d.blocks_operation)
                      ? "rose" : "amber"}>
                      {openDefects.length} open defect
                      {openDefects.length === 1 ? "" : "s"}
                      {openDefects.some((d) => d.blocks_operation)
                        ? " · holds the machine" : ""}
                    </Chip>
                  </button>
                )}
                {expiring.length > 0 && (
                  <button onClick={() => setPage("papers")}>
                    <Chip tone={expiring.some(
                      (p) => (p.days_left ?? 0) < 0) ? "rose" : "amber"}>
                      {expiring.length} paper
                      {expiring.length === 1 ? "" : "s"} due
                    </Chip>
                  </button>
                )}
              </div>
            )}
          </div>
        )}

        {/* ── which part of the story ───────────────────────────────────── */}
        <nav className="px-3 pt-3 shrink-0 flex gap-1 overflow-x-auto">
          {pages.map((p) => {
            const on = p.id === page;
            const Icon = p.icon;
            return (
              <button
                key={p.id}
                onClick={() => setPage(p.id)}
                aria-pressed={on}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg
                            text-[12px] font-semibold whitespace-nowrap
                            transition-colors
                            ${on ? "bg-bg-section text-navy"
                                 : "text-txt-muted hover:text-navy hover:bg-bg-light"}`}
              >
                <Icon className={`w-3.5 h-3.5 ${on ? "" : "text-txt-light"}`} />
                {p.label}
                {p.count ? (
                  <span className="text-[10.5px] text-txt-light">{p.count}</span>
                ) : null}
              </button>
            );
          })}
        </nav>

        {/* ── the story ─────────────────────────────────────────────────── */}
        <div className="flex-1 min-h-0 overflow-y-auto px-5 py-4">
          {busy && (
            <div className="flex items-center gap-2 text-sm text-txt-muted
                            py-10 justify-center">
              <Loader2 className="w-4 h-4 animate-spin" /> Reading its history…
            </div>
          )}
          {error && <Alert tone="error">{error}</Alert>}

          {!busy && story && page === "status" && (
            <Status story={story} />
          )}
          {!busy && story && page === "defects" && (
            <Defects defects={story.defects} />
          )}
          {!busy && story && page === "handovers" && (
            <Handovers handovers={story.handovers} />
          )}
          {!busy && story && page === "papers" && (
            <Papers papers={story.papers} />
          )}
          {!busy && story && page === "log" && (
            <Log activity={story.activity} />
          )}
        </div>
      </aside>
    </div>,
    document.body);
}

/* ── Status: the whole availability history, source kept on every row ─────── */

function Status({ story }: { story: Story }) {
  const a = story.asset;
  const facts: [string, React.ReactNode][] = [
    ["Equipment type", a.type_name ?? "—"],
    ["Register code", a.asset_ref ?? "—"],
    ["Owner", a.ownership === "HIRED" ? (a.supplier ?? "hired") : (a.owner ?? "—")],
    ["Plant", a.plant ?? "—"],
    ["Department", a.department ?? "—"],
    ["Capacity", a.capacity ? `${a.capacity} ${a.capacity_uom ?? ""}`.trim() : "—"],
    ["Reading", a.current_reading
      ? `${a.current_reading} ${a.reading_uom ?? ""} · ${day(a.reading_as_on)}`
      : "—"],
    ["SAP equipment", a.sap_equipment_no ?? "—"],
  ];

  return (
    <div className="space-y-5">
      <section>
        <Heading icon={Gauge}>What it is</Heading>
        <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-[12px]">
          {facts.map(([k, v]) => (
            <div key={k} className="min-w-0">
              <dt className="text-[10.5px] text-txt-light">{k}</dt>
              <dd className="text-txt-primary truncate" title={String(v)}>{v}</dd>
            </div>
          ))}
        </dl>
      </section>

      <section>
        <Heading icon={Activity}>
          Everything that has held it, newest first
        </Heading>
        {story.availability.length === 0 ? (
          <Nothing>No availability has ever been recorded for this machine.</Nothing>
        ) : (
          <ol className="space-y-2.5">
            {story.availability.map((e) => {
              const s = stateOf(e.state, e.down_kind);
              const open = !e.ended_at;
              return (
                <li key={e.availability_event_id}
                    className={`rounded-lg border px-3 py-2
                                ${open ? "border-border bg-surface-sunken"
                                       : "border-border-light"}`}>
                  <div className="flex items-center gap-2 flex-wrap">
                    <Chip tone={s.tone}>{s.label}</Chip>
                    {open && (
                      <span className="text-[10.5px] font-semibold text-gold-dark">
                        still open
                      </span>
                    )}
                    <span className="ml-auto text-[10.5px] text-txt-light
                                     tabular-nums">
                      {e.days === null ? "" : `${e.days}d`}
                    </span>
                  </div>
                  {(e.reason || e.remarks) && (
                    <p className="text-[12px] text-txt-primary mt-1">
                      {e.reason || e.remarks}
                    </p>
                  )}
                  <p className="text-[10.5px] text-txt-light mt-1">
                    {WHO[e.source] ?? prettify(e.source)}
                    {e.recorded_by ? ` · ${e.recorded_by}` : ""}
                    {" · "}
                    <span title={exactly(e.started_at)}>
                      {day(e.started_at)}
                    </span>
                    {e.ended_at && (
                      <span title={exactly(e.ended_at)}>
                        {" → "}{day(e.ended_at)}
                        {e.released_by ? ` by ${e.released_by}` : ""}
                      </span>
                    )}
                  </p>
                </li>
              );
            })}
          </ol>
        )}
      </section>
    </div>
  );
}

/* ── Defects ──────────────────────────────────────────────────────────────── */

function Defects({ defects }: { defects: Defect[] }) {
  if (defects.length === 0) {
    return <Nothing>No defect has ever been raised against this machine.</Nothing>;
  }
  return (
    <ol className="space-y-2.5">
      {defects.map((d) => (
        <li key={d.defect_id}
            className={`rounded-lg border px-3 py-2
                        ${d.open ? "border-border bg-surface-sunken"
                                 : "border-border-light"}`}>
          <div className="flex items-center gap-2 flex-wrap">
            <Chip tone={SEVERITY[d.severity] ?? "slate"}>
              {prettify(d.severity)}
            </Chip>
            <Chip tone={d.open ? "amber" : "emerald"} dot={false}>
              {prettify(d.state)}
            </Chip>
            {d.blocks_operation && d.open && (
              <span className="text-[10.5px] font-semibold text-danger
                               flex items-center gap-1">
                <AlertTriangle className="w-3 h-3" /> holds the machine
              </span>
            )}
            {d.defect_ref && (
              <span className="ml-auto text-[10.5px] text-txt-light">
                {d.defect_ref}
              </span>
            )}
          </div>
          <p className="text-[12px] text-txt-primary mt-1">{d.description}</p>
          {d.item_label && (
            <p className="text-[10.5px] text-txt-muted mt-0.5">{d.item_label}</p>
          )}
          {d.rectification_note && (
            <p className="text-[11px] text-txt-muted mt-1">
              Repair: {d.rectification_note}
            </p>
          )}
          <p className="text-[10.5px] text-txt-light mt-1">
            raised by {d.raised_by}
            {" · "}
            <span title={exactly(d.raised_at)}>{ago(d.raised_at)}</span>
            {d.target_date ? ` · due ${day(d.target_date)}` : ""}
          </p>
        </li>
      ))}
    </ol>
  );
}

/* ── Handovers ────────────────────────────────────────────────────────────── */

function Handovers({ handovers }: { handovers: Handover[] }) {
  if (handovers.length === 0) {
    return <Nothing>This machine has never been handed over on the app.</Nothing>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr>
            <Th>When</Th>
            <Th>What</Th>
            <Th>Who</Th>
            <Th className="text-right">Reading</Th>
          </tr>
        </thead>
        <tbody>
          {handovers.map((h) => (
            <tr key={h.session_id}>
              <Td title={exactly(h.captured_at)}>
                {day(h.production_day ?? h.captured_at)}
                <div className="text-[10.5px] text-txt-light">
                  {h.shift_code ? `${h.shift_code} shift` : ago(h.captured_at)}
                </div>
              </Td>
              <Td>
                {HANDOVER[h.session_type] ?? prettify(h.session_type)}
                <div className="mt-0.5">
                  <Chip
                    tone={h.status === "BLOCKED" || h.status === "REJECTED"
                      ? "rose"
                      : h.status === "ACCEPTED" || h.status === "SUBMITTED"
                        ? "emerald" : "slate"}
                    dot={false}
                  >
                    {prettify(h.status)}
                  </Chip>
                </div>
                {(h.blocked_reason || h.reject_reason) && (
                  <div className="text-[10.5px] text-danger mt-0.5">
                    {h.blocked_reason || h.reject_reason}
                  </div>
                )}
              </Td>
              <Td>
                <span className="text-txt-muted">
                  {h.operator ?? h.operator_emp_id ?? "—"}
                </span>
              </Td>
              <Td className="text-right tabular-nums text-txt-muted">
                {h.meter_reading
                  ? `${h.meter_reading} ${h.meter_uom ?? ""}`.trim() : "—"}
                {h.fuel_level !== null && h.fuel_level !== undefined && (
                  <div className="text-[10.5px] text-txt-light">
                    fuel {h.fuel_level}%
                  </div>
                )}
              </Td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ── Papers ───────────────────────────────────────────────────────────────── */

function Papers({ papers }: { papers: Paper[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr>
            <Th>Paper</Th>
            <Th>Number</Th>
            <Th className="text-right">Valid to</Th>
          </tr>
        </thead>
        <tbody>
          {papers.length === 0 && (
            <EmptyRow colSpan={3}>No papers are on file for this machine.</EmptyRow>
          )}
          {papers.map((p) => {
            const left = p.days_left;
            const gone = left !== null && left < 0;
            return (
              <tr key={p.asset_compliance_id}>
                <Td>
                  {prettify(p.document_type)}
                  {p.provider && (
                    <div className="text-[10.5px] text-txt-light">{p.provider}</div>
                  )}
                </Td>
                <Td><span className="text-txt-muted">{p.document_no || "—"}</span></Td>
                <Td className="text-right tabular-nums">
                  {day(p.valid_upto)}
                  <div className={`text-[10.5px] ${
                    gone ? "text-danger font-medium"
                      : left !== null && left < 30 ? "text-warning"
                        : "text-txt-light"}`}>
                    {left === null ? ""
                      : gone ? `expired ${Math.abs(left)}d ago`
                        : `${left}d left`}
                  </div>
                </Td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/* ── Log ──────────────────────────────────────────────────────────────────── */

function Log({ activity }: { activity: Logged[] }) {
  if (activity.length === 0) {
    return <Nothing>Nothing has been recorded against this machine yet.</Nothing>;
  }
  return (
    <ol className="space-y-2">
      {activity.map((e) => (
        <li key={e.event_id} className="text-[12px] flex gap-2">
          <span className="w-1.5 h-1.5 rounded-full bg-border mt-1.5 shrink-0" />
          <div className="min-w-0">
            <span className="text-txt-primary font-medium">
              {prettify(e.event_type)}
            </span>
            <span className="text-txt-light"> · </span>
            <span className="text-txt-light" title={exactly(e.occurred_at)}>
              {ago(e.occurred_at)}
            </span>
            {e.recorded_by && (
              <span className="text-txt-light"> · {e.recorded_by}</span>
            )}
            {e.payload && Object.keys(e.payload).length > 0 && (
              <div className="text-[10.5px] text-txt-muted truncate">
                {Object.entries(e.payload)
                  .filter(([, v]) => v !== null && v !== "")
                  .map(([k, v]) => `${k.replace(/_/g, " ")}: ${v}`)
                  .join(" · ")}
              </div>
            )}
          </div>
        </li>
      ))}
    </ol>
  );
}

/* ── small shared pieces ──────────────────────────────────────────────────── */

function Heading({ icon: Icon, children }: {
  icon: React.ElementType; children: React.ReactNode;
}) {
  return (
    <h3 className="flex items-center gap-1.5 text-[11px] font-semibold
                   text-txt-secondary mb-2">
      <Icon className="w-3.5 h-3.5 text-txt-light" />
      {children}
    </h3>
  );
}

function Nothing({ children }: { children: React.ReactNode }) {
  return (
    <p className="text-[12.5px] text-txt-muted py-6 text-center">{children}</p>
  );
}
