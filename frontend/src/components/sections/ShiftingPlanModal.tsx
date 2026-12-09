"use client";
/**
 * Upload the mine's day-wise shifting plan for a month.
 *
 * FOUR STEPS, AND THE THIRD IS THE POINT. Month → file → check → submit.
 * Nothing is stored until the third step has been looked at: the server reads
 * the workbook, says what it found and what confirming would replace, and only
 * then is there a Submit button. A re-upload REPLACES the month, so somebody
 * about to overwrite thirty days of plan should first see how many of them
 * move and by how much.
 *
 * NO FILE IS KEPT, on the server or here. The workbook is posted, read and
 * forgotten; what is stored is ninety numbers. Choosing a different file
 * discards the preview rather than merging with it, so the figures on screen
 * always belong to the file named above them. The file is posted twice — once
 * to preview, once to submit — because holding a parse between two requests
 * would mean trusting that the file behind the confirmation is the file that
 * was previewed.
 *
 * WHY THE MONTH IS CHOSEN BEFORE THE FILE, so a sheet of October uploaded into
 * November is an error rather than something to accommodate. The server checks
 * every date against the chosen month and refuses the lot, naming the rows.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Shuffle, X, Upload, FileSpreadsheet, CheckCircle2, AlertTriangle,
  ArrowLeft, Loader2, History, CalendarRange, Inbox,
} from "lucide-react";
import api from "@/lib/api";
import FormShell from "@/components/ui/FormShell";

const MONTHS = ["January", "February", "March", "April", "May", "June", "July",
  "August", "September", "October", "November", "December"];

type Code = "LG" | "TAILINGS" | "REHANDLING";
const ORDER: Code[] = ["LG", "TAILINGS", "REHANDLING"];
const LABEL: Record<Code, string> = {
  LG: "LG Shifting",
  TAILINGS: "Tailing Shifting",
  REHANDLING: "Rehandling (others)",
};

interface Preview {
  filename: string;
  header_row: number;
  days: number;
  totals: Record<Code, number>;
  skipped_total_rows: number;
  change: {
    month_entered: boolean;
    revision: number;
    added: number;
    changed: number;
    removed: number;
    unchanged: number;
    samples: { date: string; material: Code; label: string;
               old: number; new: number }[];
  };
}

/** One stored figure: shifting is kept long, a row per day PER MATERIAL. */
interface StoredRow {
  date: string;
  material: Code;
  label: string;
  qty_cum: number;
  revision: number;
  entry_id: string;
  entry_date: string | null;
  updated_id: string | null;
  updated_date: string | null;
}

interface StoredMonth {
  entered: boolean;
  revision: number;
  days: number;
  totals: Record<Code, number>;
  last_change: string | null;
  /* Already returned by GET /shifting/plan and, until now, never read: the
     screen reported "31 days stored" and showed none of them. */
  rows: StoredRow[];
}

/** One month in the on-record strip. */
interface MonthOnRecord {
  year: number;
  month: number;
  days: number;
  revision: number;
  entry_id: string;
  touched: string | null;
  totals: Record<Code, number>;
  total: number;
}

/** A day of the month with its three figures folded back together. */
interface DayRow {
  date: string;
  qty: Partial<Record<Code, number>>;
  total: number;
  revised: string | null;
  revisedBy: string | null;
}

const SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul",
  "Aug", "Sep", "Oct", "Nov", "Dec"];

/** The mine writes dates day-first, and so does the sheet it uploads. */
function dmy(iso: string): string {
  const [y, m, d] = iso.split("-");
  return `${d}-${m}-${y}`;
}

const n2 = (v: number | null | undefined) =>
  v == null ? "—" : v.toLocaleString("en-IN", { maximumFractionDigits: 2 });

function stamp(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("en-IN", {
    day: "numeric", month: "short", year: "numeric",
    hour: "2-digit", minute: "2-digit",
  });
}

export default function ShiftingPlanModal({
  open, onClose, onSaved, inline,
}: {
  open: boolean;
  /** True on its own screen under Daily Entry Hub: no backdrop, no
   *  click-to-dismiss, no close button. See FormShell. */
  inline?: boolean;
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}) {
  const now = new Date();
  const [year, setYear] = useState(now.getFullYear());
  const [month, setMonth] = useState(now.getMonth() + 1);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  /* A new month, or a new file, invalidates whatever was on screen: the
     preview belongs to one file read against one month and must never be
     submitted against another. */
  const reset = () => {
    setPreview(null); setProblems([]); setError(null); setDone(null);
  };
  useEffect(() => { reset(); setFile(null); }, [year, month, open]);

  /* NEITHER OF THESE APPLIES INLINE, and both would be bugs there.
     Escape means "put back what I was covering", and inline there is nothing
     covered -- it would silently throw away a half-typed form. And the scroll
     lock is held on document.body so the page BEHIND a dialog cannot move;
     inline that body is the page the form itself sits on, so a form taller
     than the window could not be scrolled to its own Submit button. */
  useEffect(() => {
    if (!open || inline) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, inline, onClose]);

  const stored = useQuery<StoredMonth>({
    queryKey: ["shifting", "plan", year, month],
    queryFn: async () =>
      (await api.get("/shifting/plan", { params: { year, month } })).data,
    enabled: open,
    staleTime: 10 * 1000,
  });

  /* EVERY MONTH THAT HAS ANYTHING, not just the one selected. The pickers
     above can name any month; they cannot say which ones hold a plan, so
     finding November meant selecting it and seeing. */
  const months = useQuery<{ months: MonthOnRecord[] }>({
    queryKey: ["shifting", "plan", "months"],
    queryFn: async () =>
      (await api.get("/shifting/plan/months", { params: { which: "plan" } })).data,
    enabled: open,
    staleTime: 30 * 1000,
  });
  const onRecord = months.data?.months ?? [];

  /* THREE ROWS A DAY FOLDED BACK INTO ONE.
     The table is stored long -- a row per day per material -- because that is
     what makes a material appear or vanish without a schema change. A person
     reading a month back wants the mine's own sheet: one line per day, three
     figures across. So the fold happens here and not in SQL, where naming the
     three materials would duplicate what ORDER already says.

     A MISSING MATERIAL STAYS MISSING. Absent from `qty`, rendered as a dash,
     never defaulted to zero -- "no figure was uploaded for tailings that day"
     and "the mine planned no tailings that day" are different statements, and
     a zero would collapse them. The day total adds only what is there. */
  const byDay = useMemo<DayRow[]>(() => {
    const map = new Map<string, DayRow>();
    for (const r of stored.data?.rows ?? []) {
      const e = map.get(r.date)
        ?? { date: r.date, qty: {}, total: 0, revised: null, revisedBy: null };
      e.qty[r.material] = r.qty_cum;
      e.total += r.qty_cum;
      if (r.updated_date && (!e.revised || r.updated_date > e.revised)) {
        e.revised = r.updated_date;
        e.revisedBy = r.updated_id;
      }
      map.set(r.date, e);
    }
    return [...map.values()].sort((a, b) => a.date.localeCompare(b.date));
  }, [stored.data?.rows]);

  function readProblems(e: unknown): boolean {
    const d = (e as { response?: { data?: { detail?: unknown } } })
      ?.response?.data?.detail;
    if (d && typeof d === "object" && "problems" in d) {
      setProblems((d as { problems: string[] }).problems);
      return true;
    }
    setError(typeof d === "string" ? d : "The sheet could not be read.");
    return false;
  }

  async function doPreview(f: File) {
    setBusy(true); reset();
    try {
      const fd = new FormData();
      fd.append("file", f);
      const r = await api.post("/shifting/plan/preview", fd,
        { params: { year, month } });
      setPreview(r.data);
    } catch (e) { readProblems(e); }
    finally { setBusy(false); }
  }

  async function submit() {
    if (!file) return;
    setBusy(true); setProblems([]); setError(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const r = await api.post("/shifting/plan", fd, { params: { year, month } });
      const d = r.data ?? {};
      setDone(
        d.revised
          ? `Revision ${d.revision} stored — ${d.changed} changed, ${d.added} added, ${d.removed} removed.`
          : `${MONTHS[month - 1]} ${year} stored — ${d.rows} figures.`);
      setPreview(null);
      setFile(null);
      if (fileRef.current) fileRef.current.value = "";
      await stored.refetch();
      await months.refetch();
      await onSaved();
    } catch (e) { readProblems(e); }
    finally { setBusy(false); }
  }

  if (!open) return null;

  const s = stored.data;

  return (
    <FormShell inline={inline} maxW="max-w-2xl" inlineMax="max-w-[900px]"
               label="Enter shifting plan" onClose={onClose}>
        {/* ── heading ──────────────────────────────────────────────────── */}
        <div className="px-4 py-3 border-b border-border-light flex items-center gap-2">
          <Shuffle size={15} className="text-accent" />
          <span className="font-condensed font-bold text-[13px] text-navy tracking-widest uppercase">
            Enter Shifting Plan
          </span>
          {!inline && (<button
            onClick={onClose}
            aria-label="Close"
            className="ml-auto p-1 rounded hover:bg-bg-section text-txt-muted hover:text-navy transition-colors"
          >
            <X size={16} />
          </button>)}
        </div>

        {/* ── 1 · the month ────────────────────────────────────────────── */}
        <div className="px-4 py-2.5 border-b border-border-light bg-bg-soft flex items-end gap-3 flex-wrap">
          <div>
            <label htmlFor="sp-month"
              className="block text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary mb-1">
              Month
            </label>
            <select id="sp-month" value={month}
              onChange={(e) => setMonth(Number(e.target.value))}
              className="border border-border rounded px-2 py-1.5 text-[12px] font-semibold text-navy bg-white">
              {MONTHS.map((n, i) => <option key={n} value={i + 1}>{n}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor="sp-year"
              className="block text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary mb-1">
              Year
            </label>
            <select id="sp-year" value={year}
              onChange={(e) => setYear(Number(e.target.value))}
              className="border border-border rounded px-2 py-1.5 text-[12px] font-semibold text-navy bg-white">
              {[now.getFullYear() - 1, now.getFullYear(), now.getFullYear() + 1]
                .map((y) => <option key={y} value={y}>{y}</option>)}
            </select>
          </div>
          <div className="ml-auto text-[11px] text-txt-muted text-right">
            {stored.isLoading ? "Loading…"
              : s?.entered
                ? <>
                    {s.days} days stored
                    {s.revision > 1 ? ` · revision ${s.revision}` : ""}
                    {s.last_change && (
                      <span className="block text-[10px]">
                        last changed {stamp(s.last_change)}
                      </span>
                    )}
                  </>
                : "No plan uploaded yet"}
          </div>
        </div>

        {/* A month that already has a plan says so BEFORE the file is chosen,
            because the upload replaces it rather than adding to it. */}
        {!stored.isLoading && s?.entered && !done && (
          <div className="px-4 py-2 bg-amber-50 border-b border-amber-200 flex items-start gap-2">
            <History size={13} className="text-amber-600 mt-0.5 shrink-0" />
            <p className="text-[11px] text-amber-900 leading-relaxed">
              <strong>{MONTHS[month - 1]} {year} already has a plan</strong> —
              LG {n2(s.totals?.LG)}, Tailings {n2(s.totals?.TAILINGS)},
              Rehandling {n2(s.totals?.REHANDLING)} CuM. Uploading replaces it.
              What it replaces is kept, and you will see what changes before
              anything is stored.
            </p>
          </div>
        )}

        {/* ── 2 · the file ─────────────────────────────────────────────── */}
        <div className="px-4 py-3">
          <label
            htmlFor="sp-file"
            className="flex items-center gap-3 px-3 py-3 rounded border border-dashed
                       border-border hover:border-navy hover:bg-bg-section/50
                       cursor-pointer transition-colors"
          >
            <Upload size={16} className="text-accent shrink-0" />
            <span className="text-[12px] text-txt-secondary">
              {file
                ? <span className="font-semibold text-navy">{file.name}</span>
                : <>Choose the plan workbook (.xlsx) — a row per day, with
                   columns for Date, LG Shifting, Tailings Shifting and Other
                   Rehandling</>}
            </span>
          </label>
          <input
            ref={fileRef}
            id="sp-file"
            type="file"
            accept=".xlsx,.xlsm"
            className="sr-only"
            onChange={(e) => {
              const f = e.target.files?.[0] ?? null;
              setFile(f);
              if (f) void doPreview(f);
              else reset();
            }}
          />

          {busy && !preview && (
            <p className="mt-3 text-[11px] text-txt-muted">
              <Loader2 size={12} className="animate-spin inline mr-1.5" />
              Reading the sheet…
            </p>
          )}

          {/* ── 3 · what it found, and what it would change ───────────── */}
          {preview && (
            <div className="mt-3 space-y-3">
              <div className="rounded border border-border-light bg-bg-section/40 px-3 py-2.5">
                <p className="text-[11px] font-semibold text-navy flex items-center gap-1.5">
                  <FileSpreadsheet size={12} className="text-accent" />
                  {preview.days} days read, header on row {preview.header_row}
                  {preview.skipped_total_rows > 0 && (
                    <span className="text-txt-muted font-normal">
                      · {preview.skipped_total_rows} total row skipped
                    </span>
                  )}
                </p>
                <table className="w-full mt-2 text-[11px] font-mono">
                  <tbody>
                    {ORDER.map((c) => (
                      <tr key={c}>
                        <td className="py-0.5 text-txt-secondary">{LABEL[c]}</td>
                        <td className="py-0.5 text-right font-bold text-navy">
                          {n2(preview.totals?.[c])} CuM
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="rounded border border-border-light px-3 py-2.5">
                <p className="text-[11px] font-semibold text-navy mb-1">
                  {preview.change.month_entered
                    ? `This would be revision ${preview.change.revision + 1}`
                    : "This would be the first plan for the month"}
                </p>
                <p className="text-[11px] text-txt-secondary">
                  {preview.change.added} added · {preview.change.changed} changed ·{" "}
                  {preview.change.removed} removed · {preview.change.unchanged} unchanged
                </p>
                {preview.change.samples.length > 0 && (
                  <ul className="mt-1.5 space-y-0.5">
                    {preview.change.samples.map((x, i) => (
                      <li key={i} className="text-[11px] font-mono text-txt-secondary">
                        <span className="text-txt-muted">{x.date}</span>{" "}
                        <span className="font-bold text-navy">{x.label}</span>{" "}
                        <span className="line-through text-txt-muted">{n2(x.old)}</span>
                        {" → "}<strong>{n2(x.new)}</strong>
                      </li>
                    ))}
                    {preview.change.changed > preview.change.samples.length && (
                      <li className="text-[10px] text-txt-muted">
                        …and {preview.change.changed - preview.change.samples.length} more
                      </li>
                    )}
                  </ul>
                )}
              </div>
            </div>
          )}

          {problems.length > 0 && (
            <div className="mt-3 rounded border border-danger/30 bg-danger/5 px-3 py-2">
              <p className="text-[11px] font-bold text-danger mb-1 flex items-center gap-1.5">
                <AlertTriangle size={12} />
                That sheet could not be read as a shifting plan.
              </p>
              <ul className="list-disc pl-4 space-y-0.5">
                {problems.map((p) => (
                  <li key={p} className="text-[11px] text-danger">{p}</li>
                ))}
              </ul>
            </div>
          )}
          {error && <p className="mt-3 text-[11px] text-danger">{error}</p>}
          {done && (
            <p className="mt-3 text-[11px] text-success font-semibold inline-flex items-center gap-1.5">
              <CheckCircle2 size={13} /> {done}
            </p>
          )}

          {/* ── what is already stored ──────────────────────────
              The screen could write a month and never show one back. It said
              "31 days stored" and the ninety-three figures behind that count
              were in the same response, unrendered: the only way to read a
              stored plan was to reopen the spreadsheet it came from, which is
              the document this form exists to replace. */}
          {!preview && (
            <div className="mt-5 pt-4 border-t border-border-light">
              <div className="flex items-center gap-2 mb-2.5 flex-wrap">
                <CalendarRange size={14} className="text-accent" />
                <span className="font-condensed font-bold text-[11px] text-navy tracking-widest uppercase">
                  Plan on record
                </span>
                {months.isLoading && (
                  <Loader2 size={12} className="animate-spin text-txt-muted" />
                )}
                {onRecord.length > 0 && (
                  <span className="text-[10px] text-txt-muted">
                    {onRecord.length} month(s) stored · pick one to read it back
                  </span>
                )}
              </div>

              {/* Selecting a month drives the SAME pickers the upload uses, so
                  what you are reading and what you would replace can never
                  disagree. */}
              {onRecord.length > 0 && (
                <div className="flex flex-wrap gap-1.5 mb-3">
                  {onRecord.map((m) => {
                    const on = m.year === year && m.month === month;
                    return (
                      <button
                        key={`${m.year}-${m.month}`}
                        onClick={() => { setYear(m.year); setMonth(m.month); }}
                        aria-pressed={on}
                        title={ORDER.map((c) => `${LABEL[c]} ${n2(m.totals?.[c])}`)
                          .join(" · ") + " CuM"}
                        className={`px-2.5 py-1 rounded border text-[11px] font-semibold transition-colors ${
                          on
                            ? "border-navy bg-navy text-white"
                            : "border-border bg-white text-txt-secondary hover:border-navy hover:text-navy"
                        }`}
                      >
                        {SHORT[m.month - 1]} {m.year}
                        <span className={`ml-1.5 font-mono tabular-nums font-normal ${
                          on ? "text-white/70" : "text-txt-muted"
                        }`}>
                          {m.days}d{m.revision > 1 ? ` r${m.revision}` : ""}
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}

              {stored.isLoading ? (
                <div className="flex items-center gap-2 px-3 py-6 text-[12px] text-txt-muted
                                rounded border border-border-light bg-bg-soft">
                  <Loader2 size={14} className="animate-spin" />
                  Reading the stored {MONTHS[month - 1]} {year} plan…
                </div>
              ) : s?.entered && byDay.length > 0 ? (
                <>
                  <div className="max-h-80 overflow-y-auto rounded border border-border-light">
                    <table className="w-full text-[11px]">
                      <thead className="sticky top-0 bg-bg-section z-10">
                        <tr>
                          <th className="px-2.5 py-1.5 text-left text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary">Date</th>
                          {ORDER.map((c) => (
                            <th key={c}
                                className="px-2.5 py-1.5 text-right text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary whitespace-nowrap">
                              {LABEL[c]}
                            </th>
                          ))}
                          <th className="px-2.5 py-1.5 text-right text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary">Total</th>
                          <th className="px-2.5 py-1.5 text-right text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary">Revised</th>
                        </tr>
                      </thead>
                      <tbody>
                        {byDay.map((d) => (
                          <tr key={d.date} className="border-t border-border-light">
                            <td className="px-2.5 py-1 font-mono tabular-nums text-txt-secondary whitespace-nowrap">
                              {dmy(d.date)}
                            </td>
                            {ORDER.map((c) => (
                              <td key={c}
                                  className="px-2.5 py-1 text-right font-mono tabular-nums text-txt-secondary">
                                {d.qty[c] == null
                                  ? <span className="text-txt-muted">{"\u2014"}</span>
                                  : n2(d.qty[c])}
                              </td>
                            ))}
                            <td className="px-2.5 py-1 text-right font-mono tabular-nums font-bold text-navy">
                              {n2(d.total)}
                            </td>
                            {/* Per day, not per month. _apply only stamps a
                                figure that actually moved, so this column is
                                the revision trail -- which days changed --
                                not one timestamp repeated thirty-one times. */}
                            <td className="px-2.5 py-1 text-right text-[10px] text-txt-muted whitespace-nowrap">
                              {d.revised
                                ? `${d.revisedBy ?? ""} ${d.revised.slice(0, 10)}`.trim()
                                : "\u2014"}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                      {/* FOOTED FROM THE ROWS ABOVE, not from read_plan's own
                          `totals`. Those are rounded to 3 decimals while
                          qty_cum is numeric(14,4), so adding the three of them
                          gives 22,409.002 for December where the days give
                          22,409.001. Both are defensible; only one of them is
                          the sum of what is on the screen, and that is the
                          figure a person checks with a calculator. */}
                      <tfoot className="sticky bottom-0 bg-bg-section">
                        <tr className="border-t-2 border-border">
                          <td className="px-2.5 py-1.5 font-condensed font-bold text-[10px] uppercase tracking-widest text-navy whitespace-nowrap">
                            Total {SHORT[month - 1]} {year}
                          </td>
                          {ORDER.map((c) => (
                            <td key={c}
                                className="px-2.5 py-1.5 text-right font-mono tabular-nums font-bold text-navy">
                              {n2(byDay.reduce((t, d) => t + (d.qty[c] ?? 0), 0))}
                            </td>
                          ))}
                          <td className="px-2.5 py-1.5 text-right font-mono tabular-nums font-extrabold text-navy">
                            {n2(byDay.reduce((t, d) => t + d.total, 0))}
                          </td>
                          <td className="px-2.5 py-1.5 text-right text-[10px] text-txt-muted">
                            {byDay.length}d
                          </td>
                        </tr>
                      </tfoot>
                    </table>
                  </div>
                  <p className="mt-1.5 text-[10px] text-txt-muted">
                    All figures in CuM
                    {s.revision > 1 ? ` · revision ${s.revision}` : ""}
                    {s.last_change ? ` · last changed ${stamp(s.last_change)}` : ""}
                  </p>
                </>
              ) : (
                /* NAMES THE MONTH AND SAYS WHAT TO DO. A bare empty grid reads
                   as a failure; it is simply a month nobody has uploaded yet,
                   and the months that DO have one are one click away above. */
                <div className="rounded border border-border-light bg-bg-soft px-3 py-6 text-center">
                  <Inbox size={22} className="mx-auto text-txt-muted mb-1.5" />
                  <p className="text-[12px] font-semibold text-txt-secondary">
                    No plan stored for {MONTHS[month - 1]} {year}
                  </p>
                  <p className="text-[11px] text-txt-muted mt-0.5">
                    {onRecord.length > 0
                      ? "Choose this month's workbook above, or pick a month on record."
                      : "Nothing has been uploaded yet. Choose a workbook above to start."}
                  </p>
                </div>
              )}
            </div>
          )}
        </div>

        {/* ── 4 · footer ───────────────────────────────────────────────── */}
        <div className="px-4 py-3 border-t border-border-light bg-bg-soft flex items-center gap-2">
          {preview && (
            <button
              onClick={() => { setFile(null); reset();
                               if (fileRef.current) fileRef.current.value = ""; }}
              className="inline-flex items-center gap-1 px-3 py-1.5 rounded border border-border
                         text-[12px] font-semibold text-txt-secondary hover:bg-bg-section transition-colors"
            >
              <ArrowLeft size={12} /> Choose another file
            </button>
          )}
          <div className="ml-auto flex items-center gap-2">
            <button
              onClick={onClose}
              className="px-3 py-1.5 rounded border border-border text-[12px] font-semibold text-txt-secondary hover:bg-bg-section transition-colors"
            >
              {inline ? "Cancel" : "Close"}
            </button>
            <button
              onClick={submit}
              disabled={busy || !preview}
              className="px-4 py-1.5 rounded bg-navy text-white text-[12px] font-semibold disabled:opacity-40 disabled:cursor-not-allowed hover:bg-navy/90 transition-colors inline-flex items-center gap-1.5"
            >
              {busy && <Loader2 size={12} className="animate-spin" />}
              {s?.entered ? "Replace the month" : "Submit"}
            </button>
          </div>
        </div>
    </FormShell>
  );
}
