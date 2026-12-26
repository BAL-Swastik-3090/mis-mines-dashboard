import { create } from "zustand";
import { persist } from "zustand/middleware";

// "access-control" (administration) and "minehub" (the operational platform) are
// separate screens, split by audience rather than merged for convenience. Neither
// is in the page-access matrix; each is gated on the permissions it needs.
// "manpower" is split out of "minehub" rather than living as a tab inside it:
// the people who keep the equipment register and the people who keep the
// workforce register are different people doing different work, and a section
// somebody has to enter through somebody else's screen is a section they stop
// visiting.
// "usage" is its own screen and not a tab inside Access Control: the two
// answer different questions. Access Control is "who may do what", changed
// about twice a month; Usage is "who actually did", read by whoever is asking
// whether the platform earns its keep.
// "weather" is its own screen rather than a strip on the MIS dashboard: it is
// consulted before a shift is planned, by people who are not otherwise reading
// production figures, and a full-height map cannot share a page with anything.
// "lcm" is its own screen rather than the bottom half of "oee". The two are
// calculated from the same window and the same excavation plan, but they are
// read by different people: OEE asks how the fleet performed, the LCM asks
// what the shortfall cost and who owns it. Reaching the second meant
// scrolling past four machine tables, and nobody could link to it.
//
// The seven hoto-* pages arrive with the tablet work. They are listed here
// and nowhere else is the list repeated -- pageAccess.ts keys off this type,
// so a page added here without a permission beside it fails to compile
// rather than appearing to everyone.
//
// The ten entry-* pages are the Daily Entry Hub. They are pages rather than
// tabs inside one page for the reason entryNav.ts gives: the access matrix is
// keyed on AppPage, so being pages is what lets canOpen decide per form for
// the rail, the strip and the route guard at once. Before them, each form was
// a dialog mounted inside whichever dashboard section held its figures, and
// opening one navigated you to that dashboard.
export type AppPage = "mis" | "executive-summary" | "equipment-availability" | "weather" | "fuel-management" | "ev-tracking" | "product-costing" | "oee" | "lcm" | "intelligence" | "amira" | "moisture-loss" | "six-sigma" | "hourly-mis" | "access-control" | "data-health" | "minehub" | "manpower" | "operations" | "workforce" | "market" | "organisation" | "weighbridge" | "weighbridge-sap" | "gate" | "capacity" | "pm-plan" | "usage" | "pr-po" | "hoto-checklists" | "hoto-register" | "hoto-defects" | "hoto-board" | "hoto-devices" | "hoto-stickers" | "hoto-app" | "plan-despatch" | "plan-cobp" | "plan-excavation" | "plan-faces" | "entry-prev-day" | "entry-stock" | "entry-reserve" | "entry-rom" | "entry-rom-stack" | "entry-desilting" | "entry-oee-master" | "entry-shifting-actual" | "entry-shifting-plan" | "entry-dewatering" | "entry-hourly" | "entry-dsr" | "entry-cob-analysis" | "entry-fecr-rate";

interface AppPageStore {
  page: AppPage;
  /** Where the user was before the current page.
   *
   *  Data Health is reached by a button in the header rather than by walking
   *  the sidebar, so somebody can land on it from any screen and then have to
   *  remember which one they were reading. A sidebar is not a way back: it
   *  tells you where you may go, not where you came from.
   *
   *  Null at the start of a session and after a reload, which the back control
   *  must handle rather than offering a return to a page nobody visited. */
  previousPage: AppPage | null;
  setPage: (p: AppPage) => void;
}

export const useAppPage = create<AppPageStore>()(
  persist(
    (set) => ({
      // The landing screen. A one-page management view of the whole mine comes
      // before the operational dashboard it summarises, which is what the mine
      // asked for. Persisted after that, so anyone who navigates away stays
      // where they left off — only a fresh sign-in resets to this.
      page: "executive-summary",
      previousPage: null,
      // Navigating to the page you are already on is not a move, and recording
      // it would make "back" point at itself.
      setPage: (page) => set((s) =>
        page === s.page ? s : { page, previousPage: s.page }),
    }),
    {
      name: "kaliapani-app-page",
      // ONLY `page` IS PERSISTED, deliberately. A "back" restored from a week
      // ago would send somebody to a screen they have no memory of opening,
      // and the stored shape stays exactly what it was before this field
      // existed.
      partialize: (s) => ({ page: s.page }),
    }
  )
);
