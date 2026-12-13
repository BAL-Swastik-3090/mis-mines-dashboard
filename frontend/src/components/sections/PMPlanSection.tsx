"use client";
/**
 * The month's preventive maintenance, for the mine and for COB.
 *
 * SAP already holds the task lists, the plan numbers and the completion
 * record. This screen answers the one thing SAP cannot: given everything that
 * falls due, which day should each service happen on so the mine can still
 * work? A machine in the workshop is a machine not digging, and SAP has no
 * view of that at all.
 *
 * TWO WAYS TO READ ONE MONTH. The calendar is the planner's view — what is
 * happening on the 14th. The grid is the engineer's — when is MY machine next
 * due. They are the same data from one request, because two requests for one
 * month would eventually disagree and the first person to notice would be
 * standing at a machine.
 *
 * EVERY PLACEMENT SAYS WHY. A schedule that cannot be argued with is a
 * schedule nobody trusts, so each service carries the date the cycle wanted
 * and the sentence explaining where it actually went.
 */
import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle, CalendarDays, CalendarX2, Check, ChevronLeft, ChevronRight,
  Download, Factory, Grid3x3, Hand, Loader2, Mountain, Plus, RefreshCw,
  Settings2, Trash2, Wrench, X,
} from "lucide-react";
import api from "@/lib/api";
import {
  Alert, Button, Card, CardHeader, Chip, EmptyRow, Field, PageHeader, StatBar,
  Tabs, Td, Th, inputClass, type Tone,
} from "@/components/minehub/ui";
import Dialog from "@/components/minehub/Dialog";

/* ── What the API sends back ─────────────────────────────────────────────── */
type Scope = "MINES" | "COB";
type EquipClass = "EXCAVATOR" | "TIPPER" | "PLANT" | "OTHER";

interface Slot {
  pm_slot_id: number;
  pm_plan_id: number;
  on_date: string;
  ideal_on: string | null;
  status: "PLANNED" | "DONE" | "SKIPPED";
  placed_by: "ENGINE" | "HAND";
  reason: string | null;
  is_clash: boolean;
  done_on: string | null;
  equipment_name: string;
  equipment_class: EquipClass;
  plan_text: string;
  work_centre: string | null;
  cycle_days: number;
  source: "SAP" | "LOCAL";
}
interface Day {
  date: string; dow: number; is_sunday: boolean;
  holiday: string | null; blackout: string | null; slots: Slot[];
}
interface GridRow {
  equipment_name: string; equipment_class: EquipClass; work_centre: string | null;
  days: Record<string, { pm_slot_id: number; plan_text: string;
                         status: string; is_clash: boolean;
                         placed_by: string; reason: string | null }[]>;
}
interface MonthView {
  scope: Scope; month: string; first: string; last: string;
  days: Day[]; grid: GridRow[];
  summary: {
    planned: number; done: number; skipped: number; clashes: number;
    by_hand: number; machines: number; blackouts: number; holidays: number;
  };
}
interface Plan {
  pm_plan_id: number; scope: Scope; equipment_name: string;
  equipment_class: EquipClass; sap_equipment_no: string | null;
  sap_maintenance_plan: string | null; plan_text: string;
  work_centre: string | null; cycle_days: number; duration_days: number;
  place_order: number; last_done_on: string | null;
  source: "SAP" | "LOCAL"; is_active: boolean; remarks: string | null;
}
interface Rule {
  pm_rule_id: number; scope: Scope; equipment_class: EquipClass | null;
  max_per_day: number; min_available: number | null;
  allow_sunday: boolean; allow_holiday: boolean; remarks: string | null;
}
interface Blackout {
  pm_blackout_id: number; scope: string; on_date: string;
  reason: string; created_by: string | null;
}

/* ── Colour carries the class, everywhere on the screen ──────────────────── */
const CLASS_TONE: Record<EquipClass, Tone> = {
  EXCAVATOR: "violet", TIPPER: "sky", PLANT: "teal", OTHER: "slate",
};
const CLASS_LABEL: Record<EquipClass, string> = {
  EXCAVATOR: "Excavators", TIPPER: "Tippers",
  PLANT: "Plant", OTHER: "Other equipment",
};
const CLASS_CELL: Record<EquipClass, string> = {
  EXCAVATOR: "bg-violet-bg text-violet",
  TIPPER:    "bg-sky-bg text-sky",
  PLANT:     "bg-teal-bg text-teal",
  OTHER:     "bg-slate-bg text-slate",
};
const DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

const thisMonth = () => new Date().toISOString().slice(0, 7);
const shiftMonth = (m: string, by: number) => {
  const [y, mo] = m.split("-").map(Number);
  const d = new Date(y, mo - 1 + by, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
};
const monthLabel = (m: string) =>
  new Date(`${m}-01T00:00:00`).toLocaleDateString("en-IN",
    { month: "long", year: "numeric" });
const dayNum = (iso: string) => Number(iso.slice(8, 10));
const niceDate = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN",
    { day: "numeric", month: "short", year: "numeric" });

export default function PMPlanSection() {
  const [scope, setScope] = useState<Scope>("MINES");
  const [month, setMonth] = useState(thisMonth);
  const [tab, setTab] = useState<"calendar" | "grid" | "plans" | "rules">("calendar");

  const [view, setView] = useState<MonthView | null>(null);
  const [plans, setPlans] = useState<Plan[]>([]);
  const [rules, setRules] = useState<Rule[]>([]);
  const [blackouts, setBlackouts] = useState<Blackout[]>([]);
  const [holidays, setHolidays] = useState<{ on_date: string; name: string }[]>([]);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [openDay, setOpenDay] = useState<string | null>(null);

  // 131 machines at the mine, most of them pumps and transformers. Showing all
  // of them by default buries the eight that decide whether ore moves, so the
  // fleet leads and the rest is a click away.
  const [shown, setShown] = useState<Set<EquipClass>>(
    () => new Set<EquipClass>(["EXCAVATOR", "TIPPER", "PLANT"]));

  const [addPlan, setAddPlan] = useState(false);
  const [addBlackout, setAddBlackout] = useState(false);

  const load = useCallback(async () => {
    setLoading(true); setErr(null);
    try {
      const [v, p, r, b] = await Promise.all([
        api.get<MonthView>("/pm/month", { params: { scope, month } }),
        api.get("/pm/plans", { params: { scope } }),
        api.get("/pm/rules", { params: { scope } }),
        api.get("/pm/blackouts", { params: { scope, month } }),
      ]);
      setView(v.data);
      setPlans(p.data.plans ?? []);
      setRules(r.data.rules ?? []);
      setBlackouts(b.data.blackouts ?? []);
      setHolidays(b.data.holidays ?? []);
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setErr(d ?? "The PM plan could not be read.");
    } finally { setLoading(false); }
  }, [scope, month]);

  useEffect(() => { void load(); }, [load]);

  // The mine's classes are not COB's, so the filter follows the scope rather
  // than carrying an empty "Tippers" chip across to the plant.
  useEffect(() => {
    setShown(scope === "COB"
      ? new Set<EquipClass>(["PLANT", "OTHER"])
      : new Set<EquipClass>(["EXCAVATOR", "TIPPER", "PLANT"]));
    setOpenDay(null);
  }, [scope]);

  const act = async (what: string, fn: () => Promise<string | null>) => {
    setBusy(what); setErr(null); setMsg(null);
    try {
      const note = await fn();
      if (note) setMsg(note);
      await load();
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setErr(d ?? "That did not work.");
    } finally { setBusy(null); }
  };

  const generate = () => act("generate", async () => {
    const { data } = await api.post("/pm/generate", { scope, month });
    const bits = [`${data.placed} service${data.placed === 1 ? "" : "s"} placed`];
    if (data.caught_up) bits.push(`${data.caught_up} of them overdue and caught up`);
    if (data.kept_by_hand) bits.push(`${data.kept_by_hand} left where you put them`);
    if (data.clashes) bits.push(`${data.clashes} could not be fitted anywhere`);
    return `${monthLabel(month)}: ${bits.join(", ")}.`;
  });

  const importSap = () => act("import", async () => {
    const { data } = await api.post("/pm/plans/import", { scope });
    return `SAP had ${data.found} plans: ${data.added} new, ${data.updated} refreshed`
      + (data.kept_local ? `, ${data.kept_local} of yours left alone` : "") + ".";
  });

  const visible = (c: EquipClass) => shown.has(c);
  const toggleClass = (c: EquipClass) => setShown((s) => {
    const n = new Set(s); n.has(c) ? n.delete(c) : n.add(c); return n;
  });

  const presentClasses = useMemo(() => {
    const s = new Set<EquipClass>();
    plans.forEach((p) => s.add(p.equipment_class));
    view?.grid.forEach((g) => s.add(g.equipment_class));
    return (["EXCAVATOR", "TIPPER", "PLANT", "OTHER"] as EquipClass[])
      .filter((c) => s.has(c));
  }, [plans, view]);

  const days = useMemo(
    () => (view?.days ?? []).map((d) => ({
      ...d, slots: d.slots.filter((s) => visible(s.equipment_class)),
    })),
    [view, shown]);               // eslint-disable-line react-hooks/exhaustive-deps

  const gridRows = useMemo(
    () => (view?.grid ?? []).filter((g) => visible(g.equipment_class)),
    [view, shown]);               // eslint-disable-line react-hooks/exhaustive-deps

  const dayKeys = useMemo(() => (view?.days ?? []).map((d) => d.date), [view]);
  const shownCount = days.reduce((n, d) => n + d.slots.length, 0);
  const detail = openDay ? days.find((d) => d.date === openDay) ?? null : null;

  const s = view?.summary;

  return (
    <div className="space-y-5">
      <PageHeader
        lead="PM" rest="Plan" icon={Wrench} tone="violet" tuck
        subtitle={
          "What SAP says is due, placed on the days the mine can actually spare. "
          + "Plans and their cycles come from SAP's own maintenance calls; the "
          + "hired fleet, which SAP does not cover at all, is entered here."}
        actions={
          <>
            <div className="flex rounded-lg overflow-hidden border border-border">
              {(["MINES", "COB"] as Scope[]).map((sc) => (
                <button key={sc} onClick={() => setScope(sc)}
                  className={`flex items-center gap-1.5 px-3.5 py-2 text-[12.5px] font-semibold
                              transition-colors
                              ${scope === sc ? "bg-navy text-white"
                                             : "bg-bg-base text-txt-muted hover:text-navy"}`}>
                  {sc === "MINES" ? <Mountain className="w-4 h-4" />
                                  : <Factory className="w-4 h-4" />}
                  {sc === "MINES" ? "Mine" : "COB"}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-1">
              <Button variant="ghost" size="sm" title="Previous month"
                onClick={() => setMonth((m) => shiftMonth(m, -1))}>
                <ChevronLeft className="w-4 h-4" />
              </Button>
              <input type="month" value={month} aria-label="Plan month"
                onChange={(e) => setMonth(e.target.value || thisMonth())}
                className={`${inputClass} w-[150px]`} />
              <Button variant="ghost" size="sm" title="Next month"
                onClick={() => setMonth((m) => shiftMonth(m, 1))}>
                <ChevronRight className="w-4 h-4" />
              </Button>
            </div>
            <Button variant="secondary" onClick={importSap} disabled={!!busy}>
              {busy === "import" ? <Loader2 className="w-4 h-4 animate-spin" />
                                 : <Download className="w-4 h-4" />}
              Import from SAP
            </Button>
            <Button variant="primary" onClick={generate} disabled={!!busy}>
              {busy === "generate" ? <Loader2 className="w-4 h-4 animate-spin" />
                                   : <RefreshCw className="w-4 h-4" />}
              Generate {monthLabel(month).split(" ")[0]}
            </Button>
          </>
        } />

      {err && <Alert tone="error">{err}</Alert>}
      {msg && <Alert tone="success">{msg}</Alert>}

      <StatBar items={[
        { label: "Services this month", value: s?.planned ?? "–", icon: CalendarDays,
          tone: "violet", hint: `${s?.machines ?? 0} machines` },
        { label: "Done", value: s?.done ?? "–", tone: "emerald", icon: Check,
          hint: s?.skipped ? `${s.skipped} skipped` : "marked off as they happen" },
        { label: "Could not be fitted", value: s?.clashes ?? "–",
          tone: s?.clashes ? "rose" : "slate", icon: AlertTriangle,
          hint: s?.clashes ? "the month is over-committed" : "every service has a day" },
        { label: "Moved by hand", value: s?.by_hand ?? "–", tone: "amber", icon: Hand,
          hint: "kept through a regenerate" },
        { label: "Closed days", value: (s?.blackouts ?? 0) + (s?.holidays ?? 0),
          tone: "slate", icon: CalendarX2,
          hint: `${s?.blackouts ?? 0} blocked, ${s?.holidays ?? 0} holidays` },
        { label: "Plans", value: plans.length, tone: "navy", icon: Wrench,
          hint: `${plans.filter((p) => p.source === "SAP").length} from SAP, `
              + `${plans.filter((p) => p.source === "LOCAL").length} yours` },
      ]} />

      <div className="flex flex-wrap items-center justify-between gap-3">
        <Tabs value={tab} onChange={setTab} tabs={[
          { id: "calendar", label: "Calendar", icon: CalendarDays, tone: "violet" },
          { id: "grid", label: "Machine by day", icon: Grid3x3, tone: "sky" },
          { id: "plans", label: `Plans (${plans.length})`, icon: Wrench, tone: "navy" },
          { id: "rules", label: "Rules & closed days", icon: Settings2, tone: "amber" },
        ]} />
        {(tab === "calendar" || tab === "grid") && presentClasses.length > 1 && (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[11.5px] text-txt-muted mr-1">Showing</span>
            {presentClasses.map((c) => (
              <button key={c} onClick={() => toggleClass(c)}
                className={`px-2.5 py-1 rounded-full text-[11px] font-semibold ring-1
                            transition-colors
                            ${visible(c) ? `${CLASS_CELL[c]} ring-transparent`
                                         : "bg-bg-base text-txt-light ring-border"}`}>
                {CLASS_LABEL[c]}
              </button>
            ))}
          </div>
        )}
      </div>

      {loading ? (
        <Card><div className="py-16 flex items-center justify-center gap-2 text-txt-muted">
          <Loader2 className="w-5 h-5 animate-spin" /> Reading the month…
        </div></Card>
      ) : !view ? null : tab === "calendar" ? (
        <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
          <Card>
            <CardHeader title={monthLabel(month)}
              subtitle={`${shownCount} service${shownCount === 1 ? "" : "s"} shown. `
                + "Click a day to see what is on it."} />
            <CalendarMonth days={days} first={view.first}
              onPick={(d) => setOpenDay((cur) => (cur === d ? null : d))}
              picked={openDay} />
          </Card>
          <DayDetail day={detail} busy={busy}
            onClose={() => setOpenDay(null)}
            onAct={act} />
        </div>
      ) : tab === "grid" ? (
        <Card>
          <CardHeader title="Every machine, every day"
            subtitle={`${gridRows.length} machine${gridRows.length === 1 ? "" : "s"} `
              + `with a service in ${monthLabel(month)}. A red cell could not be fitted `
              + "on the day its cycle asked for."} />
          <MachineGrid rows={gridRows} dayKeys={dayKeys} days={view.days} />
        </Card>
      ) : tab === "plans" ? (
        <PlansTable plans={plans} scope={scope} busy={busy} act={act}
          onAdd={() => setAddPlan(true)} shown={shown}
          presentClasses={presentClasses} toggleClass={toggleClass} />
      ) : (
        <RulesPanel rules={rules} blackouts={blackouts} holidays={holidays}
          month={month} busy={busy} act={act}
          onAddBlackout={() => setAddBlackout(true)} />
      )}

      {addPlan && (
        <AddPlanDialog scope={scope} onClose={() => setAddPlan(false)}
          onSaved={(note) => { setAddPlan(false); setMsg(note); void load(); }} />
      )}
      {addBlackout && (
        <AddBlackoutDialog scope={scope} month={month}
          onClose={() => setAddBlackout(false)}
          onSaved={(note) => { setAddBlackout(false); setMsg(note); void load(); }} />
      )}
    </div>
  );
}

/* ── The calendar ────────────────────────────────────────────────────────── */
function CalendarMonth({ days, first, onPick, picked }: {
  days: Day[]; first: string; picked: string | null;
  onPick: (d: string) => void;
}) {
  // Monday-first, which is how a shift roster reads. getDay() is Sunday-first,
  // so Sunday becomes 6 rather than 0 and the week does not start on a day off.
  const lead = (new Date(`${first}T00:00:00`).getDay() + 6) % 7;

  return (
    <div className="grid grid-cols-7 gap-1.5">
      {DOW.map((d) => (
        <div key={d} className={`text-[10.5px] font-bold uppercase tracking-wide
                                 text-center py-1
                                 ${d === "Sun" ? "text-sky" : "text-txt-light"}`}>{d}</div>
      ))}
      {Array.from({ length: lead }, (_, i) => <div key={`pad${i}`} />)}
      {days.map((d) => {
        const closed = d.blackout ?? d.holiday;
        const clash = d.slots.some((x) => x.is_clash);
        return (
          <button key={d.date} onClick={() => onPick(d.date)}
            className={`min-h-[116px] rounded-lg border p-1.5 text-left flex flex-col gap-1
                        transition-shadow hover:shadow-md
                        ${picked === d.date ? "ring-2 ring-navy border-navy" : "border-border-light"}
                        ${d.blackout ? "bg-rose-bg/40"
                          : d.holiday ? "bg-amber-bg/40"
                          : d.is_sunday ? "bg-sky-bg/30" : "bg-bg-base"}`}>
            <div className="flex items-center justify-between">
              <span className={`font-bold text-[13px]
                                ${d.is_sunday ? "text-sky" : "text-navy"}`}>
                {dayNum(d.date)}
              </span>
              {clash && <AlertTriangle className="w-3.5 h-3.5 text-rose" />}
            </div>
            {closed && (
              <div className={`text-[9.5px] font-semibold leading-tight truncate
                               ${d.blackout ? "text-rose" : "text-amber"}`}
                title={closed}>
                {d.blackout ? "✕ " : "★ "}{closed}
              </div>
            )}
            <div className="flex flex-col gap-0.5 overflow-hidden">
              {d.slots.slice(0, 4).map((x) => (
                <span key={x.pm_slot_id} title={`${x.equipment_name} — ${x.plan_text}`}
                  className={`text-[9.5px] font-semibold rounded px-1 py-[1px] truncate
                              ${x.status === "DONE"
                                ? "bg-emerald-bg text-emerald line-through"
                                : x.is_clash ? "bg-rose-bg text-rose"
                                : CLASS_CELL[x.equipment_class]}`}>
                  {x.equipment_name}
                </span>
              ))}
              {d.slots.length > 4 && (
                <span className="text-[9.5px] text-txt-light font-semibold px-1">
                  +{d.slots.length - 4} more
                </span>
              )}
            </div>
          </button>
        );
      })}
    </div>
  );
}

/* ── One day, in full ────────────────────────────────────────────────────── */
function DayDetail({ day, busy, onClose, onAct }: {
  day: Day | null; busy: string | null; onClose: () => void;
  onAct: (what: string, fn: () => Promise<string | null>) => Promise<void>;
}) {
  if (!day) {
    return (
      <Card className="h-fit xl:sticky xl:top-4">
        <CardHeader title="One day" subtitle="Pick a date on the calendar." />
        <p className="text-[12.5px] text-txt-muted">
          Each service shows the day its cycle asked for and the sentence
          explaining where it actually went.
        </p>
      </Card>
    );
  }
  const mark = (id: number, status: "DONE" | "PLANNED" | "SKIPPED") =>
    onAct(`slot${id}`, async () => {
      const { data } = await api.patch(`/pm/slots/${id}`, { status });
      return data.note ?? (status === "DONE" ? "Marked done." : "Updated.");
    });

  return (
    <Card className="h-fit xl:sticky xl:top-4">
      <CardHeader title={niceDate(day.date)}
        subtitle={`${day.slots.length} service${day.slots.length === 1 ? "" : "s"}`}
        actions={<Button variant="ghost" size="sm" onClick={onClose}>
          <X className="w-4 h-4" /></Button>} />
      {day.blackout && (
        <Alert tone="error">Nothing may be taken down: {day.blackout}</Alert>)}
      {day.holiday && !day.blackout && (
        <Alert tone="warning">Holiday — {day.holiday}</Alert>)}

      {day.slots.length === 0 ? (
        <p className="text-[12.5px] text-txt-muted mt-3">Nothing on this day.</p>
      ) : (
        <div className="space-y-2.5 mt-3 max-h-[60vh] overflow-y-auto pr-1">
          {day.slots.map((x) => (
            <div key={x.pm_slot_id}
              className="rounded-lg border border-border-light p-2.5 space-y-1.5">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="font-semibold text-[12.5px] text-navy truncate">
                    {x.equipment_name}
                  </div>
                  <div className="text-[11.5px] text-txt-muted truncate"
                    title={x.plan_text}>{x.plan_text}</div>
                </div>
                <Chip tone={CLASS_TONE[x.equipment_class]} dot={false}>
                  every {x.cycle_days}d
                </Chip>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {x.is_clash && <Chip tone="rose">could not be fitted</Chip>}
                {x.placed_by === "HAND" && <Chip tone="amber">moved by hand</Chip>}
                {x.status === "DONE" && <Chip tone="emerald">done</Chip>}
                {x.status === "SKIPPED" && <Chip tone="slate">skipped</Chip>}
                {x.source === "LOCAL" && <Chip tone="navy" dot={false}>not in SAP</Chip>}
                {x.work_centre && <Chip tone="slate" dot={false}>{x.work_centre}</Chip>}
              </div>
              {x.reason && (
                <p className="text-[11px] text-txt-muted leading-snug">{x.reason}</p>
              )}
              {x.ideal_on && x.ideal_on !== x.on_date && (
                <p className="text-[11px] text-amber">
                  Its cycle asked for {niceDate(x.ideal_on)}.
                </p>
              )}
              <div className="flex gap-1.5 pt-0.5">
                {x.status !== "DONE" ? (
                  <Button size="sm" variant="success" disabled={!!busy}
                    onClick={() => mark(x.pm_slot_id, "DONE")}>
                    <Check className="w-3.5 h-3.5" /> Done
                  </Button>
                ) : (
                  <Button size="sm" variant="ghost" disabled={!!busy}
                    onClick={() => mark(x.pm_slot_id, "PLANNED")}>
                    Undo
                  </Button>
                )}
                {x.status !== "SKIPPED" && (
                  <Button size="sm" variant="ghost" disabled={!!busy}
                    onClick={() => mark(x.pm_slot_id, "SKIPPED")}>
                    Skip
                  </Button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

/* ── The machine-by-day grid ─────────────────────────────────────────────── */
function MachineGrid({ rows, dayKeys, days }: {
  rows: GridRow[]; dayKeys: string[]; days: Day[];
}) {
  const closed = useMemo(() => {
    const m: Record<string, "black" | "hol" | "sun" | null> = {};
    days.forEach((d) => {
      m[d.date] = d.blackout ? "black" : d.holiday ? "hol"
        : d.is_sunday ? "sun" : null;
    });
    return m;
  }, [days]);

  if (!rows.length) {
    return <p className="text-[12.5px] text-txt-muted py-6 text-center">
      Nothing scheduled for the classes shown. Generate the month, or widen the
      filter above.
    </p>;
  }

  return (
    <div className="overflow-x-auto">
      <table className="text-[11px] border-collapse">
        <thead>
          <tr>
            <th className="sticky left-0 z-10 bg-bg-base text-left px-2 py-1.5
                           min-w-[190px] border-b border-border-light
                           text-[10.5px] font-bold uppercase tracking-wide text-txt-muted">
              Machine
            </th>
            {dayKeys.map((k) => (
              <th key={k}
                className={`px-0 py-1.5 w-[22px] border-b border-border-light
                            text-[10px] font-bold tabular-nums
                            ${closed[k] === "black" ? "bg-rose-bg text-rose"
                              : closed[k] === "hol" ? "bg-amber-bg text-amber"
                              : closed[k] === "sun" ? "bg-sky-bg text-sky"
                              : "text-txt-light"}`}>
                {dayNum(k)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.equipment_name} className="hover:bg-bg-section/50">
              <td className="sticky left-0 z-10 bg-bg-base px-2 py-1
                             border-b border-border-light">
                <div className="flex items-center gap-1.5 min-w-0">
                  <span className={`w-1.5 h-1.5 rounded-full shrink-0
                                    ${CLASS_CELL[r.equipment_class].split(" ")[0]
                                      .replace("bg-", "bg-")}`} />
                  <span className="font-semibold text-navy truncate"
                    title={r.equipment_name}>{r.equipment_name}</span>
                </div>
              </td>
              {dayKeys.map((k) => {
                const cell = r.days[k];
                if (!cell?.length) {
                  return <td key={k}
                    className={`border-b border-border-light h-[22px]
                                ${closed[k] === "black" ? "bg-rose-bg/40"
                                  : closed[k] === "hol" ? "bg-amber-bg/30"
                                  : closed[k] === "sun" ? "bg-sky-bg/25" : ""}`} />;
                }
                const bad = cell.some((c) => c.is_clash);
                const done = cell.every((c) => c.status === "DONE");
                const hand = cell.some((c) => c.placed_by === "HAND");
                return (
                  <td key={k} className="border-b border-border-light p-0 text-center"
                    title={cell.map((c) => `${c.plan_text}${c.reason ? ` — ${c.reason}` : ""}`)
                      .join("\n")}>
                    <span className={`inline-block w-[18px] h-[16px] rounded leading-[16px]
                                      text-[9px] font-bold text-white
                                      ${done ? "bg-emerald" : bad ? "bg-rose"
                                        : hand ? "bg-amber" : "bg-violet"}`}>
                      {done ? "✓" : cell.length > 1 ? cell.length : ""}
                    </span>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <div className="flex flex-wrap gap-3 mt-3 text-[11px] text-txt-muted">
        <Legend colour="bg-violet" text="Planned" />
        <Legend colour="bg-emerald" text="Done" />
        <Legend colour="bg-rose" text="Could not be fitted" />
        <Legend colour="bg-amber" text="Moved by hand" />
        <Legend colour="bg-sky-bg" text="Sunday" />
        <Legend colour="bg-amber-bg" text="Holiday" />
        <Legend colour="bg-rose-bg" text="Day closed" />
      </div>
    </div>
  );
}

function Legend({ colour, text }: { colour: string; text: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span className={`w-3 h-3 rounded ${colour}`} />{text}
    </span>
  );
}

/* ── The plans ───────────────────────────────────────────────────────────── */
function PlansTable({ plans, scope, busy, act, onAdd, shown, presentClasses,
                      toggleClass }: {
  plans: Plan[]; scope: Scope; busy: string | null; onAdd: () => void;
  shown: Set<EquipClass>; presentClasses: EquipClass[];
  toggleClass: (c: EquipClass) => void;
  act: (what: string, fn: () => Promise<string | null>) => Promise<void>;
}) {
  const rows = plans.filter((p) => shown.has(p.equipment_class));
  const retire = (p: Plan) => act(`plan${p.pm_plan_id}`, async () => {
    const { data } = await api.delete(`/pm/plans/${p.pm_plan_id}`);
    return data.note ?? "Removed.";
  });

  return (
    <Card>
      <CardHeader
        title={`${rows.length} maintenance plan${rows.length === 1 ? "" : "s"}`}
        subtitle={
          scope === "MINES"
            ? "Imported from SAP plant 1200. The hired fleet — SANY, TATA-490, "
              + "both TATA-350s, the 210 and every PRIMA — has no SAP plan at "
              + "all and has to be entered here."
            : "Imported from SAP plant 1210, work centres COBMECH, COBELECT "
              + "and COBINSTR."}
        actions={<Button variant="primary" size="sm" onClick={onAdd}>
          <Plus className="w-4 h-4" /> Add a plan</Button>} />

      {presentClasses.length > 1 && (
        <div className="flex flex-wrap items-center gap-1.5 mb-3">
          {presentClasses.map((c) => (
            <button key={c} onClick={() => toggleClass(c)}
              className={`px-2.5 py-1 rounded-full text-[11px] font-semibold ring-1
                          ${shown.has(c) ? `${CLASS_CELL[c]} ring-transparent`
                                         : "bg-bg-base text-txt-light ring-border"}`}>
              {CLASS_LABEL[c]} ({plans.filter((p) => p.equipment_class === c).length})
            </button>
          ))}
        </div>
      )}

      <div className="overflow-x-auto">
        <table className="w-full text-[12px]">
          <thead><tr>
            <Th>Machine</Th><Th>Service</Th><Th>Every</Th>
            <Th>Last done</Th><Th>Where it is from</Th><Th />
          </tr></thead>
          <tbody>
            {rows.length === 0 && (
              <EmptyRow colSpan={6}>
                No plans for the classes shown. Import from SAP, or add one.
              </EmptyRow>
            )}
            {rows.map((p) => (
              <tr key={p.pm_plan_id} className="hover:bg-bg-section/50">
                <Td>
                  <div className="flex items-center gap-2">
                    <Chip tone={CLASS_TONE[p.equipment_class]} dot={false}>
                      {p.equipment_class.toLowerCase()}
                    </Chip>
                    <span className="font-semibold text-navy">{p.equipment_name}</span>
                  </div>
                </Td>
                <Td><span className="text-txt-secondary">{p.plan_text}</span></Td>
                <Td><span className="tabular-nums">{p.cycle_days} days</span></Td>
                <Td>{p.last_done_on
                  ? <span className="tabular-nums">{niceDate(p.last_done_on)}</span>
                  : <span className="text-txt-light">never recorded</span>}</Td>
                <Td>{p.source === "SAP"
                  ? <Chip tone="emerald" dot={false}
                      title={p.sap_maintenance_plan
                        ? `SAP plan ${p.sap_maintenance_plan}` : undefined}>
                      SAP{p.work_centre ? ` · ${p.work_centre}` : ""}
                    </Chip>
                  : <Chip tone="amber" dot={false}>entered here</Chip>}</Td>
                <Td>
                  <Button variant="danger" size="sm" disabled={!!busy}
                    onClick={() => retire(p)} title="Retire or remove">
                    <Trash2 className="w-3.5 h-3.5" />
                  </Button>
                </Td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

/* ── The rules, and the days nothing may be taken down ───────────────────── */
function RulesPanel({ rules, blackouts, holidays, month, busy, act, onAddBlackout }: {
  rules: Rule[]; blackouts: Blackout[]; month: string;
  holidays: { on_date: string; name: string }[];
  busy: string | null; onAddBlackout: () => void;
  act: (what: string, fn: () => Promise<string | null>) => Promise<void>;
}) {
  const save = (r: Rule, patch: Partial<Rule>) =>
    act(`rule${r.pm_rule_id}`, async () => {
      const { data } = await api.patch(`/pm/rules/${r.pm_rule_id}`, patch);
      return data.note ?? "Saved.";
    });

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader title="How much may be down at once"
          subtitle={"Set a little above what the work actually runs at, so a "
            + "backlog has somewhere to go and an over-committed month still "
            + "says so. Generate the month again after changing one."} />
        <div className="overflow-x-auto">
          <table className="w-full text-[12px]">
            <thead><tr>
              <Th>Class</Th><Th>Most per day</Th><Th>Keep available</Th>
              <Th>Sundays</Th><Th>Holidays</Th>
            </tr></thead>
            <tbody>
              {rules.map((r) => (
                <tr key={r.pm_rule_id} className="hover:bg-bg-section/50">
                  <Td>
                    <span className="font-semibold text-navy">
                      {r.equipment_class
                        ? CLASS_LABEL[r.equipment_class]
                        : "Everything else"}
                    </span>
                    {r.remarks && (
                      <div className="text-[11px] text-txt-muted mt-0.5 max-w-[34ch]">
                        {r.remarks}
                      </div>
                    )}
                  </Td>
                  <Td>
                    <input type="number" min={1} defaultValue={r.max_per_day}
                      disabled={!!busy}
                      onBlur={(e) => {
                        const v = Number(e.target.value);
                        if (v >= 1 && v !== r.max_per_day) void save(r, { max_per_day: v });
                      }}
                      className={`${inputClass} w-[72px] tabular-nums`} />
                  </Td>
                  <Td>
                    <input type="number" min={0} defaultValue={r.min_available ?? ""}
                      disabled={!!busy} placeholder="—"
                      onBlur={(e) => {
                        const raw = e.target.value.trim();
                        const v = raw === "" ? null : Number(raw);
                        if (v !== r.min_available) void save(r, { min_available: v });
                      }}
                      className={`${inputClass} w-[72px] tabular-nums`} />
                  </Td>
                  <Td>
                    <Toggle on={r.allow_sunday} disabled={!!busy}
                      onChange={(v) => void save(r, { allow_sunday: v })} />
                  </Td>
                  <Td>
                    <Toggle on={r.allow_holiday} disabled={!!busy}
                      onChange={(v) => void save(r, { allow_holiday: v })} />
                  </Td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <Card>
        <CardHeader title={`Closed days in ${monthLabel(month)}`}
          subtitle={"Blasting days above all — there is no blasting calendar on "
            + "the platform, so they are typed here. Holidays come from the "
            + "company's own list and are shown alongside."}
          actions={<Button variant="primary" size="sm" onClick={onAddBlackout}>
            <Plus className="w-4 h-4" /> Close a day</Button>} />
        <table className="w-full text-[12px]">
          <thead><tr><Th>Day</Th><Th>Why</Th><Th /></tr></thead>
          <tbody>
            {blackouts.length === 0 && holidays.length === 0 && (
              <EmptyRow colSpan={3}>
                Nothing closed this month — every day is open for maintenance.
              </EmptyRow>
            )}
            {blackouts.map((b) => (
              <tr key={b.pm_blackout_id} className="hover:bg-bg-section/50">
                <Td><span className="tabular-nums font-semibold text-navy">
                  {niceDate(b.on_date)}</span></Td>
                <Td><Chip tone="rose" dot={false}>{b.reason}</Chip></Td>
                <Td>
                  <Button variant="danger" size="sm" disabled={!!busy}
                    onClick={() => act(`bo${b.pm_blackout_id}`, async () => {
                      await api.delete(`/pm/blackouts/${b.pm_blackout_id}`);
                      return "Day reopened.";
                    })}>
                    <Trash2 className="w-3.5 h-3.5" />
                  </Button>
                </Td>
              </tr>
            ))}
            {holidays.map((h) => (
              <tr key={h.on_date} className="opacity-80">
                <Td><span className="tabular-nums">{niceDate(h.on_date)}</span></Td>
                <Td><Chip tone="amber" dot={false}>{h.name}</Chip></Td>
                <Td><span className="text-[11px] text-txt-light">holiday list</span></Td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
}

function Toggle({ on, disabled, onChange }: {
  on: boolean; disabled?: boolean; onChange: (v: boolean) => void;
}) {
  return (
    <button disabled={disabled} onClick={() => onChange(!on)}
      className={`px-2.5 py-1 rounded-full text-[11px] font-semibold ring-1 transition-colors
                  ${on ? "bg-emerald-bg text-emerald ring-emerald-ring"
                       : "bg-slate-bg text-slate ring-slate-ring"}`}>
      {on ? "allowed" : "not allowed"}
    </button>
  );
}

/* ── Adding a plan SAP does not hold ─────────────────────────────────────── */
function AddPlanDialog({ scope, onClose, onSaved }: {
  scope: Scope; onClose: () => void; onSaved: (note: string) => void;
}) {
  const [name, setName] = useState("");
  const [task, setTask] = useState("");
  const [cls, setCls] = useState<EquipClass>(scope === "COB" ? "PLANT" : "EXCAVATOR");
  const [cycle, setCycle] = useState("30");
  const [last, setLast] = useState("");
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const save = async () => {
    setSaving(true); setErr(null);
    try {
      await api.post("/pm/plans", {
        scope, equipment_name: name.trim(), plan_text: task.trim(),
        equipment_class: cls, cycle_days: Number(cycle),
        last_done_on: last || null,
      });
      onSaved(`${name.trim()} added — generate the month to place it.`);
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setErr(d ?? "That plan could not be saved.");
      setSaving(false);
    }
  };

  const ready = !!(name.trim() && task.trim()
    && Number(cycle) >= 1 && Number(cycle) <= 366);

  return (
    <Dialog open bare width={520} title="Add a maintenance plan"
      confirmLabel="Add plan" onConfirm={() => { if (ready) void save(); }}
      onCancel={onClose} busy={saving || !ready}>
      <div className="space-y-3">
        <Alert tone="info">
          For machines SAP does not cover. The hired fleet has no SAP
          maintenance plan: SANY, TATA-490, both TATA-350s, the 210 and every
          PRIMA. A plan entered here is yours, and importing from SAP will not
          overwrite it.
        </Alert>
        <Field label="Machine"
          hint="As the mine says it — the same name the shift log uses.">
          <input value={name} onChange={(e) => setName(e.target.value)}
            className={inputClass} placeholder="PRIMA - 5135" autoFocus />
        </Field>
        <Field label="Service" hint="What is actually done.">
          <input value={task} onChange={(e) => setTask(e.target.value)}
            className={inputClass} placeholder="Monthly PM — OEM schedule" />
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Kind of machine">
            <select value={cls} onChange={(e) => setCls(e.target.value as EquipClass)}
              className={inputClass}>
              {(["EXCAVATOR", "TIPPER", "PLANT", "OTHER"] as EquipClass[]).map((c) => (
                <option key={c} value={c}>{CLASS_LABEL[c]}</option>
              ))}
            </select>
          </Field>
          <Field label="Every (days)"
            hint="30 monthly, 14 fortnightly, 7 weekly.">
            <input type="number" min={1} max={366} value={cycle}
              onChange={(e) => setCycle(e.target.value)}
              className={`${inputClass} tabular-nums`} />
          </Field>
        </div>
        <Field label="Last done"
          hint="Optional. Without it the first service lands at the start of the month.">
          <input type="date" value={last} onChange={(e) => setLast(e.target.value)}
            className={inputClass} />
        </Field>
        {err && <Alert tone="error">{err}</Alert>}
      </div>
    </Dialog>
  );
}

/* ── Closing a day ───────────────────────────────────────────────────────── */
function AddBlackoutDialog({ scope, month, onClose, onSaved }: {
  scope: Scope; month: string; onClose: () => void;
  onSaved: (note: string) => void;
}) {
  const [on, setOn] = useState(`${month}-01`);
  const [reason, setReason] = useState("");
  const [forAll, setForAll] = useState(false);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const save = async () => {
    setSaving(true); setErr(null);
    try {
      await api.post("/pm/blackouts", {
        scope: forAll ? "ALL" : scope, on_date: on, reason: reason.trim(),
      });
      onSaved(`${niceDate(on)} closed — generate the month to move anything on it.`);
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setErr(d ?? "That day could not be closed.");
      setSaving(false);
    }
  };

  const ready = !!(reason.trim() && on);

  return (
    <Dialog open bare width={460} title="Close a day to maintenance"
      confirmLabel="Close the day" onConfirm={() => { if (ready) void save(); }}
      onCancel={onClose} busy={saving || !ready}>
      <div className="space-y-3">
        <Field label="Day">
          <input type="date" value={on} onChange={(e) => setOn(e.target.value)}
            className={inputClass} autoFocus />
        </Field>
        <Field label="Why"
          hint="This sentence is what the calendar will give as the reason for moving a service.">
          <input value={reason} onChange={(e) => setReason(e.target.value)}
            className={inputClass} placeholder="Blasting day" />
        </Field>
        <label className="flex items-center gap-2 text-[12.5px] text-txt-secondary">
          <input type="checkbox" checked={forAll}
            onChange={(e) => setForAll(e.target.checked)} />
          Close it for the mine and COB, not just {scope === "MINES" ? "the mine" : "COB"}
        </label>
        {err && <Alert tone="error">{err}</Alert>}
      </div>
    </Dialog>
  );
}
