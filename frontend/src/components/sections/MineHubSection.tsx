"use client";
/**
 * Equipment 360 — everything known about a machine, on one screen.
 *
 * Called MineHub Platform until the name stopped describing it. The screen
 * is the equipment register and what hangs off it — notes, alerts, activity
 * and the modules that read it — and "the platform" named the software
 * rather than the thing the software is about.
 *
 * Where the mine's own work lives: registering equipment, and the operational
 * modules built on top of it. Access administration is a separate screen —
 * that is an IT concern answered rarely, this is daily work.
 *
 * The primary action lives in the page header, not buried in a card, because on
 * the Equipment Registry the whole point of the screen is to add machines.
 */
import React, { useCallback, useEffect, useMemo, useState } from "react";
import { Boxes, Cpu, Activity, LayoutGrid, Plus, AlertTriangle, MessageSquare } from "lucide-react";
import { useAuth } from "@/contexts/useAuth";
import EquipmentPanel from "@/components/minehub/EquipmentPanel";
import ActivityPanel from "@/components/minehub/ActivityPanel";
import AlertsPanel from "@/components/minehub/AlertsPanel";
import { Button, Card, CardHeader, Chip, PageHeader, Tabs, type Tone } from "@/components/minehub/ui";
import api from "@/lib/api";
import NotesFeed from "@/components/comments/NotesFeed";

type TabId = "equipment" | "notes" | "alerts" | "activity" | "modules";

const TABS: { id: TabId; label: string; icon: React.ElementType; tone: Tone; hint: string }[] = [
  { id: "equipment", label: "Equipment Registry", icon: Cpu, tone: "sky",
    hint: "One identity per machine, across telematics, handover, weighbridge and RFID" },
{ id: "notes", label: "Notes", icon: MessageSquare, tone: "gold",
    hint: "What people have said about machines, crews and shifts — and what is still open" },
  { id: "alerts", label: "Alerts", icon: AlertTriangle, tone: "rose",
    hint: "Documents expiring and services falling due" },
  { id: "activity", label: "Activity", icon: Activity, tone: "violet",
    hint: "Everything recorded on the platform, as it happens" },
  { id: "modules", label: "Modules", icon: LayoutGrid, tone: "teal",
    hint: "What is built, and what comes next" },
];

const ROADMAP: { phase: string; status: "live" | "next" | "planned"; items: string[] }[] = [
  { phase: "Registry", status: "live",
    items: ["Equipment register", "System identity mapping", "Compliance & maintenance", "Activity log"] },
  { phase: "People", status: "live",
    items: ["Operator register", "Competency and machine understanding", "Licence and medical expiry"] },
  { phase: "Deployment", status: "planned",
    items: ["One handover replacing nine forms", "Shift deployment plan", "Attendance link"] },
  { phase: "Operations", status: "planned",
    items: ["Production from the weighbridge", "Utilisation and OEE", "Fuel reconciliation"] },
  { phase: "Planning", status: "planned",
    items: ["Work orders", "Plan versus actual", "Capacity gap and loss attribution"] },
];

const STATUS_TONE = { live: "emerald", next: "amber", planned: "slate" } as const;

export default function MineHubSection() {
  const can = useAuth((s) => s.can);
  const [tab, setTab] = useState<TabId>("equipment");
  const [addOpen, setAddOpen] = useState(false);
  // While the sheet is open, "Register machine" would start a second one over
  // the top of what is being filled in.
  const [formOpen, setFormOpen] = useState(false);
  const [alertCount, setAlertCount] = useState<number | null>(null);

  // Browsing the register is its own right (migration 038). Reading the
  // machine vocabulary — what an operator is assessed on — is not, and stays
  // with platform.registry.view where the operator form needs it.
  const mayBrowse = can("platform.registry.browse");
  const mayManage = can("platform.registry.manage");

  // Machines and people are different registers and different jobs. An
  // operator registrar keeps profiles, licences and assessments; they have no
  // business in the machine register, and showing it to them is how a screen
  // full of things you must not touch becomes a screen nobody reads carefully.
  //
  // So every tab states what it needs, and the strip only offers what this
  // person can actually open. Notes are deliberately open to anyone who can
  // open the page at all — a note is a sentence about work, not a record.
  const TAB_PERMISSION: Record<TabId, boolean> = {
    equipment: mayBrowse,
    notes: true,
    alerts: mayBrowse,        // the alerts are document expiry on machines
    activity: mayBrowse,
    modules: true,
  };
  const openTabs = useMemo(
    () => TABS.filter((t) => TAB_PERMISSION[t.id]),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [mayBrowse]);

  // Land on the first tab this person can open rather than always Equipment,
  // which for an operator registrar was a permission error as a welcome
  // screen.
  useEffect(() => {
    if (openTabs.length && !openTabs.some((t) => t.id === tab)) {
      setTab(openTabs[0].id);
    }
  }, [openTabs, tab]);

  const active = useMemo(() => TABS.find((t) => t.id === tab), [tab]);

  // THE BADGE COUNTS MACHINES THAT CANNOT GO OUT, not rows in a table. It used
  // to show every alert, which meant a tab reading 129 when the mine's real
  // problem was a few dozen machines -- most of those rows being the same
  // machine several times, documents on scrapped machines, and a backlog that
  // arrived already expired with September's import. A number nobody believes
  // is worse on a tab than no number at all, because the tab is the only part
  // of this screen most people ever see.
  const loadAlerts = useCallback(async () => {
    try {
      const r = await api.get("/minehub/alerts");
      const rows: { asset_id: number; blocks_operation?: boolean; origin?: string }[] =
        r.data ?? [];
      setAlertCount(new Set(
        rows.filter((a) => a.blocks_operation && a.origin === "CURRENT")
            .map((a) => a.asset_id),
      ).size);
    } catch { setAlertCount(null); }
  }, []);

  useEffect(() => { if (mayBrowse) void loadAlerts(); }, [mayBrowse, loadAlerts]);

  const tabsWithCount = openTabs.map((t) =>
    t.id === "alerts" && alertCount ? { ...t, label: `Alerts · ${alertCount}` } : t);

  // With the sheet open, the platform banner and the tab strip are a hundred
  // vertical pixels describing where you already are, pushing the fields that
  // are actually being filled in below the fold. The sheet carries its own
  // "Back to registry", so nothing is lost by standing them down.
  return (
    <div className={`py-6 space-y-5 ${formOpen ? "max-w-[1600px]" : "max-w-[1500px]"}`}>
      {!formOpen && <PageHeader
        lead="Equipment" rest="360" tone="gold" icon={Boxes}
        subtitle={active?.hint}
        actions={
          <>
            {tab === "equipment" && mayManage && !formOpen && (
              <Button variant="primary" size="lg" onClick={() => setAddOpen(true)}>
                <Plus className="w-4 h-4" /> Register machine
              </Button>
            )}
            {alertCount ? (
              <Button variant="secondary" size="lg" onClick={() => setTab("alerts")}>
                <AlertTriangle className="w-4 h-4 text-rose" />
                {alertCount} alert{alertCount === 1 ? "" : "s"}
              </Button>
            ) : null}
          </>
        }
      />}

      {!formOpen && openTabs.length > 0 && (
        <Tabs tabs={tabsWithCount} value={tab} onChange={(id) => setTab(id as TabId)} />
      )}

      {openTabs.length === 0 && (
        <Card><div className="px-5 py-12 text-center text-[13px] text-txt-muted">
          You do not have permission to open the equipment register. An Access
          Manager grants <code>platform.registry.browse</code>. People are on
          the Manpower screen, which <code>platform.operators.view</code> opens.
        </div></Card>
      )}

      {mayBrowse && tab === "equipment" && (
        <EquipmentPanel addOpen={addOpen} onAddOpenChange={setAddOpen}
          onFormOpenChange={setFormOpen} onChanged={loadAlerts} />
      )}
      {tab === "notes" && <NotesFeed />}
      {mayBrowse && tab === "alerts" && <AlertsPanel onChanged={loadAlerts} />}
      {mayBrowse && tab === "activity" && <ActivityPanel />}
      {tab === "modules" && (
        <Card tone="teal">
          <CardHeader title="Platform modules" icon={LayoutGrid} tone="teal"
            subtitle="Where the build actually stands. Each phase is usable on its own — nothing here exists only to enable the next." />
          <div className="divide-y divide-border-light">
            {ROADMAP.map((r) => (
              <div key={r.phase} className="flex flex-wrap items-center gap-4 px-5 py-4">
                <Chip tone={STATUS_TONE[r.status]}>{r.status}</Chip>
                <div className="min-w-0 flex-1">
                  <div className="font-semibold text-[13.5px] text-navy">{r.phase}</div>
                  <div className="text-[12px] text-txt-muted mt-0.5">{r.items.join(" · ")}</div>
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}
    </div>
  );
}
