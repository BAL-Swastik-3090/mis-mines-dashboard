"use client";

/**
 * The pre-deployment equipment status sheet.
 *
 * ── WHY ──────────────────────────────────────────────────────────────────────
 * The mine fills one of these in before every shift: every machine, is it
 * ready, is it broken, is it in for maintenance, and a line about why. It has
 * been a spreadsheet retyped from scratch each time.
 *
 * Retyping is not the expensive part. The expensive part is that a sheet typed
 * fresh every morning cannot show you that MAN-12's low RPM has been on it for
 * five weeks — every copy looks one day old. So nothing is ever obviously
 * overdue, and a breakdown that has quietly become permanent reads exactly
 * like one reported at breakfast.
 *
 * ── WHAT THIS CHANGES ────────────────────────────────────────────────────────
 * You type what CHANGED. Everything else is carried forward with the day count
 * attached, so "down 37 days" is on the screen without anybody tracking it.
 *
 * ── WHY IT IS NOT ITS OWN LIST ───────────────────────────────────────────────
 * A declaration here writes to the same availability record the handover and
 * the fleet board read. Marking a machine broken here marks it broken there,
 * within the same second. That is the point: the mine already had a sheet that
 * nobody else could see, and a second one would have been no better.
 */

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle, CalendarDays, CheckCircle2, Download, Loader2, Search,
  Truck, Wrench,
} from "lucide-react";

import api from "@/lib/api";
import { useAuth } from "@/contexts/useAuth";
import {
  Alert, Button, Card, CardHeader, Chip, EmptyRow, filterSelectClass,
  inputClass, Td, Th, Tile, type Tone,
} from "./ui";

// ── the four words the sheet uses ───────────────────────────────────────────
//
// These are the mine's own words, not the database's. "Running B/D" and "Long
// B/D" are what is written on the paper, and the difference between them is
// the single most useful thing on the sheet: one is coming back, one is not.
type Declaration = "READY" | "RUNNING_BD" | "LONG_BD" | "MAINTENANCE"
  | "LOCKED" | "RESTRICTED";

const SAYS: Record<Declaration, { label: string; tone: Tone; short: string }> = {
  READY:       { label: "Ready",       tone: "emerald", short: "OK" },
  RUNNING_BD:  { label: "Running B/D", tone: "amber",   short: "R-B/D" },
  LONG_BD:     { label: "Long B/D",    tone: "rose",    short: "L-B/D" },
  MAINTENANCE: { label: "Maintenance", tone: "sky",     short: "Maint" },
  // Not a choice: a machine mid-handover is held by somebody else, and the
  // sheet should say so rather than quietly calling it ready.
  LOCKED:      { label: "In handover", tone: "violet",  short: "HOTO" },
  RESTRICTED:  { label: "Restricted",  tone: "slate",   short: "Ltd" },
};

const CHOICES: Declaration[] = ["READY", "RUNNING_BD", "LONG_BD", "MAINTENANCE"];

interface Machine {
  asset_id: number;
  fleet_code: string;
  asset_ref: string | null;
  type_name: string | null;
  category: string | null;
  is_tipper: boolean;
  hired: boolean;
  declaration: Declaration;
  reason: string;
  since: string | null;
  down_days: number | null;
  declared_for: string | null;
  recorded_by: string | null;
  carried_over: boolean;
  // What the handover (or anything else) says. Deliberately NOT merged into
  // the declaration above: the sheet and the handover are two activities by
  // two people at two moments, and the gap between them is worth seeing.
  elsewhere: Declaration | null;
  elsewhere_reason: string;
  elsewhere_source: string | null;
  elsewhere_days: number | null;
  disagrees: boolean;
}

interface Box {
  owner: string; kind: string;
  total: number; running: number; down: number; long_down: number;
}

interface Sheet {
  day: string; shift: string | null;
  machines: Machine[]; summary: Box[];
  disagreements: number;
}

const SHIFTS = ["A", "B", "C", "GENERAL"];

function today(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(
    d.getDate()).padStart(2, "0")}`;
}

export default function PreDeploymentPanel() {
  // Declaring on the sheet changes what a machine IS, which the fleet board
  // and the handover both read — so it takes the same right as changing the
  // machine itself, not a weaker one invented for this screen.
  const can = useAuth((s) => s.can);
  const mayDeclare = can("platform.registry.manage");

  const [day, setDay] = useState(today());
  const [shift, setShift] = useState("A");
  const [sheet, setSheet] = useState<Sheet | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // The message AND whether it carried a clash with another record. A line
  // saying the handover still holds the machine over a critical brake defect
  // is not good news, and rendering it in the same green as "saved" is how a
  // warning gets read as a tick.
  const [said, setSaid] = useState<{ text: string; clash: boolean } | null>(null);
  const [find, setFind] = useState("");
  const [only, setOnly] = useState<"all" | "down" | "todo" | "clash">("all");
  const [saving, setSaving] = useState<number | null>(null);

  const load = useCallback(async () => {
    setBusy(true); setError(null);
    try {
      const r = await api.get("/minehub/predeployment",
                              { params: { day, shift } });
      setSheet(r.data);
    } catch {
      setError("The sheet could not be loaded. It may just need another go.");
    } finally {
      setBusy(false);
    }
  }, [day, shift]);

  useEffect(() => { void load(); }, [load]);

  const machines = useMemo(() => {
    const q = find.trim().toLowerCase();
    return (sheet?.machines ?? []).filter((m) => {
      if (only === "down" && m.declaration === "READY") return false;
      // "Not looked at yet" — carried over from a previous day and nobody has
      // confirmed it today. This is the list somebody actually works through.
      if (only === "todo" && !m.carried_over) return false;
      if (only === "clash" && !m.disagrees) return false;
      if (!q) return true;
      return [m.fleet_code, m.asset_ref, m.type_name, m.reason]
        .some((v) => (v ?? "").toLowerCase().includes(q));
    });
  }, [sheet, find, only, ]);

  const tippers = machines.filter((m) => m.is_tipper);
  const rest = machines.filter((m) => !m.is_tipper);

  async function declare(m: Machine, said: Declaration, reason: string) {
    setSaving(m.asset_id); setError(null);
    try {
      const r = await api.post("/minehub/predeployment/declare", {
        asset_id: m.asset_id, declaration: said, reason, day,
      });
      setSaid(r.data?.message
        ? { text: r.data.message, clash: Boolean(r.data.clash) }
        : null);
      await load();
    } catch (e) {
      const detail = (e as { response?: { data?: { detail?: string } } })
        ?.response?.data?.detail;
      setError(detail ?? "That could not be recorded.");
    } finally {
      setSaving(null);
    }
  }

  const down = (sheet?.machines ?? []).filter((m) => m.declaration !== "READY");
  const todo = (sheet?.machines ?? []).filter((m) => m.carried_over);

  return (
    <div className="space-y-4">
      {/* ── which day, which shift ─────────────────────────────────────── */}
      <Card>
        <CardHeader
          title="Pre-deployment status"
          subtitle="What each machine is, before the shift starts. Type what changed — the rest carries forward."
          icon={CalendarDays}
          tone="gold"
        />

        {/* Which day, which shift.
            These live on their own row rather than in the header's actions
            slot: a date field, four shift buttons and an export are a toolbar,
            and squeezed in beside a title they ran off the left edge of the
            card the first time this was opened in a narrow pane. */}
        <div className="px-5 py-3 border-b border-border-light
                        flex flex-wrap items-center gap-2">
          <input
            type="date"
            value={day}
            onChange={(e) => setDay(e.target.value)}
            className={inputClass + " !w-[10.5rem] flex-none"}
            aria-label="Which day"
          />
          <div className="flex flex-wrap gap-1">
            {SHIFTS.map((s) => (
              <button
                key={s}
                onClick={() => setShift(s)}
                className={filterSelectClass(shift === s, true)}
                aria-pressed={shift === s}
              >
                {s === "GENERAL" ? "Gen" : s}
              </button>
            ))}
          </div>
          <div className="ml-auto">
            <Button
              variant="secondary"
              onClick={() => {
                const q = new URLSearchParams({ day, shift }).toString();
                window.open(`/api/minehub/predeployment/export?${q}`, "_blank");
              }}
            >
              <Download className="w-3.5 h-3.5" /> Excel
            </Button>
          </div>
        </div>

        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 p-4 pt-0">
          {(sheet?.summary ?? []).map((b) => (
            <Tile
              key={`${b.owner}-${b.kind}`}
              label={`${b.owner} ${b.kind}`}
              value={`${b.running} / ${b.total}`}
              hint={b.down
                ? `${b.down} down${b.long_down ? `, ${b.long_down} long` : ""}`
                : "all working"}
              tone={b.long_down ? "rose" : b.down ? "gold" : "emerald"}
            />
          ))}
        </div>
      </Card>

      {said && (
        <Alert tone={said.clash ? "warning" : "success"}>{said.text}</Alert>
      )}
      {error && <Alert tone="error">{error}</Alert>}

      {/* ── narrow it down ──────────────────────────────────────────────── */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative flex-1 min-w-[12rem]">
          <Search className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 text-txt-light" />
          <input
            value={find}
            onChange={(e) => setFind(e.target.value)}
            placeholder="Machine, type, reason…"
            className={inputClass + " pl-9"}
          />
        </div>
        <button onClick={() => setOnly("all")} className={filterSelectClass(only === "all")}>
          Everything · {sheet?.machines.length ?? 0}
        </button>
        <button onClick={() => setOnly("down")} className={filterSelectClass(only === "down")}>
          Not working · {down.length}
        </button>
        <button onClick={() => setOnly("todo")} className={filterSelectClass(only === "todo")}>
          Not checked today · {todo.length}
        </button>
        {/* The morning's real question: where does this sheet and the
            handover describe the same machine differently? */}
        <button
          onClick={() => setOnly("clash")}
          className={filterSelectClass(only === "clash")}
          title="Machines this sheet and the handover describe differently"
        >
          Differs from handover · {sheet?.disagreements ?? 0}
        </button>
      </div>

      {busy && (
        <div className="flex items-center gap-2 text-sm text-txt-muted py-8 justify-center">
          <Loader2 className="w-4 h-4 animate-spin" /> Reading the sheet…
        </div>
      )}

      {!busy && (
        <div className="grid grid-cols-1 2xl:grid-cols-2 gap-4">
          <Group
            title="Tippers"
            icon={Truck}
            machines={tippers}
            onDeclare={declare}
            saving={saving}
            mayDeclare={mayDeclare}
          />
          <Group
            title="Machines"
            icon={Wrench}
            machines={rest}
            onDeclare={declare}
            saving={saving}
            mayDeclare={mayDeclare}
          />
        </div>
      )}
    </div>
  );
}

function Group({ title, icon: Icon, machines, onDeclare, saving, mayDeclare }: {
  title: string;
  icon: React.ElementType;
  machines: Machine[];
  onDeclare: (m: Machine, said: Declaration, reason: string) => void;
  saving: number | null;
  mayDeclare: boolean;
}) {
  const down = machines.filter((m) => m.declaration !== "READY").length;
  const clashes = machines.filter((m) => m.disagrees).length;

  // "all working" counts only what THIS sheet says, so a group holding one
  // machine the workshop has locked was headed "all working" — on the very
  // filter whose job is to show that it isn't. The disagreement is part of
  // the group's state, so it belongs in the group's line.
  const note = [
    down ? `${down} not working` : "",
    clashes ? `${clashes} differ${clashes === 1 ? "s" : ""} from the handover` : "",
  ].filter(Boolean).join(" · ") || "all working";

  return (
    <Card>
      <CardHeader
        title={`${title} · ${machines.length}`}
        subtitle={note}
        icon={Icon}
        tone={clashes ? "rose" : down ? "gold" : "emerald"}
      />
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr>
              <Th>Machine</Th>
              <Th>Status</Th>
              <Th>What is wrong</Th>
              <Th className="text-right">Down for</Th>
            </tr>
          </thead>
          <tbody>
            {machines.length === 0 && (
              <EmptyRow colSpan={4}>Nothing here.</EmptyRow>
            )}
            {machines.map((m) => (
              <Row
                key={m.asset_id}
                m={m}
                onDeclare={onDeclare}
                saving={saving === m.asset_id}
                mayDeclare={mayDeclare}
              />
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function Row({ m, onDeclare, saving, mayDeclare }: {
  m: Machine;
  onDeclare: (m: Machine, said: Declaration, reason: string) => void;
  saving: boolean;
  mayDeclare: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState<Declaration>(m.declaration);
  const [reason, setReason] = useState(m.reason);

  // The row's own copy only lives while the editor is open; once the save
  // lands the sheet reloads and the prop is the truth again.
  useEffect(() => {
    if (!open) { setPicked(m.declaration); setReason(m.reason); }
  }, [m.declaration, m.reason, open]);

  const says = SAYS[m.declaration] ?? SAYS.READY;
  const needsReason = picked === "RUNNING_BD" || picked === "LONG_BD";
  const locked = m.declaration === "LOCKED";

  return (
    <>
      <tr className={m.carried_over ? "bg-warning/[0.04]" : undefined}>
        <Td>
          <button
            onClick={() => mayDeclare && !locked && setOpen((v) => !v)}
            className={mayDeclare && !locked
              ? "font-medium hover:underline text-left"
              : "font-medium text-left cursor-default"}
            title={locked ? "A handover has this machine" : undefined}
          >
            {m.fleet_code}
          </button>
          <div className="text-[11px] text-txt-light">{m.type_name}</div>
        </Td>
        <Td>
          <div className="flex items-center gap-1.5">
            <Chip tone={says.tone}>{says.label}</Chip>
            {m.hired && <Chip tone="sky" dot={false}>hired</Chip>}
          </div>
        </Td>
        <Td title={m.reason}>
          <span className="text-txt-muted">{m.reason || "—"}</span>
          {m.carried_over && (
            <div className="text-[10.5px] text-warning mt-0.5">
              carried over · nobody has confirmed this today
            </div>
          )}
          {m.disagrees && m.elsewhere && (
            <div className="text-[10.5px] text-danger mt-0.5 flex items-start gap-1">
              <AlertTriangle className="w-3 h-3 mt-[1px] shrink-0" />
              <span>
                the handover has this as{" "}
                <strong>{SAYS[m.elsewhere]?.label ?? m.elsewhere}</strong>
                {m.elsewhere_reason ? ` — ${m.elsewhere_reason}` : ""}
              </span>
            </div>
          )}
        </Td>
        <Td className="text-right tabular-nums">
          {m.declaration === "READY" ? "—"
            : m.down_days === null ? "—"
            : m.down_days === 0 ? <span className="text-txt-muted">today</span>
            : (
              <span className={m.down_days >= 14 ? "text-danger font-medium" : ""}>
                {m.down_days}d
              </span>
            )}
        </Td>
      </tr>

      {open && (
        <tr>
          <td colSpan={4} className="bg-surface-sunken px-4 py-3">
            <div className="flex flex-wrap items-center gap-2 mb-2">
              {CHOICES.map((c) => (
                <button
                  key={c}
                  onClick={() => setPicked(c)}
                  className={filterSelectClass(picked === c)}
                >
                  {SAYS[c].label}
                </button>
              ))}
            </div>
            {needsReason && (
              <input
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                placeholder="What is wrong with it? The workshop reads this."
                className={inputClass + " mb-2"}
                autoFocus
              />
            )}
            <div className="flex items-center gap-2">
              <Button
                variant="primary"
                onClick={() => { onDeclare(m, picked, reason); setOpen(false); }}
                disabled={saving || (needsReason && !reason.trim())}
              >
                {saving
                  ? <><Loader2 className="w-3.5 h-3.5 animate-spin" /> Saving…</>
                  : <><CheckCircle2 className="w-3.5 h-3.5" /> Record it</>}
              </Button>
              <Button variant="secondary" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              {needsReason && !reason.trim() && (
                <span className="text-[11px] text-txt-light flex items-center gap-1">
                  <AlertTriangle className="w-3 h-3" />
                  a breakdown needs a reason
                </span>
              )}
            </div>
          </td>
        </tr>
      )}
    </>
  );
}
