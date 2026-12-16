/* What narrows the Equipment Availability board — in one place.
 *
 * The Pre-deployment screen learned this the hard way: its list was filtered
 * in the memo that built the rows and counted again in the memo that built
 * the chip counts, and when a filter was added to one and not the other it
 * lit up, changed every count, and left the table showing the whole fleet.
 *
 * So the board narrows in two named steps and nothing else may filter:
 *   inScope  — category, label, faulted system, search box
 *   atStatus — the Ready / Not working / Long B/D / Hired chips
 * The chips count inside the scope, which is what makes the number on a chip
 * equal the number of rows pressing it produces.
 */

export const UNLABELLED = "__none__";
export const LABEL_TOTAL = "__total__";

export interface FilterableMachine {
  fleet_code: string;
  nickname?: string | null;
  asset_ref: string | null;
  type_name: string | null;
  reason: string;
  vendor: string | null;
  declaration: string;
  hired: boolean;
  is_tipper: boolean;
  labels?: { code: string }[] | null;
}

export type Only = "all" | "ready" | "down" | "long" | "hired";

export interface Scope {
  cls: string | null;
  lbl: string | null;
  /** Fleet codes the chosen fault system covers; null when none is chosen. */
  inSystem: Set<string> | null;
  find: string;
}

/** Down means the machine cannot work this shift. RESTRICTED is not down —
 *  a limit on how a machine may be used is not a reason it cannot run, and
 *  the fleet board has always counted it that way. */
export function isDown(declaration: string): boolean {
  return declaration === "RUNNING_BD"
      || declaration === "LONG_BD"
      || declaration === "MAINTENANCE";
}

export function inScope(m: FilterableMachine, s: Scope): boolean {
  if (s.cls && (m.type_name || "Unclassified") !== s.cls) return false;
  if (s.lbl) {
    const worn = m.labels ?? [];
    // Unlabelled selects the machines wearing nothing — the one selection
    // that cannot be written as a label code.
    const hit = s.lbl === UNLABELLED
      ? worn.length === 0
      : worn.some((t) => t.code === s.lbl);
    if (!hit) return false;
  }
  if (s.inSystem && !s.inSystem.has(m.fleet_code)) return false;
  const q = s.find.trim().toLowerCase();
  if (!q) return true;
  return [m.fleet_code, m.nickname, m.asset_ref, m.type_name, m.reason, m.vendor]
    .some((v) => (v ?? "").toLowerCase().includes(q));
}

export function atStatus(m: FilterableMachine, only: Only): boolean {
  if (only === "ready") return !isDown(m.declaration);
  if (only === "down") return isDown(m.declaration);
  if (only === "long") return m.declaration === "LONG_BD";
  if (only === "hired") return m.hired;
  return true;
}

/** How many of a pool each status chip would show. */
export function countOf(ms: FilterableMachine[], only: Only): number {
  return ms.filter((m) => atStatus(m, only)).length;
}


/* ── which fleet a machine belongs to ───────────────────────────────────
 *
 * This MIRRORS `_band` in backend/app/services/equipment_availability.py, and
 * it has to stay a mirror: the rings are counted on the server and the tables
 * are filtered here, so the day the two rules disagree is the day a ring says
 * eight and the table under it lists nine. A test in the scratchpad checks
 * this function against the server's own group totals for exactly that
 * reason -- don't change one side alone.
 */
export type Band = "Tipper" | "Excavator" | "Equipment";

export function bandOf(m: FilterableMachine): Band {
  if (m.is_tipper) return "Tipper";
  if ((m.type_name ?? "").trim().toLowerCase().startsWith("excavator")) {
    return "Excavator";
  }
  return "Equipment";
}

/** The six lists, in the order the mine reads them: owned beside hired. */
export const BANDS: { key: string; band: Band; hired: boolean; label: string }[] = [
  { key: "ot", band: "Tipper",    hired: false, label: "Owned Tippers" },
  { key: "ht", band: "Tipper",    hired: true,  label: "Hired Tippers" },
  { key: "ox", band: "Excavator", hired: false, label: "Owned Excavators" },
  { key: "hx", band: "Excavator", hired: true,  label: "Hired Excavators" },
  { key: "oe", band: "Equipment", hired: false, label: "Owned Equipment" },
  { key: "he", band: "Equipment", hired: true,  label: "Hired Equipment" },
];

export function inBand(m: FilterableMachine, key: string): boolean {
  const b = BANDS.find((x) => x.key === key);
  return !!b && m.hired === b.hired && bandOf(m) === b.band;
}
