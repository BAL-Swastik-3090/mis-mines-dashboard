/* What narrows the pre-deployment list — in one place, deliberately.
 *
 * It lived twice: once in the memo that built the table rows, once in the
 * memo that counted the filter chips above them. They agreed until the label
 * filter was added to the second and not the first, and then clicking a label
 * lit the row, changed every count, and left the table below showing the
 * whole fleet — a filter that looked applied and was not.
 *
 * Pulled out here so there is one answer to "is this machine in the list",
 * and so it can be run against a real sheet without a browser.
 */

/** Not label codes: the machines wearing none, and the total row. */
export const UNLABELLED = "__none__";
export const LABEL_TOTAL = "__total__";

export interface FilterableMachine {
  fleet_code: string;
  asset_ref: string | null;
  type_name: string | null;
  reason: string;
  declaration: string;
  carried_over: boolean;
  disagrees: boolean;
  labels?: { code: string }[] | null;
}

export interface Narrowing {
  only: "all" | "down" | "todo" | "clash";
  cls: string | null;
  lbl: string | null;
  find: string;
}

/** Is this machine wearing the label being looked at? */
export function wearsLabel(m: FilterableMachine, lbl: string | null): boolean {
  if (!lbl) return true;
  const worn = m.labels ?? [];
  // Unlabelled selects the machines wearing NOTHING — the one selection that
  // cannot be written as a label code.
  return lbl === UNLABELLED
    ? worn.length === 0
    : worn.some((t) => t.code === lbl);
}

/** Is this machine in the class being looked at? */
export function inClass(m: FilterableMachine, cls: string | null): boolean {
  return !cls || (m.type_name || "Unclassified") === cls;
}

/** Everything at once — what both the table and the counts ask. */
export function matches(m: FilterableMachine, n: Narrowing): boolean {
  if (n.only === "down" && m.declaration === "READY") return false;
  // "Not looked at yet" — carried over from a previous day and nobody has
  // confirmed it today. This is the list somebody actually works through.
  if (n.only === "todo" && !m.carried_over) return false;
  if (n.only === "clash" && !m.disagrees) return false;
  if (!inClass(m, n.cls)) return false;
  if (!wearsLabel(m, n.lbl)) return false;
  const q = n.find.trim().toLowerCase();
  if (!q) return true;
  return [m.fleet_code, m.asset_ref, m.type_name, m.reason]
    .some((v) => (v ?? "").toLowerCase().includes(q));
}
