/** Small helpers shared by the Hourly Production MIS panels. */
import { COL } from "@/components/sixsigma/shared";
import type { ShiftCode } from "./types";

export const SHIFTS: ShiftCode[] = ["A", "B", "C"];

/** One colour per material category, in the order the server ranks them (most trips first). */
export const CAT_COLORS = [COL.steel, COL.gold, COL.teal, COL.violet, COL.rose, COL.accentL, COL.warning, COL.light];
export const catColor = (i: number) => CAT_COLORS[i % CAT_COLORS.length];

export const SHIFT_TINT: Record<ShiftCode, string> = { A: "#e8f0fb", B: "#eef6f2", C: "#f3eefa" };
export const SHIFT_COL: Record<ShiftCode, string> = { A: COL.accent, B: COL.warning, C: COL.teal };

export const n0 = (v: number | null | undefined) =>
  v == null ? "—" : Math.round(v).toLocaleString("en-IN");
export const n1 = (v: number | null | undefined) =>
  v == null ? "—" : (Math.round(v * 10) / 10).toFixed(1);
export const n2 = (v: number | null | undefined) => (v == null ? "—" : v.toFixed(2));
export const pct = (v: number | null | undefined) => (v == null ? "—" : `${Math.round(v * 100)}%`);

/** Rupees as the mine reads them: ₹ x.xx Cr above a crore, ₹ x.x L below. */
export function inr(v: number | null | undefined): string {
  if (v == null) return "—";
  if (Math.abs(v) >= 1e7) return `₹${(v / 1e7).toFixed(2)} Cr`;
  return `₹${(v / 1e5).toFixed(1)} L`;
}

export const dd = (iso: string) => {
  const d = new Date(iso + "T00:00:00");
  return d.toLocaleDateString("en-IN", { day: "2-digit", month: "short" });
};
export const dnum = (iso: string) => iso.slice(8, 10);

/** "Siba Mohanta" -> "Siba M." for tight cells. */
export const shortName = (n: string) => {
  const p = n.split(" ");
  return p.length > 1 ? `${p[0]} ${p[p.length - 1][0]}.` : n;
};

/** ₹ lakh as the LCM prints it: "₹5,019.77 L". */
export const lakh = (v: number | null | undefined) =>
  v == null ? "—" : `₹${v.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} L`;
