"use client";
import { useEffect } from "react";
import AppSidebar              from "./AppSidebar";
import CommandPalette          from "./CommandPalette";
import SectionTabBar           from "./SectionTabBar";
import HotoTabBar              from "./HotoTabBar";
import PlanTabBar              from "./PlanTabBar";
import EntryTabBar             from "./EntryTabBar";
import { isHotoPage }          from "./hotoNav";
import { isPlanPage }          from "./planNav";
import { isEntryPage }         from "./entryNav";
import IntelligenceTabBar      from "./IntelligenceTabBar";
import FuelManagementSection   from "@/components/sections/FuelManagementSection";
import ElectricVehiclesSection from "@/components/sections/ElectricVehiclesSection";
import CostingSection from "@/components/sections/CostingSection";
import OEESection              from "@/components/sections/OEESection";
import LCMPageSection from "@/components/sections/LCMPageSection";
import IntelligenceSection     from "@/components/sections/IntelligenceSection";
import AmiraAccountingTable    from "@/components/tables/AmiraAccountingTable";
import MoistureLossSection     from "@/components/sections/MoistureLossSection";
import SixSigmaSection         from "@/components/sections/SixSigmaSection";
import HourlyMisSection        from "@/components/sections/HourlyMisSection";
import ExecutiveSummarySection from "@/components/sections/ExecutiveSummarySection";
import EquipmentAvailabilitySection from "@/components/sections/EquipmentAvailabilitySection";
import MineHubSection          from "@/components/sections/MineHubSection";
import ManpowerSection         from "@/components/sections/ManpowerSection";
import OperationsSection       from "@/components/sections/OperationsSection";
import WorkforceSection        from "@/components/sections/WorkforceSection";
import MarketSection           from "@/components/sections/MarketSection";
import OrganisationSection     from "@/components/sections/OrganisationSection";
import WeighbridgeSection      from "@/components/sections/WeighbridgeSection";
import WeighbridgeSapSection   from "@/components/sections/WeighbridgeSapSection";
import GateSection             from "@/components/sections/GateSection";
import WeatherForecastPage     from "@/components/sections/WeatherForecastPage";
import CapacitySection         from "@/components/sections/CapacitySection";
import PMPlanSection           from "@/components/sections/PMPlanSection";
import PrPoSection             from "@/components/sections/PrPoSection";
import HotoChecklistsSection  from "@/components/sections/HotoChecklistsSection";
import HotoRegisterSection    from "@/components/sections/HotoRegisterSection";
import PlanEntrySection       from "@/components/sections/PlanEntrySection";
import LocationMasterSection from "@/components/sections/LocationMasterSection";
import HotoDefectsSection     from "@/components/sections/HotoDefectsSection";
import HotoBoardSection       from "@/components/sections/HotoBoardSection";
import HotoDevicesSection     from "@/components/sections/HotoDevicesSection";
import HotoStickersSection    from "@/components/sections/HotoStickersSection";
import HotoAppSection         from "@/components/sections/HotoAppSection";
import AccessControlSection    from "@/components/sections/AccessControlSection";
import UsageSection            from "@/components/sections/UsageSection";
import { useAppPage }          from "@/contexts/useAppPage";
import { useSidebar }          from "@/contexts/useSidebar";
import { useAuth }             from "@/contexts/useAuth";
import DailyCheckIn            from "@/components/checkin/DailyCheckIn";
import { canOpen, openablePages } from "@/contexts/pageAccess";
import DataHealthSection from "@/components/sections/DataHealthSection";
import EntryHubSection   from "@/components/sections/EntryHubSection";

export default function MainLayout({ children }: { children: React.ReactNode }) {
  const { page }      = useAppPage();
  const { collapsed, mobileOpen, closeMobile } = useSidebar();
  const user          = useAuth((s) => s.user);

  /* The rail's width is decided in CSS (--side-w in globals.css) so that the
     phone breakpoint can override it; this only publishes which of the two
     desk widths is current. An ATTRIBUTE, not an inline custom property --
     an inline one on <html> would outrank the media query and put the 200px
     rail back on the phone, which is the bug this replaced. */
  useEffect(() => {
    const el = document.documentElement;
    if (collapsed) el.setAttribute("data-side", "collapsed");
    else           el.removeAttribute("data-side");
  }, [collapsed]);

  /* A drawer that stays open over the page you just navigated to is a drawer
     in the way. On a desk this does nothing: the rail is not a drawer there,
     and mobileOpen is already false. */
  useEffect(() => { closeMobile(); }, [page, closeMobile]);

  // The last line of the same rule the sidebar and the guard use. The guard
  // moves people off a page they cannot open, but it cannot move somebody who
  // has nowhere to go — and rendering the section anyway is what produced a
  // dashboard full of 403s. Say it plainly instead.
  const mayOpen  = canOpen(user, page);
  const anywhere = openablePages(user).length > 0;
  const isMis    = page === "mis" && mayOpen;
  // Intelligence carries its own section bar, so it needs the same
  // 115px offset the MIS page uses rather than the plain header height.
  const isIntel  = page === "intelligence" && mayOpen;
  /* Every handover screen carries the same strip, so moving between them is
     one click rather than a trip back out to the rail. */
  const isHoto   = isHotoPage(page) && mayOpen;
  const isPlan   = isPlanPage(page) && mayOpen;
  /* Every entry form carries the same strip, so moving between the ten is one
     click rather than a trip back out to the rail -- which matters more here
     than anywhere else, because somebody filing the morning's figures files
     several of them in a row. */
  const isEntry  = isEntryPage(page) && mayOpen;


  return (
    <>
      {/* The first thing Tab reaches, and invisible until it is.
          Twenty screens behind a sidebar means a keyboard user tabs through
          every nav row before reaching the page they are already on. */}
      <a href="#main"
         className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2
                    focus:z-[90] focus:px-3 focus:py-2 focus:rounded-lg
                    focus:bg-navy focus:text-white focus:text-[12px]">
        Skip to the page
      </a>

      {/* Ctrl-K from anywhere. Mounted here rather than inside a page so it
          survives changing screens, which is the whole point of it. */}
      <CommandPalette />

      <AppSidebar />
      {isMis && <SectionTabBar />}
      {isIntel && <IntelligenceTabBar />}
      {isHoto && <HotoTabBar />}
      {isPlan && <PlanTabBar />}
      {isEntry && <EntryTabBar />}

      <main
        id="main" tabIndex={-1}
        style={{ marginLeft: "var(--side-w)" }}
        className={`
          min-h-screen pb-8
          px-4 sm:px-6 xl:px-8
          transition-[margin-left,padding-top] duration-300 ease-in-out
          ${isMis || isIntel || isHoto || isPlan || isEntry ? "pt-[calc(var(--header-h)+44px)]" : "pt-[calc(var(--header-h)+5px)]"}
        `}
      >
        <div className="max-w-[1920px] mx-auto">
          {!mayOpen ? (
            <div className="py-20 max-w-xl mx-auto text-center">
              <h2 className="font-condensed font-extrabold text-[22px] text-navy">
                {anywhere ? "Not your page" : "No access yet"}
              </h2>
              <p className="mt-2 text-[13px] text-txt-muted leading-relaxed">
                {anywhere
                  ? "You do not have access to this screen. Pick one from the menu on the left."
                  : "Your account is signed in but has not been given access to any "
                    + "screen yet. An Access Manager grants it under Access Control — "
                    + "until then there is nothing here to show you."}
              </p>
              <p className="mt-4 text-[12px] text-txt-light">
                Signed in as {user?.name ?? user?.emp_id}
                {user?.roles?.length
                  ? ` · ${user.roles.map((r) => r.name).join(", ")}`
                  : " · no role"}
              </p>
            </div>
          ) : (
            <>
          {page === "mis"              && children}
          {page === "oee"              && <OEESection />}
          {page === "lcm"              && <LCMPageSection />}
          {page === "intelligence"     && <IntelligenceSection />}
          {page === "amira"            && <AmiraAccountingTable />}
          {page === "moisture-loss"    && <MoistureLossSection />}
          {page === "six-sigma"        && <SixSigmaSection />}
          {page === "hourly-mis"       && <HourlyMisSection />}
          {page === "executive-summary" && <ExecutiveSummarySection />}
          {page === "equipment-availability" && <EquipmentAvailabilitySection />}
          {page === "fuel-management"  && <FuelManagementSection />}
          {page === "ev-tracking"      && <ElectricVehiclesSection />}
          {page === "product-costing"  && <CostingSection />}
          {page === "access-control"   && <AccessControlSection />}
          {page === "minehub"          && <MineHubSection />}
          {page === "manpower"         && <ManpowerSection />}
          {page === "operations"       && <OperationsSection />}
          {page === "workforce"        && <WorkforceSection />}
          {page === "market"           && <MarketSection />}
          {page === "organisation"     && <OrganisationSection />}
          {page === "gate"             && <GateSection />}
          {page === "weighbridge"      && <WeighbridgeSection />}
          {page === "weighbridge-sap"  && <WeighbridgeSapSection />}
          {page === "weather"          && <WeatherForecastPage />}
          {page === "capacity"         && <CapacitySection />}
          {page === "pm-plan"          && <PMPlanSection />}
          {page === "pr-po"            && <PrPoSection />}
          {page === "hoto-checklists" && <HotoChecklistsSection />}
          {page === "hoto-register"   && <HotoRegisterSection />}
          {page === "plan-despatch"   && <PlanEntrySection kind="despatch" />}
          {page === "plan-cobp"       && <PlanEntrySection kind="cobp" />}
          {page === "plan-excavation" && <PlanEntrySection kind="excavation" />}
          {page === "plan-faces"      && <LocationMasterSection />}
          {page === "hoto-defects"    && <HotoDefectsSection />}
          {page === "hoto-board"      && <HotoBoardSection />}
          {page === "hoto-devices"    && <HotoDevicesSection />}
          {page === "hoto-stickers"   && <HotoStickersSection />}
          {page === "hoto-app"        && <HotoAppSection />}
          {page === "usage"            && <UsageSection />}
          {page === "data-health"      && <DataHealthSection />}
          {/* One component for all ten: they differ only in which dialog is
              mounted and what a save invalidates, and ten near-identical
              branches here is ten places to forget one. */}
          {isEntryPage(page)           && <EntryHubSection form={page} />}
            </>
          )}
        </div>
      </main>
      {/* Asked once a day, at the first sign-in. Mounted here rather than per
          page so it does not reappear as somebody moves around. */}
      <DailyCheckIn />
    </>
  );
}
