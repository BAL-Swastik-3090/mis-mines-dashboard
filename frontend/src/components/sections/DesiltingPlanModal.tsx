"use client";
/**
 * Upload the mine's day-wise de-silting plan for a month.
 *
 * FOUR STEPS, AND THE THIRD IS THE POINT. Month → file → check → submit.
 * Nothing is stored until the third step has been looked at: the server parses
 * the workbook, says what it read and what confirming would replace, and only
 * then is there a Submit button. De-silting is the one activity that had no
 * target anywhere, so the first plan uploaded here becomes the figure every
 * achievement on the dashboard is measured against — worth a look before it
 * lands.
 *
 * NO FILE IS KEPT, ON THE SERVER OR HERE. The workbook is posted, parsed and
 * forgotten; what is stored is thirty-one numbers. Choosing a different file
 * discards the preview rather than merging with it, so the rows on screen are
 * always the rows in the file named above them.
 *
 * WHY THE MONTH IS CHOSEN BEFORE THE FILE. So a sheet of September uploaded
 * into October is an error rather than something to be accommodated. The
 * server checks every date against the chosen month and refuses the lot,
 * naming the rows — the alternative is a plan silently overwriting a month
 * nobody was looking at.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Droplets, X, Upload, FileSpreadsheet, CheckCircle2, AlertTriangle,
  ArrowLeft, Loader2, Trash2, CalendarRange, Inbox,
} from "lucide-react";
import api from "@/lib/api";
import { formatIndian } from "@/lib/utils";
import FormShell from "@/components/ui/FormShell";

type Row = { plan_date: string; plan_qty: number };

interface Preview {
  file_name: string;
  qty_heading: string;
  header_row: number;
  rows: Row[];
  total: number;
  sheet_total: number | null;
  warnings: string[];
  diff: {
    added: Row[];
    changed: { plan_date: string; was: number; now: number }[];
    removed: { plan_date: string; was: number }[];
    unchanged: number;
    had_rows: number;
    is_revision: boolean;
    total_was: number | null;
    total_now: number;
  };
}

interface StoredMonth {
  rows: {
    plan_date: string; plan_qty: number; entry_id: string;
    created_at: string | null;
    modified_by: string | null; modified_at: string | null;
  }[];
  total: number | null;
  has_plan: boolean;
}

/** One row of the months-on-record strip. */
interface MonthOnRecord {
  year: number;
  month: number;
  days: number;
  total: number;
  entry_id: string;
  touched: string | null;
}

const MONTHS = ["January", "February", "March", "April", "May", "June", "July",
  "August", "September", "October", "November", "December"];

const SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul",
  "Aug", "Sep", "Oct", "Nov", "Dec"];

const WEEKDAY = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

/** The mine writes dates day-first; the sheet it uploads does too. */
function dmy(iso: string): string {
  const [y, m, d] = iso.split("-");
  return `${d}-${m}-${y}`;
}

/** Built from the parts, never `new Date(iso)`.
 *  A bare ISO date is parsed as UTC midnight, and rendering that in a zone
 *  behind UTC names the day before. IST is ahead so it would read correctly
 *  here and wrong nowhere we run -- but the next person to reuse this helper
 *  should not have to know that. */
function weekday(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return WEEKDAY[new Date(y, m - 1, d).getDay()];
}

/** The month to offer first: the one the mine is working in. */
function currentYM(): { y: number; m: number } {
  const d = new Date();
  return { y: d.getFullYear(), m: d.getMonth() + 1 };
}

function dayLabel(iso: string): string {
  const [, , d] = iso.split("-");
  return d;
}

function Qty({ v, strong = false }: { v: number | null | undefined; strong?: boolean }) {
  if (v == null) return <span className="text-txt-light">—</span>;
  return (
    <span className={`font-mono tabular-nums ${strong ? "font-bold text-navy" : "text-txt-secondary"}`}>
      {formatIndian(Math.round(v * 100) / 100)}
    </span>
  );
}

export default function DesiltingPlanModal({
  open, onClose, onSaved, inline,
}: {
  open: boolean;
  /** True on its own screen under Daily Entry Hub: no backdrop, no
   *  click-to-dismiss, no close button. See FormShell. */
  inline?: boolean;
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}) {
  const now = currentYM();
  const [year, setYear] = useState(now.y);
  const [month, setMonth] = useState(now.m);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<{ stored: number; total: number } | null>(null);
  const [dragging, setDragging] = useState(false);
  const picker = useRef<HTMLInputElement | null>(null);

  const reset = useCallback(() => {
    setFile(null); setPreview(null); setProblems([]); setError(null);
    setDone(null); setBusy(false);
    if (picker.current) picker.current.value = "";
  }, []);

  useEffect(() => {
    if (!open) return;
    const ym = currentYM();
    setYear(ym.y); setMonth(ym.m);
    reset();
  }, [open, reset]);

  // CHANGING THE MONTH DISCARDS THE PREVIEW. It was computed against the old
  // month — its "removed" list is the old month's rows — and leaving it on
  // screen under a new heading would be a diff of the wrong thing.
  useEffect(() => { reset(); }, [year, month, reset]);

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
    queryKey: ["desilting-plan", year, month],
    queryFn: async () =>
      (await api.get("/desilting-plan", { params: { year, month } })).data,
    enabled: open,
    staleTime: 10 * 1000,
  });

  /* EVERY MONTH THAT HAS ANYTHING, not just the one selected.
     The pickers above can name any month; they cannot say which ones hold a
     plan. Without this, finding November means selecting it and seeing -- and
     by next year there are fifteen months to try. Refetched after a submit or
     a clear, because both change what is on record. */
  const months = useQuery<{ months: MonthOnRecord[] }>({
    queryKey: ["desilting-plan-months"],
    queryFn: async () => (await api.get("/desilting-plan/months")).data,
    enabled: open,
    staleTime: 30 * 1000,
  });

  const onRecord = months.data?.months ?? [];

  const entered = stored.data?.rows?.[0];
  const lastTouched = useMemo(() => {
    const rows = stored.data?.rows ?? [];
    const stamps = rows
      .map((r) => r.modified_at ?? r.created_at)
      .filter(Boolean) as string[];
    return stamps.length ? stamps.sort().at(-1)! : null;
  }, [stored.data]);

  /** Post the file for parsing. Writes nothing. */
  async function runPreview(f: File) {
    setBusy(true); setProblems([]); setError(null); setPreview(null);
    const body = new FormData();
    body.append("file", f);
    try {
      const { data } = await api.post<Preview>("/desilting-plan/preview", body, {
        params: { year, month },
      });
      setPreview(data);
    } catch (e) {
      const r = (e as { response?: { data?: { detail?: unknown } } }).response;
      const d = r?.data?.detail as { problems?: string[]; message?: string } | string | undefined;
      if (d && typeof d === "object" && Array.isArray(d.problems)) {
        setProblems(d.problems);
      } else {
        setError(typeof d === "string" ? d : "That file could not be read.");
      }
    } finally {
      setBusy(false);
    }
  }

  function take(f: File | null | undefined) {
    if (!f) return;
    setFile(f);
    void runPreview(f);
  }

  async function submit() {
    if (!file) return;
    setBusy(true); setError(null);
    const body = new FormData();
    body.append("file", file);
    try {
      const { data } = await api.post<{ stored: number; total: number }>(
        "/desilting-plan", body, { params: { year, month } });
      setDone({ stored: data.stored, total: data.total });
      await stored.refetch();
      await months.refetch();
      await onSaved();
    } catch (e) {
      const r = (e as { response?: { data?: { detail?: unknown } } }).response;
      const d = r?.data?.detail;
      setError(typeof d === "string" ? d : "The plan could not be saved.");
    } finally {
      setBusy(false);
    }
  }

  async function clearMonth() {
    setBusy(true); setError(null);
    try {
      await api.delete("/desilting-plan", { params: { year, month } });
      reset();
      await stored.refetch();
      await months.refetch();
      await onSaved();
    } catch {
      setError("That month could not be cleared.");
    } finally {
      setBusy(false);
    }
  }

  if (!open) return null;

  const monthName = `${MONTHS[month - 1]} ${year}`;
  const d = preview?.diff;
  const willRemove = (d?.removed.length ?? 0) > 0;

  return (
    <FormShell inline={inline} maxW="max-w-3xl" inlineMax="max-w-[1000px]"
               label="Enter de-silting plan" onClose={onClose}>
        {/* ── heading ──────────────────────────────────────────────────── */}
        <div className="px-4 py-3 border-b border-border-light flex items-center gap-2">
          <Droplets size={15} className="text-info" />
          <span className="font-condensed font-bold text-[13px] text-navy tracking-widest uppercase">
            De-Silting Plan
          </span>
          {!inline && (<button
            onClick={onClose}
            aria-label="Close"
            className="ml-auto p-1 rounded hover:bg-bg-section text-txt-muted hover:text-navy transition-colors"
          >
            <X size={16} />
          </button>)}
        </div>

        {/* ── step 1 · which month ─────────────────────────────────────── */}
        <div className="px-4 py-2.5 border-b border-border-light bg-bg-soft flex items-end gap-3 flex-wrap">
          <div>
            <label htmlFor="silt-month"
              className="block text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary mb-1">
              Month
            </label>
            <select
              id="silt-month"
              value={month}
              onChange={(e) => setMonth(Number(e.target.value))}
              className="border border-border rounded px-2 py-1.5 text-[12px] font-semibold text-navy bg-white"
            >
              {MONTHS.map((m, i) => (
                <option key={m} value={i + 1}>{m}</option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="silt-year"
              className="block text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary mb-1">
              Year
            </label>
            <select
              id="silt-year"
              value={year}
              onChange={(e) => setYear(Number(e.target.value))}
              className="border border-border rounded px-2 py-1.5 text-[12px] font-semibold text-navy bg-white"
            >
              {[now.y - 1, now.y, now.y + 1].map((y) => (
                <option key={y} value={y}>{y}</option>
              ))}
            </select>
          </div>

          {/* WHAT IS ALREADY THERE, said before the file is chosen, so nobody
              revises a month without knowing it was a revision. */}
          <div className="ml-auto text-right">
            {stored.isLoading ? (
              <span className="text-[11px] text-txt-light">checking…</span>
            ) : stored.data?.has_plan ? (
              <>
                <div className="text-[11px] text-txt-secondary">
                  <span className="font-bold text-navy">{stored.data.rows.length} day(s)</span>
                  {" already stored · "}
                  <span className="font-mono font-bold text-navy">
                    {formatIndian(Math.round((stored.data.total ?? 0) * 100) / 100)}
                  </span>
                  {" CuM"}
                </div>
                <div className="text-[10px] text-txt-light">
                  {entered?.entry_id ? `entered by ${entered.entry_id}` : ""}
                  {lastTouched ? ` · last changed ${lastTouched.slice(0, 10)}` : ""}
                </div>
              </>
            ) : (
              <span className="text-[11px] text-txt-light">no plan stored for {monthName}</span>
            )}
          </div>
        </div>

        {/* ── step 4 · stored ──────────────────────────────────────────── */}
        {done ? (
          <div className="px-4 py-8 text-center space-y-3">
            <CheckCircle2 size={34} className="mx-auto text-[#2e7d32]" />
            <div className="text-[14px] font-bold text-navy">
              {monthName} plan saved
            </div>
            <div className="text-[12px] text-txt-secondary">
              {done.stored} day(s), {formatIndian(Math.round(done.total * 100) / 100)} CuM.
              The dashboard now shows de-silting against this plan.
            </div>
            <div className="flex items-center justify-center gap-2 pt-2">
              <button onClick={reset}
                className="px-3 py-1.5 rounded border border-border text-[12px] font-semibold text-txt-secondary hover:text-navy">
                Upload another month
              </button>
              <button onClick={onClose}
                className="px-4 py-1.5 rounded bg-navy text-white text-[12px] font-bold hover:bg-navy/90">
                Done
              </button>
            </div>
          </div>
        ) : (
          <>
            {/* ── step 2 · the file ────────────────────────────────────── */}
            {!preview && (
              <div className="px-4 py-4">
                <div
                  onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
                  onDragLeave={() => setDragging(false)}
                  onDrop={(e) => {
                    e.preventDefault(); setDragging(false);
                    take(e.dataTransfer.files?.[0]);
                  }}
                  className={`rounded-lg border-2 border-dashed px-4 py-8 text-center transition-colors ${
                    dragging ? "border-accent bg-accent/5" : "border-border bg-bg-soft"
                  }`}
                >
                  {busy ? (
                    <div className="flex items-center justify-center gap-2 text-[12px] text-txt-secondary">
                      <Loader2 size={15} className="animate-spin" />
                      Reading the sheet…
                    </div>
                  ) : (
                    <>
                      <FileSpreadsheet size={28} className="mx-auto text-txt-light mb-2" />
                      <div className="text-[12px] text-txt-secondary mb-3">
                        Drop the {monthName} plan here, or
                      </div>
                      <button
                        onClick={() => picker.current?.click()}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-navy text-white text-[12px] font-bold hover:bg-navy/90"
                      >
                        <Upload size={13} /> Choose Excel file
                      </button>
                      <div className="text-[10px] text-txt-light mt-3">
                        Two columns — <span className="font-semibold">Date</span> and the
                        day&apos;s plan in CuM. The header need not be on the first row.
                      </div>
                    </>
                  )}
                  <input
                    ref={picker}
                    type="file"
                    accept=".xlsx,.xlsm"
                    className="hidden"
                    onChange={(e) => take(e.target.files?.[0])}
                  />
                </div>

                {/* EVERY FAULT AT ONCE, as a checklist against the sheet —
                    not the first one, which would mean one upload per typo. */}
                {problems.length > 0 && (
                  <div className="mt-3 rounded-lg border border-[#ef9a9a] bg-[#ffebee] px-3 py-2.5">
                    <div className="flex items-center gap-1.5 text-[12px] font-bold text-[#c62828] mb-1.5">
                      <AlertTriangle size={14} />
                      That sheet could not be read as a {monthName} plan
                    </div>
                    <ul className="space-y-0.5">
                      {problems.map((p) => (
                        <li key={p} className="text-[11px] text-[#c62828] font-mono">• {p}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {error && (
                  <div className="mt-3 text-[12px] text-[#c62828] font-semibold">{error}</div>
                )}

                {stored.data?.has_plan && (
                  <button
                    onClick={clearMonth}
                    disabled={busy}
                    className="mt-3 inline-flex items-center gap-1.5 text-[11px] font-semibold text-[#c62828] hover:underline disabled:opacity-50"
                  >
                    <Trash2 size={12} /> Remove the stored {monthName} plan
                  </button>
                )}

                {/* ── what is already stored ─────────────────────────
                    The screen could write a plan and never show one back. The
                    header said "31 day(s) already stored" and the thirty-one
                    days themselves were in the same response, unrendered: the
                    only way to read back what had been uploaded was to open
                    the spreadsheet it came from, which is the document this
                    exists to replace. */}
                <div className="mt-5 pt-4 border-t border-border-light">
                  <div className="flex items-center gap-2 mb-2.5 flex-wrap">
                    <CalendarRange size={14} className="text-info" />
                    <span className="font-condensed font-bold text-[11px] text-navy tracking-widest uppercase">
                      Plan on record
                    </span>
                    {months.isLoading && (
                      <Loader2 size={12} className="animate-spin text-txt-light" />
                    )}
                    {onRecord.length > 0 && (
                      <span className="text-[10px] text-txt-light">
                        {onRecord.length} month(s) stored · pick one to read it back
                      </span>
                    )}
                  </div>

                  {/* The months themselves, newest first. Selecting one drives
                      the SAME pickers the upload uses, so what you are looking
                      at and what you would replace can never disagree. */}
                  {onRecord.length > 0 && (
                    <div className="flex flex-wrap gap-1.5 mb-3">
                      {onRecord.map((m) => {
                        const on = m.year === year && m.month === month;
                        return (
                          <button
                            key={`${m.year}-${m.month}`}
                            onClick={() => { setYear(m.year); setMonth(m.month); }}
                            aria-pressed={on}
                            title={`${m.days} day(s), ${formatIndian(Math.round(m.total))} CuM`}
                            className={`px-2.5 py-1 rounded border text-[11px] font-semibold transition-colors ${
                              on
                                ? "border-navy bg-navy text-white"
                                : "border-border bg-white text-txt-secondary hover:border-navy hover:text-navy"
                            }`}
                          >
                            {SHORT[m.month - 1]} {m.year}
                            <span className={`ml-1.5 font-mono tabular-nums font-normal ${
                              on ? "text-white/70" : "text-txt-light"
                            }`}>
                              {m.days}d
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  )}

                  {/* The day-wise rows for whichever month is selected. */}
                  {stored.isLoading ? (
                    <div className="flex items-center gap-2 px-3 py-6 text-[12px] text-txt-light
                                    rounded border border-border-light bg-bg-soft">
                      <Loader2 size={14} className="animate-spin" />
                      Reading the stored {monthName} plan…
                    </div>
                  ) : stored.data?.has_plan ? (
                    <>
                      <div className="max-h-80 overflow-y-auto rounded border border-border-light">
                        <table className="w-full text-[12px]">
                          <thead className="sticky top-0 bg-bg-section z-10">
                            <tr>
                              <th className="px-3 py-1.5 text-left text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary">Date</th>
                              <th className="px-3 py-1.5 text-left text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary">Day</th>
                              <th className="px-3 py-1.5 text-right text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary">Plan (CuM)</th>
                              <th className="px-3 py-1.5 text-right text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary">Revised</th>
                            </tr>
                          </thead>
                          <tbody>
                            {stored.data.rows.map((r) => (
                              <tr key={r.plan_date} className="border-t border-border-light">
                                <td className="px-3 py-1.5 font-mono tabular-nums text-txt-secondary whitespace-nowrap">
                                  {dmy(r.plan_date)}
                                </td>
                                <td className="px-3 py-1.5 text-txt-light">
                                  {weekday(r.plan_date)}
                                </td>
                                <td className="px-3 py-1.5 text-right">
                                  <Qty v={r.plan_qty} strong />
                                </td>
                                {/* Per row, not per month. A month revised in
                                    part shows exactly WHICH days moved -- the
                                    service only stamps a row whose figure
                                    actually changed, so this column is the
                                    revision history, not a timestamp smeared
                                    across thirty-one identical rows. */}
                                <td className="px-3 py-1.5 text-right text-[10px] text-txt-light whitespace-nowrap">
                                  {r.modified_at
                                    ? `${r.modified_by ?? ""} ${r.modified_at.slice(0, 10)}`.trim()
                                    : "—"}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                          <tfoot className="sticky bottom-0 bg-bg-section">
                            <tr className="border-t-2 border-border">
                              <td colSpan={2}
                                  className="px-3 py-1.5 font-condensed font-bold text-[11px] uppercase tracking-widest text-navy">
                                Total {SHORT[month - 1]} {year}
                              </td>
                              <td className="px-3 py-1.5 text-right">
                                <Qty v={stored.data.total} strong />
                              </td>
                              <td className="px-3 py-1.5 text-right text-[10px] text-txt-light">
                                {stored.data.rows.length}d
                              </td>
                            </tr>
                          </tfoot>
                        </table>
                      </div>
                      <div className="mt-1.5 text-[10px] text-txt-light">
                        {entered?.entry_id ? `First entered by ${entered.entry_id}` : ""}
                        {entered?.created_at ? ` on ${entered.created_at.slice(0, 10)}` : ""}
                        {lastTouched ? ` · last changed ${lastTouched.slice(0, 10)}` : ""}
                      </div>
                    </>
                  ) : (
                    /* NAMES THE MONTH AND SAYS WHAT TO DO. A bare empty grid
                       here reads as a failure; it is simply a month nobody has
                       uploaded yet, and the months that DO have one are one
                       click away above. */
                    <div className="rounded border border-border-light bg-bg-soft px-3 py-6 text-center">
                      <Inbox size={22} className="mx-auto text-txt-light mb-1.5" />
                      <div className="text-[12px] font-semibold text-txt-secondary">
                        No plan stored for {monthName}
                      </div>
                      <div className="text-[11px] text-txt-light mt-0.5">
                        {onRecord.length > 0
                          ? "Drop this month's sheet above, or pick a month on record."
                          : "Nothing has been uploaded yet. Drop a sheet above to start."}
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* ── step 3 · check it ────────────────────────────────────── */}
            {preview && d && (
              <>
                <div className="px-4 py-2.5 border-b border-border-light flex items-center gap-2 flex-wrap">
                  <FileSpreadsheet size={14} className="text-accent" />
                  <span className="text-[12px] font-semibold text-navy">{preview.file_name}</span>
                  <span className="text-[10px] text-txt-light">
                    read from row {preview.header_row + 1}, column &ldquo;{preview.qty_heading}&rdquo;
                  </span>
                  <button
                    onClick={reset}
                    className="ml-auto inline-flex items-center gap-1 text-[11px] font-semibold text-txt-secondary hover:text-navy"
                  >
                    <ArrowLeft size={12} /> Choose a different file
                  </button>
                </div>

                {/* What confirming would do. Stated before the button, in the
                    words the mine would use. */}
                <div className="px-4 py-2.5 bg-bg-soft border-b border-border-light grid grid-cols-2 sm:grid-cols-4 gap-2">
                  <Stat label="Days in sheet" value={String(preview.rows.length)} />
                  <Stat label="Total CuM"
                    value={formatIndian(Math.round(preview.total * 100) / 100)} strong />
                  <Stat label={d.is_revision ? "Days added" : "Days to store"}
                    value={String(d.added.length)} />
                  <Stat label="Days changed" value={String(d.changed.length)}
                    tone={d.changed.length ? "amber" : undefined} />
                </div>

                {(preview.warnings.length > 0 || willRemove) && (
                  <div className="px-4 pt-3 space-y-2">
                    {willRemove && (
                      <div className="rounded-lg border border-[#ef9a9a] bg-[#ffebee] px-3 py-2">
                        <div className="flex items-center gap-1.5 text-[12px] font-bold text-[#c62828]">
                          <AlertTriangle size={14} />
                          {d.removed.length} day(s) will lose their plan
                        </div>
                        <div className="text-[11px] text-[#c62828] mt-0.5 font-mono">
                          {d.removed.map((r) => dayLabel(r.plan_date)).join(", ")}
                          {" — stored now, absent from this sheet."}
                        </div>
                      </div>
                    )}
                    {preview.warnings.map((w) => (
                      <div key={w}
                        className="rounded-lg border border-[#ffe082] bg-[#fff8e1] px-3 py-2 text-[11px] text-[#8d6e00]">
                        {w}
                      </div>
                    ))}
                  </div>
                )}

                {/* The rows themselves. All of them — a month is thirty-one
                    lines and the point of this step is to look at them. */}
                <div className="px-4 py-3">
                  <div className="max-h-64 overflow-y-auto rounded border border-border-light">
                    <table className="w-full text-[12px]">
                      <thead className="sticky top-0 bg-bg-section">
                        <tr>
                          <th className="px-3 py-1.5 text-left text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary">Date</th>
                          <th className="px-3 py-1.5 text-right text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary">Plan (CuM)</th>
                          <th className="px-3 py-1.5 text-right text-[10px] font-condensed font-bold tracking-widest uppercase text-txt-secondary">Was</th>
                        </tr>
                      </thead>
                      <tbody>
                        {preview.rows.map((r) => {
                          const ch = d.changed.find((c) => c.plan_date === r.plan_date);
                          const isNew = d.added.some((a) => a.plan_date === r.plan_date);
                          return (
                            <tr key={r.plan_date} className="border-t border-border-light">
                              <td className="px-3 py-1.5 font-mono text-txt-secondary">
                                {r.plan_date}
                                {isNew && d.is_revision && (
                                  <span className="ml-1.5 text-[9px] font-bold text-[#2e7d32]">NEW</span>
                                )}
                              </td>
                              <td className="px-3 py-1.5 text-right">
                                <Qty v={r.plan_qty} strong />
                              </td>
                              <td className="px-3 py-1.5 text-right">
                                {ch ? <Qty v={ch.was} /> : <span className="text-txt-light">—</span>}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                      <tfoot className="sticky bottom-0 bg-bg-section">
                        <tr className="border-t-2 border-border">
                          <td className="px-3 py-1.5 font-condensed font-bold text-[11px] uppercase tracking-widest text-navy">Total</td>
                          <td className="px-3 py-1.5 text-right"><Qty v={preview.total} strong /></td>
                          <td className="px-3 py-1.5 text-right"><Qty v={d.total_was} /></td>
                        </tr>
                      </tfoot>
                    </table>
                  </div>
                </div>

                {error && (
                  <div className="px-4 pb-2 text-[12px] text-[#c62828] font-semibold">{error}</div>
                )}

                {/* ── submit ───────────────────────────────────────────── */}
                <div className="px-4 py-3 border-t border-border-light bg-bg-soft flex items-center gap-2">
                  <span className="text-[11px] text-txt-light">
                    {d.is_revision
                      ? `${monthName} already has a plan. Submitting replaces it with this sheet.`
                      : `${monthName} has no plan yet. Submitting stores this sheet.`}
                  </span>
                  <button
                    onClick={onClose}
                    className="ml-auto px-3 py-1.5 rounded border border-border text-[12px] font-semibold text-txt-secondary hover:text-navy"
                  >
                    Cancel
                  </button>
                  <button
                    onClick={submit}
                    disabled={busy}
                    className="px-4 py-1.5 rounded bg-navy text-white text-[12px] font-bold hover:bg-navy/90 disabled:opacity-50 inline-flex items-center gap-1.5"
                  >
                    {busy && <Loader2 size={13} className="animate-spin" />}
                    {d.is_revision ? "Replace plan" : "Submit plan"}
                  </button>
                </div>
              </>
            )}
          </>
        )}
    </FormShell>
  );
}

function Stat({ label, value, strong = false, tone }: {
  label: string; value: string; strong?: boolean; tone?: "amber";
}) {
  return (
    <div>
      <div className="text-[9px] font-condensed font-bold tracking-widest uppercase text-txt-light">
        {label}
      </div>
      <div className={`font-mono tabular-nums ${
        tone === "amber" ? "text-[#c8960c]" : "text-navy"
      } ${strong ? "text-[14px] font-extrabold" : "text-[13px] font-bold"}`}>
        {value}
      </div>
    </div>
  );
}
