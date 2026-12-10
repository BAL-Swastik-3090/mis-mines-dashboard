/**
 * Carrying "which note" from the bell to the screen that holds it.
 *
 * ── WHY ──────────────────────────────────────────────────────────────────────
 * A bell that says "AMARENDRA asked for you on EX-1" and then drops the reader
 * on the Equipment Registry has told them something and made them go and find
 * it. With five notes on the platform that is mildly annoying. With fifty it is
 * the reason nobody clicks the bell twice.
 *
 * So the alert carries where it came from, and this carries it across the
 * navigation — Equipment 360 keeps its tab in local state and the dashboard has
 * no router, so there is nowhere else to put it.
 *
 * ── WHY IT IS TAKEN, NOT READ ────────────────────────────────────────────────
 * The same reason as useHotoFocus, which this deliberately mirrors rather than
 * inventing a second convention: `take()` returns the focus once and clears it.
 * A tab that arrived by a link is a statement about this journey, not a
 * preference. If it survived, somebody opening Equipment 360 next week would
 * land on a note they read once and have no idea why.
 */

import { create } from "zustand";
import { useAppPage, type AppPage } from "./useAppPage";

export interface EquipmentFocus {
  /** Which tab of Equipment 360 to open on arrival. */
  tab?: "equipment" | "notes" | "alerts" | "standards" | "activity";
  /** The thread to open, where the link points at one. Both parts are
   *  carried because a thread is addressed by what it is attached to, not
   *  by its own id. */
  entity_type?: string;
  entity_id?: number;
  /** The note within that thread, so a long thread opens at the right line
   *  rather than at the top. */
  comment_id?: number;
}

interface Store {
  pending: EquipmentFocus | null;
  /** Go to a screen with something to open when it gets there. */
  goTo: (page: AppPage, focus: EquipmentFocus) => void;
  /** Read it once, then forget it. */
  take: () => EquipmentFocus | null;
}

export const useEquipmentFocus = create<Store>()((set, get) => ({
  pending: null,
  goTo: (page, focus) => {
    set({ pending: focus });
    useAppPage.getState().setPage(page);
  },
  take: () => {
    const f = get().pending;
    if (f) set({ pending: null });
    return f;
  },
}));
