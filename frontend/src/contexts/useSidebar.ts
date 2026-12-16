import { create } from "zustand";
import { persist } from "zustand/middleware";

/* TWO DIFFERENT QUESTIONS, NOT ONE.
 *
 * `collapsed` is a DESK preference: the rail is still there, narrowed to its
 * icons to give a wide table more room. It is remembered between visits.
 *
 * `mobileOpen` is a PHONE state: below 768px the rail is a drawer that is
 * shut by default and slides over the page when asked for. It is deliberately
 * NOT remembered -- a drawer left open in last week's session should not be
 * covering the dashboard when somebody opens it on the way to the mine.
 *
 * Collapsing the rail on a phone is meaningless (a 56px icon strip over the
 * page helps nobody), so the drawer always opens at full width and `collapsed`
 * is ignored below the breakpoint -- see --side-w in globals.css. */
interface SidebarStore {
  collapsed: boolean;
  toggle: () => void;
  setCollapsed: (v: boolean) => void;

  mobileOpen: boolean;
  openMobile: () => void;
  closeMobile: () => void;
}

export const useSidebar = create<SidebarStore>()(
  persist(
    (set) => ({
      collapsed: false,
      toggle:       () => set((s) => ({ collapsed: !s.collapsed })),
      setCollapsed: (v) => set({ collapsed: v }),

      mobileOpen:  false,
      openMobile:  () => set({ mobileOpen: true }),
      closeMobile: () => set({ mobileOpen: false }),
    }),
    {
      name: "kaliapani-sidebar",
      /* Only the desk preference survives a reload. Without this the drawer
         state would be persisted too, for the reason in the note above. */
      partialize: (s) => ({ collapsed: s.collapsed }),
    }
  )
);
