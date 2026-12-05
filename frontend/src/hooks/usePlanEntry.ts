"use client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import api from "@/lib/api";

export type PlanKind = "despatch" | "cobp" | "excavation";

export interface PlanColumn {
  name: string;
  heading: string;
  /** The block the mine's own sheet calls this column -- Balasore, Sukinda,
   *  Feed. The grid bands the header by it rather than running every column
   *  flat, which is what made the first version unreadable. */
  group: string;
  kind: "text" | "number";
}

export interface PlanRow {
  [column: string]: unknown;
  /** Read-only figures the database computes. Shown, never sent. */
  computed?: Record<string, string | number | null>;
}

export interface PlanMonth {
  kind: PlanKind;
  label: string;
  month: string;
  from: string;
  to: string;
  key_columns: string[];
  /** What to call each key column on screen. 'loc id' meant nothing. */
  key_headings: { name: string; heading: string }[];
  columns: PlanColumn[];
  generated: string[];
  generated_group: string;
  count: number;
  rows: PlanRow[];
  /** What the month adds up to, per column, computed by the database over
   *  the same rows the grid is showing -- including the generated ones. The
   *  mine checks a filed month against the total on its own sheet, and this
   *  is that total without a round trip through Excel. */
  totals: Record<string, number | null>;
  days_in_month: number;
  days_filed: number;
  /** Days of the month with no row at all, as ISO dates. */
  days_missing: string[];
  may_edit: boolean;
  may_delete: boolean;
}

/** One thing wrong with one row.
 *
 *  `level` is the whole point. An ERROR mirrors a CHECK constraint on the
 *  table and will be refused by the save; a WARNING is probably a typo but is
 *  sometimes just true -- HG+MG+LG equals Ore on 4,142 of 4,151 filed rows,
 *  and the other nine are real. The screen marks them differently and only
 *  errors block File.
 */
export interface PlanProblem {
  row: number | null;
  level: "error" | "warning";
  column: string | null;
  message: string;
}

export interface PlanCheck {
  rows_checked: number;
  rows_ok: number;
  errors: number;
  warnings: number;
  problems: PlanProblem[];
  may_file: boolean;
}

export interface PlanUpload extends PlanCheck {
  filename: string;
  sheet: string;
  header_row: number;
  columns_missing: string[];
  rows: Record<string, unknown>[];
  rows_read: number;
}

export interface PlanHistoryEntry {
  plan_date: string;
  action: string;
  field: string | null;
  old_value: string | null;
  new_value: string | null;
  revision: number;
  entry_id: string;
  entry_date: string;
}

/**
 * One month of one plan, and the means to file it.
 *
 * THE SHAPE COMES FROM THE SERVER, not from here. Which columns a plan has,
 * which of them a person may type and which the database computes are all
 * read from the response, so a column added to the table appears on the
 * screen without a second list here to keep in step. The COB plan is the
 * reason: five of its sixteen figures became generated in migration 127, and
 * a hard-coded list here would still be asking for them.
 */
export function usePlanEntry(kind: PlanKind, month: string) {
  const qc = useQueryClient();

  const q = useQuery<PlanMonth>({
    queryKey: ["plan-entry", kind, month],
    queryFn: async () =>
      (await api.get(`/plan-entry/${kind}`, { params: { month } })).data,
    enabled: Boolean(month),
    staleTime: 30_000,
  });

  const history = useQuery<{ entries: PlanHistoryEntry[]; count: number }>({
    queryKey: ["plan-entry", kind, month, "history"],
    queryFn: async () =>
      (await api.get(`/plan-entry/${kind}/history`, { params: { month } })).data,
    enabled: Boolean(month),
    staleTime: 30_000,
  });

  /** Save only the rows that changed. See the note in PlanEntrySection. */
  const save = useMutation({
    mutationFn: async (rows: Record<string, unknown>[]) =>
      (await api.put(`/plan-entry/${kind}`, { month, rows })).data,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["plan-entry", kind, month] });
      // Every screen that reads a plan is now out of date.
      void qc.invalidateQueries({ queryKey: ["executive-summary"] });
      void qc.invalidateQueries({ queryKey: ["despatch"] });
      void qc.invalidateQueries({ queryKey: ["oee"] });
    },
  });

  const removeDay = useMutation({
    mutationFn: async (onDate: string) =>
      (await api.delete(`/plan-entry/${kind}`, { params: { on_date: onDate } })).data,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["plan-entry", kind, month] });
      void qc.invalidateQueries({ queryKey: ["executive-summary"] });
    },
  });

  /** The save path's own verdict, without saving.
   *
   *  It calls the SAME preparation the save uses, server-side, rather than
   *  reimplementing the rules in the browser. A second copy of "what makes a
   *  row valid" in TypeScript is a copy that drifts, and the drift is only
   *  discovered when a row the screen called good is refused on File.
   */
  const check = useMutation<PlanCheck, unknown, Record<string, unknown>[]>({
    mutationFn: async (rows) =>
      (await api.post(`/plan-entry/${kind}/check`, { month, rows })).data,
  });

  /** Read a workbook and return what is in it. Writes nothing.
   *
   *  Parsing and filing are two steps on purpose: an upload that saved on
   *  arrival would make "let me see what is in this file" irreversible.
   */
  const upload = useMutation<PlanUpload, unknown, File>({
    mutationFn: async (file) => {
      const form = new FormData();
      form.append("month", month);
      form.append("file", file);
      return (
        await api.post(`/plan-entry/${kind}/upload`, form, {
          headers: { "Content-Type": "multipart/form-data" },
        })
      ).data;
    },
  });

  /** The month as an empty workbook, downloaded.
   *
   *  Fetched through `api` rather than pointed at with a plain <a href>, so
   *  it carries the session cookie and an expired session gives an error
   *  instead of silently saving the sign-in page as an .xlsx.
   */
  const downloadTemplate = async () => {
    const res = await api.get(`/plan-entry/${kind}/template`, {
      params: { month },
      responseType: "blob",
    });
    const url = URL.createObjectURL(res.data as Blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${kind}-plan-${month}.xlsx`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  return { ...q, history, save, removeDay, check, upload, downloadTemplate };
}
