"use client";
/**
 * Entry ROM Stack — what the mine built out of its ROM, and the number it ships under.
 *
 * TWO DATES, AND THEY ARE NOT THE SAME DATE. The Stack Creation Date is when
 * the stack was made; it is what the despatch number's month letter and year
 * come from, and it belongs to the stack. The Production Date beside the
 * shift is what ore went IN, and a stack is routinely built out of three
 * days' ore — the mine's own stack 414 carries 31 October, 1 and 2 November.
 * Taking the letter off a line's production date would give one stack two
 * different numbers.
 *
 * PICK THE DATE AND THE SHIFT AND THE FIGURES ARRIVE. The day-wise ROM entry
 * already holds the location, the block model, Cr2O3, FeO and the moisture;
 * re-typing them here would be the same assay keyed twice, and the two
 * screens would eventually disagree with nothing to say which was right. So
 * the only things typed are the Stack Number and how much of each sample went
 * in. Everything fetched stays editable, and a figure the mine changes is
 * flagged as amended so the divergence is explained rather than discovered.
 *
 * SHIFTING MATERIAL IS NOT ROM. The three shifting shifts were never filed as
 * samples, so there is nothing to fetch and the line is typed in full. The
 * server refuses to link one to a sample and so does the table.
 *
 * THE NUMBER IS THE WHOLE POINT, so it is shown as it is built. The mine
 * types the last four digits — the ones its workbook has always carried — and
 * the month letter and year come off the creation date. The composed key is
 * what despatch is matched on, and it appears under the box as it is typed so
 * nobody finds out at reconciliation.
 *
 * NOTHING THAT CAN BE COMPUTED IS TYPED. The WET AVG line at the foot and
 * every row's Cr/Fe ratio are computed from the lines. The mine's workbook
 * types both, and thirteen of its seventy-four WET AVG lines do not reproduce
 * from the rows above them.
 */
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  X, Save, Loader2, AlertTriangle, Plus, Trash2, Layers, Check, Truck,
  Download,
} from "lucide-react";
import api from "@/lib/api";
import { formatIndian } from "@/lib/utils";
import { dayLabel, todayISO } from "@/lib/prevDay";
import DateField from "@/components/minehub/DateField";
import FormShell from "@/components/ui/FormShell";

/** The six the mine named. Shifting material is a shift here rather than a
 *  flag beside A/B/C — their sheet reads that way and so does the dropdown
 *  they asked for. The three plain ones are the only ones that can fetch. */
const SHIFTS = [
  "A", "B", "C",
  "A(Shifting material)",
  "B(Shifting material)",
  "C(Shifting material)",
] as const;

const isShifting = (s: string) => s.includes("Shifting");

/** The dropdown's last option. A sentinel rather than a number, so it can
 *  never collide with a real location_id. */
const ADD_NEW = "__add__";

/** Mass fraction of Cr in Cr2O3, and of Fe in FeO — the same two constants
 *  the server uses. The screen computes the ratio as you type so the figure
 *  is never a surprise after saving, and neither side stores it, so they
 *  cannot disagree. */
const CR_IN_CR2O3 = 0.6843;
const FE_IN_FEO = 0.7773;
/** varchar(40) on both mines_rom_entry.block_mrl and
 *  mines_rom_stack_line.block_mrl, and _MRL_MAX in routers/rom_entry.py,
 *  which TRUNCATES to it rather than refusing. Checking it here means the
 *  person is told before a quietly shortened bench is written. */
const MRL_MAX = 40;

type Loc = { location_id: number; name: string; is_active: boolean; in_use: number };

type Sample = {
  rom_id: number; on_date: string; shift: string;
  location_id: number; location: string;
  /** From mines_rom_entry. What the stack's tonnage is divided by. */
  trips: number | null;
  qty_mt: number | null; moisture_pct: number | null;
  cr2o3_pct: number | null; feo_pct: number | null;
  block_mrl: string | null; block_cr2o3_pct: number | null;
  block_x: string | null; block_y: string | null; block_z: string | null;
  block_number: string | null;
  ratio: number | null; stacked_mt: number | null; remaining_mt: number;
  destination: Destination;
};

/** WHERE THE PARCEL WENT (migration 145), carried across from the ROM sample
 *  and overridable here -- the same shape as the grade and moisture beside it,
 *  and flagged by the same `amended` marker when it differs.
 *
 *  NOT this stack's material_type. That bands the HEAP (HG/MG/LG/COB) and is
 *  chosen once on the header; this routes the PARCEL that went into it. */
type Destination = "FINES" | "COB";
const DESTINATIONS: { value: Destination; label: string }[] = [
  { value: "FINES", label: "Fines" },
  { value: "COB",   label: "COB" },
];

type ApiLine = {
  line_id: number; rom_id: number | null;
  on_date: string; shift: string;
  location_id: number | null; location: string | null;
  block_mrl: string | null; block_cr2o3_pct: number | null;
  block_x: string | null; block_y: string | null; block_z: string | null;
  block_number: string | null;
  cr2o3_pct: number | null; feo_pct: number | null;
  moisture_pct: number | null; qty_mt: number | null;
  ratio: number | null; amended: boolean; is_shifting: boolean;
  destination: Destination;
};

type Despatch = {
  batch: string; trips: number; qty_mt: number | null;
  first_out: string | null; last_out: string | null;
};

type StackResponse = {
  created_on: string; stack_no: string; stack_key: string;
  exists: boolean;
  stack: {
    stack_id: number; despatch_batch: string | null; note: string | null;
    // Since migration 140. A COB stack carries its four figures here because
    // it has no lines to carry them -- it is the plant's product, not an
    // assembly of ROM parcels.
    material_type: string; is_cob: boolean;
    qty_mt: number | null; cr2o3_pct: number | null;
    feo_pct: number | null; moisture_pct: number | null;
  } | null;
  lines: ApiLine[];
  summary: {
    // null, not 0, for a COB stack: it has none by rule, and "0 lines" sends
    // somebody looking for the ones that were never meant to be there.
    lines: number | null; qty_mt: number | null; cr2o3_pct: number | null;
    feo_pct: number | null; moisture_pct: number | null; ratio: number | null;
    block_cr2o3_pct: number | null; shifting_lines: number; amended_lines: number;
  };
  despatch: Despatch | null;
  may_edit: boolean; may_delete: boolean;
};

/** A line as the form holds it: every figure a string, because a half-typed
 *  "4." is not a number and must not be rounded into one while the cursor is
 *  still in the box. */
type Draft = {
  key: string;
  line_id: number | null;
  rom_id: number | null;
  on_date: string;
  shift: string;
  location_id: string;
  block_mrl: string;
  block_cr2o3_pct: string;
  block_x: string;
  block_y: string;
  block_z: string;
  cr2o3_pct: string;
  feo_pct: string;
  moisture_pct: string;
  /** TRIPS, AND IT IS NOT STORED. mines_rom_stack_line holds no trips column
   *  and does not need one -- the tonnage is the fact, trips are only how it
   *  is divided. Prefilled from the ROM sample; typed for shifting material,
   *  which has no sample to read it from. Reopening a saved stack therefore
   *  shows no trips, which is correct: the quantities are already settled. */
  trips: string;
  qty_mt: string;
  amended: boolean;
  destination: Destination;
};

let seq = 0;

type Kind = "blank" | "wrong";
type Problem = { key: string | null; text: string; kind: Kind };

/** Split the stack's total tonnage across EVERY parcel that went into it.
 *
 *  THE TOTAL IS STATED; THE SHARES ARE DERIVED. The total is typed in by the
 *  person building the stack, and it is the tonnage that leaves the gate --
 *  on stack 4191 the mine's book says 570.460 and SAP weighed 568.380 across
 *  48 trucks, a difference of 0.36%.
 *
 *  TWO THINGS WERE WRONG HERE, AND THEY COMPOUNDED.
 *
 *  1. SHIFTING MATERIAL WAS LEFT OUT OF THE SPLIT. It is not extra material
 *     arriving from outside -- it is what was left on a previous stack, or
 *     ore drawn off other days to make up a shortfall. It is INSIDE the
 *     stack, and inside the tonnage that despatches. The old version divided
 *     the total across the ROM parcels alone and the typed shifting line was
 *     entered on top, so the stack came out larger than anything that had
 *     ever been weighed. On 4191: 495.330 + 75.130 = the whole 570.460 over
 *     two lines, and then a third line pushed it to about 690 -- some 122 MT
 *     more than the 568.380 the weighbridge recorded.
 *
 *  2. IT WEIGHTED BY ROM TONNAGE; THE BOOK WEIGHTS BY TRIPS. Proved on 4191,
 *     whose three lines ran 21, 5 and 3 trips. Trips reproduce the book's own
 *     WET AVG of 53.03 Cr2O3 and 15.62 FeO to the second decimal. The ROM
 *     tonnages do not -- a day-wise figure is often a nominal count times a
 *     round number, so it carries the error of a figure nobody weighed into
 *     the split of a figure somebody did.
 *
 *  So: trips where a line has them, and a line with none is left for the
 *  person to type rather than silently given nought. Every share stays
 *  editable, as it always has.
 *
 *  The last weighted share takes the remainder rather than its own rounded
 *  figure, so the lines add back to the total exactly. Three parcels out of
 *  1,000 MT otherwise lands on 999.999 and somebody goes looking for the
 *  kilogram.
 */
function apportionByTrips(
  total: number | null,
  parts: { trips: number | null }[],
): string[] {
  if (total === null || total <= 0) return parts.map(() => "");
  // Only lines that say how many trips they were can take a share. A line
  // with no trips is not worth nought -- it is unknown, and guessing it at
  // nought would quietly hand its tonnage to the others.
  const idx = parts.map((p, i) => [i, p.trips] as const)
                   .filter(([, t]) => t !== null && t > 0);
  const sum = idx.reduce((a, [, t]) => a + (t as number), 0);
  const out = parts.map(() => "");
  if (sum <= 0) return out;
  const r3 = (v: number) => Math.round(v * 1000) / 1000;
  let left = r3(total);
  idx.forEach(([i, t], n) => {
    if (n === idx.length - 1) { out[i] = String(left); return; }
    const v = r3((total * (t as number)) / sum);
    left = r3(left - v);
    out[i] = String(v);
  });
  return out;
}

const fromSample = (s: Sample, qty = ""): Draft => ({
  key: `new-${++seq}`,
  line_id: null,
  rom_id: s.rom_id,
  on_date: s.on_date,
  shift: s.shift,
  location_id: String(s.location_id),
  block_mrl: s.block_mrl ?? "",
  block_cr2o3_pct: s.block_cr2o3_pct == null ? "" : String(s.block_cr2o3_pct),
  block_x: s.block_x ?? "",
  block_y: s.block_y ?? "",
  block_z: s.block_z ?? "",
  // THE QUALITY IS TYPED, NOT FETCHED (the mine's rule, 12 Dec 2026).
  // What the parcel IS comes across -- its day, its location, its material
  // type and its block model. What it ASSAYED does not: the figure on the
  // day-wise ROM is the day's analysis, and the figure on this line is the
  // stack's own. Carrying the first into the second makes a number nobody
  // measured look measured, and there is no way afterwards to tell which
  // lines were read and which were inherited.
  cr2o3_pct: "",
  feo_pct: "",
  moisture_pct: "",
  // Fetched, unlike the assay: how many trips the parcel took is a count,
  // not a measurement, so there is nothing to make "look measured".
  trips: s.trips == null ? "" : String(s.trips),
  // THE STACK'S SHARE, NOT THE SAMPLE'S TONNAGE. An earlier version filled
  // this with what was left of the ROM sample and the mine struck it out
  // (25 Nov 2026), rightly: the day-wise figure is often a nominal trips x
  // 10 that nobody measured, and a number like that sitting in the box is
  // one nobody looks at twice.
  //
  // What arrives here now is a share of the total the person typed for the
  // whole stack, divided across the parcels they ticked. It is their own
  // figure, apportioned -- not the ROM sheet's figure copied across. Empty
  // when no total has been given.
  qty_mt: qty,
  // FETCHED, like the grade beside it. If the mine marked the sample COB on
  // the day-wise screen, the line it becomes says so without anyone retyping.
  destination: s.destination ?? "FINES",
  amended: false,
});

/* The same assembly the ROM entry form and the server do (migration 146),
   off THIS line's parts -- which may have been overtyped, and the number then
   says so of its own accord. */
const blockNumber = (r: Pick<Draft, "block_mrl" | "block_x" | "block_y" | "block_z">) => {
  const p = [r.block_mrl, r.block_x, r.block_y, r.block_z].map((v) => v.trim());
  return p.every(Boolean) ? p.join("-") : null;
};

const blankShifting = (on_date: string, shift: string): Draft => ({
  key: `new-${++seq}`, line_id: null, rom_id: null, on_date, shift,
  location_id: "", block_mrl: "", block_cr2o3_pct: "",
  block_x: "", block_y: "", block_z: "",
  cr2o3_pct: "", feo_pct: "", moisture_pct: "", trips: "", qty_mt: "",
  // Shifting material was never filed as a sample, so there is nothing to
  // fetch and it takes the default -- which is what it has always been.
  destination: "FINES", amended: false,
});

const toDraft = (l: ApiLine): Draft => ({
  key: `line-${l.line_id}`,
  line_id: l.line_id,
  rom_id: l.rom_id,
  on_date: l.on_date,
  shift: l.shift,
  location_id: l.location_id == null ? "" : String(l.location_id),
  block_mrl: l.block_mrl ?? "",
  block_cr2o3_pct: l.block_cr2o3_pct == null ? "" : String(l.block_cr2o3_pct),
  block_x: l.block_x ?? "",
  block_y: l.block_y ?? "",
  block_z: l.block_z ?? "",
  cr2o3_pct: l.cr2o3_pct == null ? "" : String(l.cr2o3_pct),
  feo_pct: l.feo_pct == null ? "" : String(l.feo_pct),
  moisture_pct: l.moisture_pct == null ? "" : String(l.moisture_pct),
  // Blank on a saved line, and that is right rather than a gap: the stack
  // line stores the tonnage, which is the settled fact. Trips only ever
  // existed to divide it. Typing one here re-divides; leaving it alone
  // keeps every quantity exactly as it was saved.
  trips: "",
  qty_mt: l.qty_mt == null ? "" : String(l.qty_mt),
  destination: l.destination ?? "FINES",
  amended: l.amended,
});

function num(v: string | undefined): number | null {
  const s = String(v ?? "").replace(/,/g, "").trim();
  if (s === "") return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
}
const filled = (v: string | undefined) => String(v ?? "").trim() !== "";

function bad(v: string | undefined, hi?: number): boolean {
  if (!filled(v)) return false;
  const n = num(v);
  if (n === null || n < 0) return true;
  return hi !== undefined && n > hi;
}

/** A bench level ("80", "27.5") or a span of two ("80-82"). Spaces around the
 *  dash are fine — the server takes them out rather than refusing. */
/** AN mRL IS FREE TEXT, AND THIS SCREEN WAS THE LAST PLACE THAT DISAGREED.
 *
 *  It used to be a number or an ascending span -- 80, 27.5, 80-82 -- enforced
 *  here, again in the router, and again by a CHECK on both tables. The mine
 *  asked for the box to take what Geology actually writes, which includes
 *  '>80' and 'below 27'; migration 136 dropped the constraints on 26 November
 *  2026 and routers/rom_entry._mrl stopped rejecting anything. This copy of
 *  the old rule was never removed, so the form refused what the server was
 *  perfectly willing to store.
 *
 *  THE DESCENDING SPAN IS NOT A TYPO. The rule that actually bit is
 *  `lo > hi`, which read '13-8' as a transposed '8-13'. It is neither: the
 *  mine writes 26 Day-wise ROM entries as '13-8' and two as '74-66', and TEN
 *  STACK LINES ALREADY IN THE DATABASE CARRY '13-8'. So the form was also
 *  refusing to re-save a stack it had itself loaded -- fetch from ROM, touch
 *  nothing, and Submit stayed dead.
 *
 *  Length is the only limit left, and it is the column's, not a judgement
 *  about what a bench may be called.
 */
function badMrl(v: string | undefined): boolean {
  if (!filled(v)) return false;
  return String(v).trim().length > MRL_MAX;
}

function ratioOf(cr: number | null, fe: number | null): number | null {
  if (cr === null || fe === null || fe <= 0) return null;
  return (cr * CR_IN_CR2O3) / (fe * FE_IN_FEO);
}

/** Month letter + two-digit year + the four-digit tail, exactly as the
 *  database generates it. Shown while the number is being typed so the person
 *  sees what despatch will be matched on, rather than finding out later.
 *  A=Jan … L=Dec; the year is TWO digits — 2026 is 26, not 260. */
function keyOf(createdOn: string, tail: string): string {
  const d = new Date(`${createdOn}T00:00:00`);
  if (Number.isNaN(d.getTime())) return "";
  const t = tail.trim();
  if (!/^\d{1,4}$/.test(t)) return "";
  return String.fromCharCode(64 + d.getMonth() + 1)
    + String(d.getFullYear() % 100).padStart(2, "0")
    + t.padStart(4, "0");
}

const TH =
  "px-2 py-1.5 text-[10px] font-extrabold tracking-[.08em] text-txt-secondary uppercase";
const BOX =
  "w-full px-1.5 py-1 text-[12px] font-mono tabular-nums text-right rounded " +
  "border border-border focus:border-accent focus:outline-none " +
  "focus:ring-1 focus:ring-accent/40 disabled:bg-bg-section " +
  "disabled:text-txt-light disabled:cursor-not-allowed";
const SEL =
  "w-full px-1.5 py-1 text-[12px] rounded border border-border " +
  "focus:border-accent focus:outline-none focus:ring-1 focus:ring-accent/40 " +
  "disabled:bg-bg-section disabled:text-txt-light";

/** The mark on a column that will not let the stack be filed without it. */
function Req() {
  return <span className="text-danger font-bold ml-0.5" aria-hidden>*</span>;
}

function Fig({ v, dp = 2, strong }: { v: number | null; dp?: number; strong?: boolean }) {
  return (
    <span className={`text-[12px] font-mono tabular-nums ${
      strong ? "font-bold text-navy" : "text-txt-primary"}`}>
      {v === null || v === undefined ? "—" : formatIndian(v, dp)}
    </span>
  );
}

export default function MinesRomStackEntryModal({
  open, onClose, onSaved, inline,
}: {
  open: boolean;
  /** True on its own screen under Daily Entry Hub: no backdrop, no
   *  click-to-dismiss, no close button. See FormShell. */
  inline?: boolean;
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}) {
  // ── the stack ─────────────────────────────────────────────────────────────
  const [createdOn, setCreatedOn] = useState(todayISO);
  const [stackNo, setStackNo] = useState("");
  const [rows, setRows] = useState<Draft[]>([]);

  // ── which material, and the figures the COB shape carries ────────────────
  // NOT DERIVED FROM THE ASSAY. COB 4441 runs at 37.47% Cr2O3, which a grade
  // rule bands as low-grade ore; COB is what the plant made, not where the
  // stack sits on the scale. It is picked here or the server refuses the save.
  const [material, setMaterial] = useState("MG");
  const [cobQty, setCobQty] = useState("");
  const [cobCr, setCobCr] = useState("");
  const [cobFeo, setCobFeo] = useState("");
  const [cobMoist, setCobMoist] = useState("");
  const isCob = material === "COB";
  // The mine quotes it on every stack and the database stores it on none:
  // it follows from the two assays, and a stored derivation is a third
  // number free to disagree with the two it came from. See migration 135.
  const cobRatio = (() => {
    const c = num(cobCr), f = num(cobFeo);
    if (c === null || f === null || f <= 0) return null;
    return (c * 0.6843) / (f * 0.7773);
  })();

  // ── the picker ────────────────────────────────────────────────────────────
  const [pickDate, setPickDate] = useState(todayISO);
  // Starts on a SHIFTING shift: the only thing this pair of controls does
  // now is type a shifting line, and the list beside it offers nothing else.
  const [pickShift, setPickShift] = useState<string>("A(Shifting material)");
  const [picked, setPicked] = useState<Set<number>>(new Set());
  // THE STACK'S OWN TONNAGE, typed before anything is picked. It is the one
  // figure nobody can derive and nothing can fetch: the parcels say what went
  // in, and only the person building the stack knows what the stack came to.
  const [stackQty, setStackQty] = useState("");
  const [romOpen, setRomOpen] = useState(false);
  /** The fetch stays shut until the total has been typed, because that
   *  tonnage is what gets divided across whatever is ticked. */
  const qtyReady = (num(stackQty) ?? 0) > 0;

  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [newLocFor, setNewLocFor] = useState<string | null>(null);
  const [newLoc, setNewLoc] = useState("");
  const [addingLoc, setAddingLoc] = useState(false);
  const maxDay = todayISO();

  useEffect(() => {
    if (!open) return;
    setError(null);
    setDone(null);
    setNewLocFor(null);
    setNewLoc("");
    setPicked(new Set());
    setMaterial("MG");
    setCobQty(""); setCobCr(""); setCobFeo(""); setCobMoist("");
    // Reopening is a fresh start, so the next stack genuinely loads.
    loadedFor.current = null;
  }, [open]);

  const locs = useQuery<{ locations: Loc[] }>({
    queryKey: ["rom-locations"],
    queryFn: async () => (await api.get("/rom-entry/locations")).data,
    enabled: open,
    staleTime: 5 * 60 * 1000,
  });

  // The number must be four digits before there is a stack to ask about.
  const tailReady = /^\d{1,4}$/.test(stackNo.trim());
  const liveKey = keyOf(createdOn, stackNo);

  const stackQ = useQuery<StackResponse>({
    queryKey: ["rom-stack", createdOn, stackNo.trim().padStart(4, "0")],
    queryFn: async () => (await api.get("/rom-stack/stack", {
      params: { created_on: createdOn, stack_no: stackNo.trim() },
    })).data,
    enabled: open && Boolean(createdOn) && tailReady,
    staleTime: 30 * 1000,
  });


  const mayEdit = stackQ.data?.may_edit ?? false;

  // ── loading the stack, ONCE PER STACK ────────────────────────────────────
  // Keyed on WHICH STACK, not on the query's data. react-query hands back a
  // fresh object on every background refetch -- its own stale time, the
  // window regaining focus -- and an effect that reloaded on that would
  // replace the lines with the SAVED ones mid-entry. A stack built from three
  // days is three visits to the picker with nothing submitted in between, so
  // that is not an edge case here: it is the normal way this form is used,
  // and it silently threw away the first two days' work.
  //
  // The ref is what makes "have I already loaded this stack" a question the
  // effect can answer. Clearing it is how a save asks for a genuine reload --
  // which a save does need, because new lines have no line_id until they are
  // written.
  const loadedFor = useRef<string | null>(null);

  useEffect(() => {
    if (!open || !stackQ.data) return;
    const id = `${stackQ.data.created_on}|${stackQ.data.stack_no}`;
    if (loadedFor.current === id) return;
    loadedFor.current = id;
    // A stack that does not exist yet opens empty rather than with a blank
    // line: the way in is the picker, not a row.
    setRows(stackQ.data.lines.map(toDraft));
    // An existing stack's material comes back with it and cannot be changed
    // -- the two shapes hold their figures in different places, so switching
    // would orphan whichever set the stack is carrying. The server refuses it
    // too; the select is disabled here so nobody gets as far as being told.
    const s = stackQ.data.stack;
    if (s) {
      setMaterial(s.material_type);
      setCobQty(s.qty_mt === null ? "" : String(s.qty_mt));
      setCobCr(s.cr2o3_pct === null ? "" : String(s.cr2o3_pct));
      setCobFeo(s.feo_pct === null ? "" : String(s.feo_pct));
      setCobMoist(s.moisture_pct === null ? "" : String(s.moisture_pct));
    }
  }, [open, stackQ.data]);

  const set = (key: string, field: keyof Draft, v: string) =>
    setRows((rs) => rs.map((r) => (r.key === key ? { ...r, [field]: v } : r)));

  /** Everything produced and not yet stacked, fetched on request.
   *  This replaced a day-and-shift fetch of /rom-stack/samples, which is
   *  still served for correcting a stack that already holds a sample.
   *  Not on open: this is a whole-backlog read, and most visits to this
   *  screen are to look at a stack that already exists. */
  const unstackedQ = useQuery<{
    samples: Sample[]; count: number; total_mt: number;
    from_date: string | null; to_date: string | null;
  }>({
    queryKey: ["rom-stack-unstacked"],
    queryFn: async () => (await api.get("/rom-stack/unstacked")).data,
    enabled: open && romOpen,
    staleTime: 30 * 1000,
  });

  const dropRow = (key: string) => setRows((rs) => rs.filter((r) => r.key !== key));

  // Which samples are already on this stack, so the picker can say so rather
  // than letting the same sample be added to one stack twice.
  const onStack = useMemo(
    () => new Set(rows.map((r) => r.rom_id).filter((x): x is number => x !== null)),
    [rows]);

  const chosenSamples = useMemo(
    () => (unstackedQ.data?.samples ?? []).filter(
      (s) => picked.has(s.rom_id) && !onStack.has(s.rom_id)),
    [unstackedQ.data, picked, onStack]);

  /** Move what is ticked into the stack, each line carrying its share.
   *
   *  THE SPLIT COVERS THE LINES ALREADY ON THE STACK, NOT JUST THE NEW ONES.
   *  That is the whole correction: a shifting-material line typed before the
   *  fetch used to be invisible to the division, so the ROM parcels took the
   *  entire declared tonnage and the shifting line's own tonnage was added
   *  on top of a total that was already complete. Now every line with a trip
   *  count shares the one total, and the existing rows are rewritten to their
   *  new shares. */
  const createStack = () => {
    if (!chosenSamples.length) return;
    setRows((rs) => {
      const merged = [...rs, ...chosenSamples.map((s) => fromSample(s))];
      const share = apportionByTrips(
        num(stackQty), merged.map((r) => ({ trips: num(r.trips) })));
      // A share of "" means the line declared no trips. Keep whatever it
      // already had rather than blanking a figure somebody typed by hand.
      return merged.map((r, i) => (share[i] ? { ...r, qty_mt: share[i] } : r));
    });
    setPicked(new Set());
    setRomOpen(false);
  };

  /** Re-divide the declared tonnage across every line, by trips.
   *
   *  Its own button because the shares must be recomputable AFTER the
   *  shifting line's trips are typed -- which is the order the mine works in:
   *  fetch the ROM parcels, then add what was carried over, then split. */
  const resplit = () => setRows((rs) => {
    const share = apportionByTrips(
      num(stackQty), rs.map((r) => ({ trips: num(r.trips) })));
    return rs.map((r, i) => (share[i] ? { ...r, qty_mt: share[i] } : r));
  });

  const addShifting = () =>
    setRows((rs) => [...rs, blankShifting(pickDate, pickShift)]);

  async function addLocation(forKey: string) {
    const name = newLoc.trim();
    if (!name) return;
    setAddingLoc(true);
    setError(null);
    try {
      const res = await api.post("/rom-entry/locations", { name });
      await locs.refetch();
      // Selected on the line that asked for it — whether it was created just
      // now or already existed under another spelling. The server answers a
      // duplicate with the existing row, and quietly selecting it is the
      // whole point of that.
      setRows((rs) => rs.map((r) => (r.key === forKey
        ? { ...r, location_id: String(res.data.location_id) } : r)));
      setNewLocFor(null);
      setNewLoc("");
    } catch (e) {
      const detail = (e as { response?: { data?: { detail?: string } } })
        ?.response?.data?.detail;
      setError(detail ?? "The location could not be added.");
    } finally {
      setAddingLoc(false);
    }
  }

  // Which production days the stack has drawn on so far, in date order. A
  // stack is routinely built from three, and the picker reads as a one-shot
  // unless the screen says otherwise -- so it says otherwise.
  const daysIn = useMemo(() => {
    const seen = new Set(rows.map((r) => r.on_date));
    return [...seen].sort();
  }, [rows]);

  /** What SAP weighed out under this stack's batch, or null before it ships.
   *  Read here rather than at the render site because the validation below
   *  needs it, and a second lookup is a second thing to keep in step. */
  const despatchQty = stackQ.data?.despatch?.qty_mt ?? null;

  // ── what the stack adds up to ─────────────────────────────────────────────
  const totals = useMemo(() => {
    const live = rows.map((r) => ({
      q: num(r.qty_mt), m: num(r.moisture_pct),
      c: num(r.cr2o3_pct), f: num(r.feo_pct), b: num(r.block_cr2o3_pct),
    }));
    // A LINE WITH NO QUANTITY MAKES THIS A PART-TOTAL, NOT A TOTAL.
    //
    // It used to read `s + (r.q ?? 0)`, so an unfilled line counted as nought
    // and the Wet & Avg. row printed a confident figure for a stack that was
    // not finished. On a stack of two ROM parcels plus a typed shifting-
    // material line it showed 570.460 -- which happens to equal the apportioned
    // total, so it looks right, and stops being right the moment the third
    // quantity is typed and the sum goes past the tonnage that was declared.
    //
    // The grade columns beside it already refuse to do this: w() drops a line
    // from BOTH sides rather than let a missing figure drag the mean down.
    // The tonnage is now held to the same standard -- the running sum is still
    // shown, because it is useful while typing, but `partial` marks it so the
    // footer cannot be mistaken for the finished stack.
    const qty = live.reduce((s, r) => s + (r.q ?? 0), 0);
    const partial = live.some((r) => r.q === null);
    // Null rather than nought when no line declares a trip count, so a
    // reopened stack shows a dash instead of claiming it ran zero trips.
    const tripSum = rows.reduce((s, r) => s + (num(r.trips) ?? 0), 0);
    const trips = rows.some((r) => num(r.trips) !== null) ? tripSum : null;
    // Lines missing a figure are left out of BOTH sides. Counting their
    // tonnage in the denominator would drag the mean towards nought in
    // proportion to how much was never measured, which reads as a poor grade
    // rather than as a partial one.
    const w = (pick: (x: typeof live[number]) => number | null) => {
      let n = 0, d = 0;
      for (const r of live) {
        const v = pick(r);
        if (v === null || r.q === null) continue;
        n += v * r.q; d += r.q;
      }
      return d > 0 ? n / d : null;
    };
    const cr = w((r) => r.c), fe = w((r) => r.f);
    return {
      qty, partial, trips,
      cr2o3: cr, feo: fe, moisture: w((r) => r.m), block: w((r) => r.b),
      // From the weighted assays, never a mean of the rows' own ratios: a
      // mean of ratios is not the ratio of the means, and the workbook's own
      // WET AVG line takes it this way.
      ratio: ratioOf(cr, fe),
    };
  }, [rows]);

  // ── what is not fit to send ───────────────────────────────────────────────
  /** EVERY problem, not the first one.
   *  The old check returned on the first bad line, so a stack with four bad
   *  lines took four attempts to save and told the user about one of them
   *  each time. Each complaint carries the line's key, so the row itself can
   *  be marked rather than a sentence at the bottom naming "Line 3". */
  const problems = useMemo<Problem[]>(() => {
    const found: Problem[] = [];
    // BLANK IS NOT WRONG. A line added from the picker arrives with its
    // quality and quantity empty by design, so painting it red the moment it
    // lands says "you have made a mistake" when the truth is "your turn".
    // Blanks still hold the save and still get listed -- they just do not
    // mark the row. A figure that is out of range does.
    const say = (key: string | null, text: string, kind: Kind = "wrong") =>
      found.push({ key, text, kind });
    if (!filled(stackNo)) { say(null, "The stack needs its number."); return found; }
    if (!tailReady)
      { say(null, "A stack number is one to four digits — the last four of the "
        + "despatch batch."); return found; }
    if (createdOn > maxDay) { say(null, "A stack cannot be created in the future."); return found; }
    if (isCob) {
      // The three the table insists on, and the fourth it does not. Without
      // moisture the accounting can show this stack's tonnage and grade but
      // not the chromium in it, so the stage carries no loss -- said on the
      // panel rather than refused, because the tonnage and grade are real.
      if (!filled(cobQty)) { say(null, "The stack quantity is needed."); return found; }
      if (!filled(cobCr) || !filled(cobFeo))
        { say(null, "Cr\u2082O\u2083% and FeO% are both needed."); return found; }
      if ((num(cobQty) ?? 0) <= 0)
        { say(null, "The quantity must be more than nought."); return found; }
      if (bad(cobCr, 100)) { say(null, "Cr\u2082O\u2083% must be 0\u2013100."); return found; }
      if (bad(cobFeo, 100)) { say(null, "FeO% must be 0\u2013100."); return found; }
      if (bad(cobMoist, 100)) { say(null, "Moisture must be 0\u2013100."); return found; }
      return found;
    }
    if (!rows.length) { say(null, "Nothing has been added to this stack yet."); return found; }
    for (let i = 0; i < rows.length; i++) {
      const r = rows[i];
      const at = `Line ${i + 1}`;
      if (!r.shift) { say(r.key, `${at}: pick a shift.`, "blank"); continue; }
      if (!filled(r.on_date)) { say(r.key, `${at}: the production date is missing.`, "blank"); continue; }
      // The one asymmetry, and it is the real rule rather than a convenience:
      // shifting material was never filed as a ROM sample, so it has nothing
      // to link to and everything is typed.
      //
      // AND A LINE ALREADY STORED IS NOT HELD TO IT. Stack lines begin 10
      // June 2026 and ROM entry begins 1 November, so for five months of
      // history no sample can exist -- 309 of 418 lines carry none. Demanding
      // one refused 80 of the 94 stacks outright, and told the user to "pick
      // again from the samples below" when that list is empty and always will
      // be. The link is ON DELETE SET NULL too, so a removed ROM entry empties
      // it on every stack that used it. The server draws the same line.
      if (!isShifting(r.shift) && r.rom_id === null && r.line_id === null)
        { say(r.key, `${at}: pick which ${r.shift} shift sample this came off, `
          + `or change the shift to shifting material.`); continue; }
      if (isShifting(r.shift) && r.rom_id !== null)
        { say(r.key, `${at}: shifting material cannot be linked to a ROM sample.`); continue; }
      if (!filled(r.cr2o3_pct) || !filled(r.feo_pct))
        { say(r.key, `${at}: Cr₂O₃% and FeO% are both needed.`, "blank"); continue; }
      if (!filled(r.qty_mt)) { say(r.key, `${at}: the quantity is needed.`, "blank"); continue; }
      if (bad(r.cr2o3_pct, 100)) { say(r.key, `${at}: Cr₂O₃% must be 0–100.`); continue; }
      if (bad(r.feo_pct, 100)) { say(r.key, `${at}: FeO% must be 0–100.`); continue; }
      if (bad(r.moisture_pct, 100)) { say(r.key, `${at}: moisture must be 0–100.`); continue; }
      if (bad(r.block_cr2o3_pct, 100)) { say(r.key, `${at}: block Cr₂O₃% must be 0–100.`); continue; }
      if (badMrl(r.block_mrl))
        { say(r.key, `${at}: the mRL is longer than ${MRL_MAX} characters.`);
          continue; }
      const q = num(r.qty_mt);
      if (q === null || q <= 0) { say(r.key, `${at}: the quantity must be more than nought.`); continue; }
      const hasM = filled(r.block_mrl), hasC = filled(r.block_cr2o3_pct);
      if (hasM !== hasC)
        { say(r.key, `${at}: a block model needs both the mRL and the Cr₂O₃%. `
          + `Leave both empty to clear it.`); continue; }
      const xyz = [r.block_x, r.block_y, r.block_z].map((v) => v.trim());
      if (xyz.some(Boolean) && !xyz.every(Boolean))
        { say(r.key, `${at}: a block number needs all three of x, y and z. `
          + `Fill the rest in, or clear all three.`); continue; }
      if (xyz.every(Boolean) && !hasM)
        { say(r.key, `${at}: a block number starts with the mRL — type the bench, `
          + `or clear x, y and z.`); continue; }
      if (xyz.some((v) => v.length > 20))
        { say(r.key, `${at}: a block number part is longer than 20 characters.`); continue; }
    }

    // ── THE ONE CHECK THIS FORM NEVER HAD: THE LINES AGAINST WHAT SHIPPED ──
    //
    // SAP's figure is the weighbridge: a ticket per truck, and across every
    // stack the gate runs a steady 11.66-11.86 MT a truck. It is the only
    // tonnage on this screen that was actually weighed -- the Stack Quantity
    // is typed and nothing could check it, which is exactly how stack 4191
    // came to be heading for about 690 MT when 568.380 had left the gate.
    //
    // So once SAP has answered, the lines are held to it. A WARNING AND NOT
    // A REFUSAL, on purpose: a stack may legitimately be edited before all
    // its trucks have gone out, and a hard stop would then block correct
    // work. 5% is wide enough to cover the ordinary moisture-and-weighbridge
    // spread -- 4191's own book is 0.36% off SAP -- and narrow enough that a
    // whole extra parcel cannot hide inside it.
    const shipped = despatchQty;
    if (shipped !== null && shipped > 0 && rows.length) {
      const booked = rows.reduce((a, r) => a + (num(r.qty_mt) ?? 0), 0);
      const off = booked - shipped;
      if (Math.abs(off) / shipped > 0.05)
        say(null,
          `The lines come to ${booked.toFixed(3)} MT but SAP weighed `
          + `${shipped.toFixed(3)} MT out under this batch — `
          + `${off > 0 ? "+" : ""}${off.toFixed(3)} MT `
          + `(${(100 * off / shipped).toFixed(1)}%). `
          + (off > 0
              ? "A stack cannot despatch more than it held: check whether a "
                + "shifting-material line has been added on top of the total "
                + "rather than divided out of it."
              : "Check whether a line is missing, or whether its trips are short."),
          "blank");
    }
    return found;
  }, [rows, stackNo, tailReady, createdOn, maxDay, isCob,
      cobQty, cobCr, cobFeo, cobMoist, despatchQty]);

  /** The first complaint, for the Save button, and a per-row index so a bad
   *  line is marked where it is rather than described from the footer. */
  const problem = problems.length ? problems[0].text : null;
  const rowProblem = useMemo(() => {
    const m = new Map<string, string[]>();
    for (const p of problems) if (p.key && p.kind === "wrong") {
      const got = m.get(p.key); if (got) got.push(p.text); else m.set(p.key, [p.text]);
    }
    return m;
  }, [problems]);

  // ── saving ────────────────────────────────────────────────────────────────
  const submit = useCallback(async () => {
    setSaving(true);
    setError(null);
    setDone(null);
    try {
      const res = await api.put("/rom-stack", {
        created_on: createdOn,
        stack_no: stackNo.trim(),
        material_type: material,
        // `note` is deliberately NOT sent. The box was taken off the form at
        // the mine's instruction (25 Nov 2026) and the column is still there,
        // so omitting the field leaves whatever a stack already holds alone --
        // sending null would quietly erase it.
        // amended and despatch_batch are NOT sent. The server derives the
        // first by comparing against the sample and resolves the second from
        // SAP; a client that could assert either could hide a divergence the
        // flag exists to show.
        // THE TWO SHAPES ARE MUTUALLY EXCLUSIVE and the server enforces it
        // both ways: a COB stack with lines is refused, and an ore stack
        // carrying a header tonnage is refused, because a second place to
        // hold a figure is a second answer.
        ...(isCob
          ? {
              qty_mt: num(cobQty),
              cr2o3_pct: num(cobCr),
              feo_pct: num(cobFeo),
              moisture_pct: num(cobMoist),
              lines: [],
            }
          : {
        lines: rows.map((r) => ({
          line_id: r.line_id,
          rom_id: r.rom_id,
          on_date: r.on_date,
          shift: r.shift,
          location_id: r.location_id ? Number(r.location_id) : null,
          block_mrl: r.block_mrl.trim() || null,
          block_cr2o3_pct: num(r.block_cr2o3_pct),
          block_x: r.block_x.trim() || null,
          block_y: r.block_y.trim() || null,
          block_z: r.block_z.trim() || null,
          cr2o3_pct: num(r.cr2o3_pct),
          feo_pct: num(r.feo_pct),
          moisture_pct: num(r.moisture_pct),
          qty_mt: num(r.qty_mt),
          destination: r.destination,
        })),
            }),
      });
      await onSaved();
      // The one place a genuine reload is wanted: lines added just now have
      // no line_id until they are written, and without one the next save
      // would insert them all over again.
      loadedFor.current = null;
      await stackQ.refetch();
      setDone(`Stack ${res.data.stack_key} submitted`);
    } catch (e) {
      const detail = (e as { response?: { data?: { detail?: string } } })
        ?.response?.data?.detail;
      setError(detail ?? "Could not save. Check the connection and try again.");
    } finally {
      setSaving(false);
    }
  }, [rows, createdOn, stackNo, onSaved, stackQ, material, isCob,
      cobQty, cobCr, cobFeo, cobMoist]);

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
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prev;
    };
  }, [open, inline, onClose]);

  if (!open) return null;

  const options = locs.data?.locations ?? [];
  const despatch = stackQ.data?.despatch ?? null;
  // WHAT IS ALREADY ON THE STACK DOES NOT TAKE UP A PLACE IN THE ADD LIST.
  // It is in the table below, which is where its quantity is edited. Leaving
  // it here with a dead tickbox put the same parcel on the screen twice and
  // made a four-sample shift read as four things still to do.
  //
  // The backlog itself already leaves out anything on ANY stack, so this
  // second filter only catches what was ticked a moment ago on THIS one,
  // before the list was refetched.
  const offered = (unstackedQ.data?.samples ?? []).filter(
    (s) => !onStack.has(s.rom_id));
  const pickingShifting = isShifting(pickShift);
  /** What each ticked parcel would carry if the stack were created now. */
  // Shown against each ticked parcel, and it has to answer the same question
  // createStack will: what does this parcel get once the lines ALREADY on the
  // stack have taken their share of the same total? So the rows go into the
  // calculation and are then dropped off the front. A Draft keeps trips as
  // typed text, a Sample as a number off the ROM entry -- hence the two arms.
  const preview = apportionByTrips(
    num(stackQty),
    [
      ...rows.map((r) => ({ trips: num(r.trips) })),
      ...chosenSamples.map((s) => ({ trips: s.trips ?? null })),
    ],
  ).slice(rows.length);

  return (
    <FormShell inline={inline} maxW="max-w-7xl"
               label="Enter ROM stack" onClose={onClose}>
        <div className="px-4 py-3 border-b border-border-light flex items-center gap-2">
          <Layers size={15} className="text-accent" />
          <span className="font-condensed font-bold text-[13px] text-navy tracking-widest uppercase">
            Entry ROM Stack
          </span>
          {(stackQ.isFetching || locs.isFetching) && (
            <Loader2 size={12} className="animate-spin text-txt-light" />
          )}
          {!inline && (<button onClick={onClose} aria-label="Close"
            className="ml-auto p-1 rounded hover:bg-bg-section text-txt-muted hover:text-navy transition-colors">
            <X size={16} />
          </button>)}
        </div>

        {/* ── which stack ──────────────────────────────────────────────────
            The creation date and the number together ARE the stack. Typing a
            different number opens a different stack rather than renaming this
            one, which is why they sit above the lines and not among them. */}
        <div className="px-4 py-2.5 border-b border-border-light bg-bg-soft flex items-end gap-3 flex-wrap">
          <div>
            <label htmlFor="stack-created" className={`${TH} block px-0 pb-1`}>
              Stack Creation Date<Req />
            </label>
            <DateField id="stack-created" value={createdOn} max={maxDay}
                       onChange={setCreatedOn} className="w-[140px]" />
          </div>

          <div>
            <label htmlFor="stack-no" className={`${TH} block px-0 pb-1`}>
              Stack Number<Req />
            </label>
            <input
              id="stack-no"
              inputMode="numeric"
              maxLength={4}
              placeholder="414"
              className={`${BOX} w-[90px] text-center`}
              value={stackNo}
              onChange={(e) => setStackNo(e.target.value.replace(/[^0-9]/g, ""))}
            />
          </div>

          {/* ── which material ──────────────────────────────────────────
              Sits with the date and the number because it decides the shape
              of everything below it, not because it is a property of the ore.
              Locked once the stack exists: an ore stack keeps its figures on
              its lines and a COB stack on itself, so changing it would not
              relabel the stack, it would orphan whichever set it holds. */}
          <div>
            <label htmlFor="stack-material" className={`${TH} block px-0 pb-1`}>
              Material<Req />
            </label>
            <select
              id="stack-material"
              className={`${SEL} w-[200px]`}
              value={material}
              disabled={!mayEdit || Boolean(stackQ.data?.exists)}
              onChange={(e) => setMaterial(e.target.value)}
            >
              <option value="HG">HG &mdash; High Grade Ore</option>
              <option value="MG">MG &mdash; Medium Grade Ore</option>
              <option value="LG">LG &mdash; Low Grade Ore</option>
              <option value="COB">COB &mdash; Concentrate</option>
            </select>
          </div>

          {/* WHAT DESPATCH WILL BE MATCHED ON, shown as it is typed. The mine
              types the last four digits; the month letter and the two-digit
              year come off the creation date. Seeing it here is what stops a
              mis-keyed stack being discovered at reconciliation. */}
          <div className="pb-0.5">
            <span className={`${TH} block px-0 pb-1`}>Despatch Key</span>
            <span className="font-mono font-bold text-[15px] text-navy tracking-wider tabular-nums">
              {liveKey || "—"}
            </span>
          </div>

          <span className="text-[11px] text-txt-muted pb-1.5">
            {dayLabel(createdOn)}
          </span>

          {/* ── the stack's own tonnage, and the fetch it unlocks ────────
              It comes BEFORE the parcels are chosen because it is what
              divides among them. Choosing first and weighing afterwards
              leaves a table of blank quantities and no way to fill them. */}
          {!isCob && (
            <div className="pb-0.5">
              <label htmlFor="stack-qty" className={`${TH} block px-0 pb-1`}>
                Stack Quantity (MT)
              </label>
              <input id="stack-qty" inputMode="decimal" value={stackQty}
                     disabled={!mayEdit}
                     onChange={(e) => setStackQty(e.target.value)}
                     placeholder="total MT"
                     className={`${BOX} w-[130px]`} />
            </div>
          )}
          {!isCob && (
            <button type="button" disabled={!mayEdit || !qtyReady}
              onClick={() => { setRomOpen(true); setPicked(new Set()); }}
              title={qtyReady ? "List every ROM sample not yet stacked"
                              : "Type the stack's tonnage first"}
              className="mb-0.5 px-3 py-1.5 rounded bg-accent text-white text-[11px]
                         font-semibold inline-flex items-center gap-1.5
                         hover:bg-accent/90 disabled:opacity-40
                         disabled:cursor-not-allowed">
              <Download size={13} /> Fetch from ROM
            </button>
          )}
          {/* RE-DIVIDE, and it needs its own button because of the order the
              mine works in: fetch the ROM parcels, then add the shifting
              material that was carried over from the last stack, THEN split.
              At fetch time the shifting line's trips are not typed yet. */}
          {!isCob && rows.length > 0 && (
            <button type="button" disabled={!mayEdit || !qtyReady} onClick={resplit}
              title={qtyReady
                ? "Divide the stack quantity across every line, in proportion to trips"
                : "Type the stack's tonnage first"}
              className="mb-0.5 px-3 py-1.5 rounded border border-accent text-accent
                         text-[11px] font-semibold inline-flex items-center gap-1.5
                         hover:bg-accent/10 disabled:opacity-40
                         disabled:cursor-not-allowed">
              Split by trips
            </button>
          )}

          {tailReady && stackQ.data && (
            <span className={`ml-auto text-[10px] font-bold tracking-wider uppercase px-2 py-0.5 rounded border ${
              stackQ.data.exists
                ? "bg-blue-50 text-blue-700 border-blue-200"
                : "bg-bg-section text-txt-muted border-border"}`}>
              {stackQ.data.exists ? "Existing stack" : "New stack"}
            </span>
          )}
        </div>

        {/* ── has it shipped ───────────────────────────────────────────────
            Not a warning when it is absent. A stack built this week has not
            despatched yet and nothing is wrong with it; the line only appears
            once SAP has an answer. */}
        {despatch && (
          <div className="px-4 py-2 border-b border-border-light bg-green-50/60 flex items-center gap-3 flex-wrap text-[11px]">
            <Truck size={13} className="text-green-700" />
            <span className="font-semibold text-green-900">
              Despatched as {despatch.batch}
            </span>
            <span className="text-txt-secondary">
              {despatch.trips} trips · {formatIndian(despatch.qty_mt ?? 0, 3)} MT
              {despatch.first_out && ` · ${dayLabel(despatch.first_out)}`}
              {despatch.last_out && despatch.last_out !== despatch.first_out
                && ` to ${dayLabel(despatch.last_out)}`}
            </span>
          </div>
        )}

        <div className="px-4 py-3 space-y-3">
          {isCob ? (
          <>
          {/* ── the COB stack's own figures ──────────────────────
              There is no picker here and that is the point: concentrate did
              not come out of the pit, so there is no production date, no
              shift and no ROM parcel for a line to point at. The mine writes
              one line of figures for the whole stack and this is it. */}
          <div className="rounded border border-border-light bg-bg-soft">
            <div className="px-3 py-2 border-b border-border-light flex items-center gap-2">
              <span className={`${TH} px-0`}>Concentrate Stack</span>
              <span className="text-[11px] text-txt-secondary">
                the plant’s own product — one set of figures, no ROM lines
              </span>
            </div>

            <div className="px-3 py-3 flex items-end gap-3 flex-wrap">
              <div>
                <label htmlFor="cob-qty" className={`${TH} block px-0 pb-1`}>
                  Quantity (MT)<Req />
                </label>
                <input id="cob-qty" inputMode="decimal" placeholder="405.960"
                       className={`${BOX} w-[120px] text-right`}
                       value={cobQty} disabled={!mayEdit}
                       onChange={(e) => setCobQty(e.target.value)} />
              </div>
              <div>
                <label htmlFor="cob-cr" className={`${TH} block px-0 pb-1`}>
                  Cr<sub>2</sub>O<sub>3</sub> %<Req />
                </label>
                <input id="cob-cr" inputMode="decimal" placeholder="37.47"
                       className={`${BOX} w-[90px] text-right`}
                       value={cobCr} disabled={!mayEdit}
                       onChange={(e) => setCobCr(e.target.value)} />
              </div>
              <div>
                <label htmlFor="cob-feo" className={`${TH} block px-0 pb-1`}>
                  FeO %<Req />
                </label>
                <input id="cob-feo" inputMode="decimal" placeholder="26.55"
                       className={`${BOX} w-[90px] text-right`}
                       value={cobFeo} disabled={!mayEdit}
                       onChange={(e) => setCobFeo(e.target.value)} />
              </div>

              {/* COMPUTED, NEVER STORED. */}
              <div className="pb-0.5">
                <span className={`${TH} block px-0 pb-1`}>Cr/Fe Ratio</span>
                <span className="font-mono font-bold text-[15px] text-navy tabular-nums">
                  {cobRatio === null ? "\u2014" : cobRatio.toFixed(3)}
                </span>
              </div>

              <div>
                <label htmlFor="cob-moist" className={`${TH} block px-0 pb-1`}>
                  Moisture %
                </label>
                <input id="cob-moist" inputMode="decimal" placeholder="12.79"
                       className={`${BOX} w-[90px] text-right`}
                       value={cobMoist} disabled={!mayEdit}
                       onChange={(e) => setCobMoist(e.target.value)} />
              </div>
            </div>

            {/* NOT AN ERROR, AND NOT NOTHING. The save is allowed without it
                because the tonnage and the grade are real on the day; the
                consequence is named here rather than discovered on the
                accounting screen a month later. */}
            {!filled(cobMoist) && (
              <div className="px-3 pb-3 -mt-1">
                <p className="text-[11px] text-amber-700">
                  <span className="font-semibold">Without moisture this stack
                  carries no contained chromium.</span>{" "}
                  AMIRA will show its tonnage and grade and leave the metal
                  column empty, so the ROM Stack stage takes no part in the
                  balance. Add the lab figure when it comes and the stage
                  starts counting.
                </p>
              </div>
            )}
          </div>

          <p className="text-[9px] text-txt-secondary leading-relaxed">
            <span className="font-bold text-navy">A concentrate stack is
            stacked, not assembled.</span>{" "}
            It is the beneficiation plant’s product, so it has no ROM parcels
            behind it — no production date, no shift, nothing to fetch — and
            the four figures above are the whole stack rather than a line in
            it. The <span className="font-semibold">Stack Creation Date</span>
            {" "}still decides the despatch key’s month letter and year, and the
            key is still matched to SAP on the month, the year and the last
            four digits.{" "}
            <span className="font-semibold">COB is recorded, never inferred</span>
            {" "}— this stack runs at a grade a banding rule would read as
            low-grade ore, which is why the material is picked above rather
            than guessed from the assay. Cr/Fe ratio is computed from the two
            assays and is never stored.
          </p>
          </>
          ) : (
          <>
          {/* ── the backlog ───────────────────────────────────────────────
              Every ROM sample not yet on a stack, oldest first, fetched on
              request rather than a day at a time. A stack is built out of
              several days at once, and asking day by day meant the person
              had to already know which days they wanted -- the thing this
              list exists to tell them.

              A parcel LEAVES this list the moment it goes onto a stack, so
              the same ore cannot be built into two of them. That is the
              mine's rule of 12 Dec 2026, and it is enforced by the query,
              not by the person remembering. */}
          <div className="rounded border border-border-light bg-bg-soft">
            <div className="px-3 py-2 flex items-center gap-3 flex-wrap border-b border-border-light">
              <span className={`${TH} px-0`}>Unstacked ROM</span>
              {romOpen && unstackedQ.isFetching && (
                <Loader2 size={12} className="animate-spin text-txt-light" />
              )}
              {romOpen && unstackedQ.data && !unstackedQ.isFetching && (
                <span className="text-[11px] text-txt-secondary">
                  {offered.length} waiting ·{" "}
                  {formatIndian(unstackedQ.data.total_mt ?? 0, 3)} MT
                  {unstackedQ.data.from_date && (
                    <> · {dayLabel(unstackedQ.data.from_date)} to{" "}
                       {dayLabel(unstackedQ.data.to_date ?? "")}</>
                  )}
                </span>
              )}
              <button type="button" onClick={createStack}
                disabled={!mayEdit || chosenSamples.length === 0}
                className="ml-auto px-3 py-1.5 rounded bg-navy text-white text-[11px]
                           font-semibold inline-flex items-center gap-1.5
                           hover:bg-navy/90 disabled:opacity-40
                           disabled:cursor-not-allowed">
                <Plus size={13} />
                Create stack{chosenSamples.length ? ` (${chosenSamples.length})` : ""}
              </button>
            </div>

            <div className="px-3 py-2">
              {!romOpen ? (
                <p className="text-[11px] text-txt-muted">
                  Type the stack&apos;s total tonnage above, then{" "}
                  <span className="font-semibold text-navy">Fetch from ROM</span>{" "}
                  to list every parcel that has been produced and not yet stacked.
                </p>
              ) : unstackedQ.isLoading ? (
                <p className="text-[11px] text-txt-muted">Reading the ROM backlog…</p>
              ) : unstackedQ.isError ? (
                <p className="text-[11px] text-danger font-semibold">
                  The ROM backlog could not be read. Try the fetch again.
                </p>
              ) : offered.length === 0 ? (
                <p className="text-[11px] text-txt-muted">
                  Every ROM sample filed so far is already on a stack — there is
                  nothing waiting to be built.
                </p>
              ) : (
                <>
                <p className="text-[10.5px] text-txt-muted mb-1.5 leading-snug">
                  Tick what went onto this stack. The{" "}
                  <span className="font-semibold">Stack Quantity</span> you typed is
                  divided across them in proportion to their ROM tonnages, and every
                  share stays editable in the table below — you state the total, the
                  split is only worked out from it.
                </p>
                <div className="max-h-[260px] overflow-y-auto">
                <table className="w-full border-collapse">
                  <thead className="sticky top-0 bg-bg-soft">
                    <tr>
                      <th className={`${TH} w-[1%]`} />
                      <th className={`${TH} text-left`}>Date</th>
                      <th className={`${TH} text-left`}>Shift</th>
                      <th className={`${TH} text-left`}>Location</th>
                      {/* THE ROM TONNAGE IS SHOWN HERE AND NOT IN THE BOX.
                          It has to be visible -- it is what the parcels are
                          chosen by, and what the split is proportioned on.
                          What it never does now is land in the quantity box
                          on its own: that figure is a share of the total the
                          person typed. 29 of November 2026's 71 ROM rows were
                          a nominal trips x 10 that nobody measured, which is
                          why it may be read but not copied. */}
                      <th className={`${TH} text-right`}>ROM Qty</th>
                      <th className={`${TH} text-right`}>Cr<sub>2</sub>O<sub>3</sub>%</th>
                      <th className={`${TH} text-right`}>FeO%</th>
                      <th className={`${TH} text-right`}>mRL</th>
                      <th className={`${TH} text-right`}>This stack</th>
                    </tr>
                  </thead>
                  <tbody>
                    {offered.map((sm) => {
                      const at = chosenSamples.findIndex((c) => c.rom_id === sm.rom_id);
                      return (
                        <tr key={sm.rom_id}
                            className={`border-t border-border-light/70 ${
                              at >= 0 ? "bg-accent/5" : ""}`}>
                          <td className="py-1 pr-1">
                            <input type="checkbox" disabled={!mayEdit}
                              aria-label={`Select ${sm.location} ${sm.on_date} ${sm.shift}`}
                              checked={picked.has(sm.rom_id)}
                              onChange={(e) => setPicked((pr) => {
                                const n = new Set(pr);
                                if (e.target.checked) n.add(sm.rom_id);
                                else n.delete(sm.rom_id);
                                return n;
                              })} />
                          </td>
                          <td className="py-1 text-[12px] text-txt-primary whitespace-nowrap">
                            {dayLabel(sm.on_date)}
                          </td>
                          <td className="py-1 text-[12px] text-txt-secondary">{sm.shift}</td>
                          <td className="py-1 text-[12px] text-txt-primary">
                            {sm.location}
                            {/* Said BEFORE it is picked. The line takes the
                                sample's destination, so a COB parcel about to
                                go onto an ore stack is the one thing worth
                                seeing here -- the mine's rule is that it
                                never should. */}
                            {sm.destination === "COB" && (
                              <span className="ml-1.5 px-1 rounded text-[10px] font-bold
                                               bg-amber-100 text-amber-800">
                                COB
                              </span>
                            )}
                          </td>
                          <td className="py-1 text-right"><Fig v={sm.qty_mt} dp={3} /></td>
                          <td className="py-1 text-right"><Fig v={sm.cr2o3_pct} /></td>
                          <td className="py-1 text-right"><Fig v={sm.feo_pct} /></td>
                          <td className="py-1 text-right text-[12px] text-txt-secondary">
                            {sm.block_mrl || "—"}
                          </td>
                          {/* The share this parcel would carry, shown before
                              the stack is created rather than discovered in
                              the table afterwards. */}
                          <td className="py-1 text-right">
                            {at >= 0 ? (
                              <span className="font-mono tabular-nums text-[12px]
                                               font-bold text-navy">
                                {preview[at] || "—"}
                              </span>
                            ) : (
                              <span className="text-txt-light">—</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
                </div>
                </>
              )}
            </div>

            {/* ── shifting material ─────────────────────────────────────
                It was never filed as a ROM sample, so it can never appear
                in the list above. It still goes onto stacks, so it keeps a
                way in: a line typed in full. */}
            <div className="px-3 py-2 border-t border-border-light flex items-end gap-3 flex-wrap">
              <div>
                <label htmlFor="pick-date" className={`${TH} block px-0 pb-1`}>
                  Shifting material — date
                </label>
                <DateField id="pick-date" value={pickDate} max={maxDay}
                           onChange={setPickDate} className="w-[140px]" />
              </div>
              <div>
                <label htmlFor="pick-shift" className={`${TH} block px-0 pb-1`}>
                  Shift
                </label>
                <select id="pick-shift" className={`${SEL} w-[190px]`}
                        value={pickShift}
                        onChange={(e) => setPickShift(e.target.value)}>
                  {SHIFTS.filter(isShifting).map((sh) =>
                    <option key={sh} value={sh}>{sh}</option>)}
                </select>
              </div>
              <button type="button" onClick={addShifting}
                disabled={!mayEdit || !pickingShifting}
                className="px-3 py-1.5 rounded border border-border text-[11px]
                           font-semibold inline-flex items-center gap-1.5
                           hover:bg-bg-section disabled:opacity-40
                           disabled:cursor-not-allowed">
                <Plus size={13} /> Add a line to type
              </button>
              <span className="text-[10.5px] text-txt-muted pb-1.5">
                Shifting material is not a ROM sample — it is typed in full.
              </span>
            </div>
          </div>

          {/* ── what the stack has drawn on so far ─────────────────────────
              The picker above is used once per production day and shift, and
              a form that does not say so reads as though one stack came off
              one day. The mine's own stacks run to three days and ten lines. */}
          <div className="flex items-baseline gap-2 flex-wrap text-[11px]">
            {daysIn.length === 0 ? (
              <span className="text-txt-muted">
                Nothing added yet. Pick a production date and shift above, tick
                what went in, and add — then change the date and add again for
                each further day the stack was built from.
              </span>
            ) : (
              <>
                <span className={`${TH} px-0`}>In this stack</span>
                <span className="font-semibold text-navy">
                  {rows.length} line{rows.length === 1 ? "" : "s"} from{" "}
                  {daysIn.length} day{daysIn.length === 1 ? "" : "s"}
                </span>
                <span className="text-txt-secondary">
                  {daysIn.map((d) => dayLabel(d)).join(" · ")}
                </span>
                <span className="text-txt-muted">
                  — change the production date above and add again to draw on
                  another day.
                </span>
              </>
            )}
          </div>

          {/* ── what is in the stack ──────────────────────────────────────── */}
          <div className="overflow-x-auto">
            <table className="w-full border-collapse">
              <thead>
                <tr>
                  <th className={`${TH} text-left w-[110px]`} rowSpan={2}>Date<Req /></th>
                  <th className={`${TH} text-left w-[150px]`} rowSpan={2}>Shift<Req /></th>
                  <th className={`${TH} text-left min-w-[140px]`} rowSpan={2}>Location</th>
                  {/* Fetched from the sample with the grade, and overridable
                      here. It is the PARCEL's destination, not the stack's
                      material -- that is the header's material_type. */}
                  <th className={`${TH} text-left w-[100px]`} rowSpan={2}>Material Type</th>
                  {/* The block pair is tinted as one group, because it is one
                      person's work and arrives after everything to its left. */}
                  <th className={`${TH} text-center bg-amber-50 border-x border-amber-200`}
                      colSpan={3}>Block Model</th>
                  <th className={`${TH} text-right w-[95px]`} rowSpan={2}>
                    Cr<sub>2</sub>O<sub>3</sub>%<Req />
                  </th>
                  <th className={`${TH} text-right w-[95px]`} rowSpan={2}>FeO%<Req /></th>
                  <th className={`${TH} text-right w-[80px]`} rowSpan={2}>Ratio</th>
                  <th className={`${TH} text-right w-[85px]`} rowSpan={2}>%Moist</th>
                  <th className={`${TH} text-right w-[70px]`} rowSpan={2}
                      title="How many trips went into this line. The mine's book divides a stack's tonnage by these.">
                    Trips
                  </th>
                  <th className={`${TH} text-right w-[110px]`} rowSpan={2}>Quantity<Req /></th>
                  <th className={`${TH} w-[1%]`} rowSpan={2} />
                </tr>
                <tr>
                  <th className={`${TH} text-center w-[80px] bg-amber-50 border-l border-amber-200`}>mRL</th>
                  <th className={`${TH} text-center w-[165px] bg-amber-50`}>Block Number</th>
                  <th className={`${TH} text-center w-[95px] bg-amber-50 border-r border-amber-200`}>
                    Cr<sub>2</sub>O<sub>3</sub>%
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.length === 0 && (
                  <tr>
                    <td colSpan={13}
                        className="py-6 text-center text-[12px] text-txt-muted">
                      Nothing in this stack yet.
                    </td>
                  </tr>
                )}
                {rows.map((r) => {
                  const live = ratioOf(num(r.cr2o3_pct), num(r.feo_pct));
                  const shifting = isShifting(r.shift);
                  // Marked where it is. A complaint in the footer that says
                  // "Line 3" makes the reader count rows to find it.
                  const wrong = rowProblem.get(r.key);
                  return (
                    <tr key={r.key}
                        className={`border-t border-border-light/70 ${
                          wrong ? "bg-red-50/70" : ""}`}>
                      <td className="py-1.5 pr-1 text-[12px] font-mono tabular-nums text-txt-primary">
                        {dayLabel(r.on_date)}
                        {wrong && (
                          <span className="block font-sans text-[10.5px] font-semibold
                                           text-danger normal-case whitespace-normal
                                           max-w-[22ch] leading-snug mt-0.5">
                            {wrong.map((w) => w.replace(/^Line \d+: /, "")).join(" ")}
                          </span>
                        )}
                      </td>
                      <td className="py-1.5 pr-1">
                        <select className={SEL} disabled={!mayEdit} value={r.shift}
                                aria-label="Shift"
                                onChange={(e) => set(r.key, "shift", e.target.value)}>
                          {SHIFTS.map((s) => (
                            // A fetched line cannot become shifting material
                            // and a typed one cannot become a ROM shift: the
                            // first would claim a sample it is not, the second
                            // would need one it has not got.
                            <option key={s} value={s}
                                    disabled={isShifting(s) !== shifting}>
                              {s}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td className="py-1.5 pr-1">
                        <select className={SEL} disabled={!mayEdit}
                                aria-label="Location"
                                value={r.location_id}
                                onChange={(e) => {
                                  if (e.target.value === ADD_NEW) {
                                    setNewLocFor(r.key);
                                    setNewLoc("");
                                    return;
                                  }
                                  set(r.key, "location_id", e.target.value);
                                }}>
                          <option value="">Select…</option>
                          {options.map((o) => (
                            <option key={o.location_id} value={o.location_id}>
                              {o.name}{o.is_active ? "" : " (retired)"}
                            </option>
                          ))}
                          {mayEdit && <option value={ADD_NEW}>+ Add a location…</option>}
                        </select>
                      </td>
                      {/* Arrives filled in from the sample. Overtyping it marks
                          the line amended, exactly as overtyping a grade does,
                          so a line that disagrees with its sample is visible
                          without opening the sample. */}
                      <td className="py-1.5 pr-1">
                        <select className={`${SEL} ${r.destination === "COB"
                                     ? "border-amber-400 bg-amber-50 font-bold text-amber-800"
                                     : ""}`}
                                disabled={!mayEdit} aria-label="Material Type"
                                value={r.destination}
                                onChange={(e) =>
                                  set(r.key, "destination", e.target.value)}>
                          {DESTINATIONS.map((d) => (
                            <option key={d.value} value={d.value}>{d.label}</option>
                          ))}
                        </select>
                      </td>
                      <td className="py-1.5 pr-1 bg-amber-50/40 border-l border-amber-200">
                        {/* The placeholder no longer states a format, because
                            there is not one: the mine files '27', '13-8' and
                            '74-66', and Geology may write '>80'. An example
                            that looks like a rule is how the old numeric
                            check survived here after the server dropped it. */}
                        <input className={BOX} disabled={!mayEdit}
                               aria-label="Block mRL" placeholder="27, 13-8 or >80"
                               maxLength={MRL_MAX}
                               value={r.block_mrl}
                               onChange={(e) => set(r.key, "block_mrl", e.target.value)} />
                      </td>
                      {/* FETCHED WITH THE BENCH, AND OVERRIDABLE HERE for
                          the same reason the bench is: the person building
                          the stack is looking at the parcel. Changing it
                          trips the amended flag like any other override. */}
                      <td className="py-1.5 pr-1 bg-amber-50/40"
                          title={blockNumber(r) ?? undefined}>
                        <div className="flex items-center gap-[2px] font-mono text-[12px]">
                          <span className={`max-w-[58px] truncate tabular-nums ${
                                  r.block_mrl.trim() ? "text-txt-secondary"
                                                     : "text-txt-light italic"}`}
                                title={r.block_mrl.trim() || "Type the mRL first"}>
                            {r.block_mrl.trim() || "mRL"}
                          </span>
                          {(["block_x", "block_y", "block_z"] as const).map((k, i) => (
                            <Fragment key={k}>
                              <span className="text-txt-light">-</span>
                              <input className={`${BOX} px-1 text-center`}
                                     disabled={!mayEdit}
                                     aria-label={`Block number ${"xyz"[i]}`}
                                     placeholder={"xyz"[i]}
                                     value={r[k]}
                                     onChange={(e) => set(r.key, k, e.target.value)} />
                            </Fragment>
                          ))}
                        </div>
                      </td>
                      <td className="py-1.5 pr-1 bg-amber-50/40 border-r border-amber-200">
                        <input className={BOX} disabled={!mayEdit}
                               aria-label="Block Cr2O3 percent"
                               value={r.block_cr2o3_pct}
                               onChange={(e) => set(r.key, "block_cr2o3_pct", e.target.value)} />
                      </td>
                      <td className="py-1.5 pr-1">
                        <input className={BOX} disabled={!mayEdit}
                               aria-label="Cr2O3 percent" value={r.cr2o3_pct}
                               onChange={(e) => set(r.key, "cr2o3_pct", e.target.value)} />
                      </td>
                      <td className="py-1.5 pr-1">
                        <input className={BOX} disabled={!mayEdit}
                               aria-label="FeO percent" value={r.feo_pct}
                               onChange={(e) => set(r.key, "feo_pct", e.target.value)} />
                      </td>
                      <td className="py-1.5 pr-1 text-right">
                        {/* Computed, never typed. The workbook types it and
                            carries typing slips -- one row reads 2.79 where
                            the chemistry gives 1.86. */}
                        <Fig v={live} dp={3} />
                      </td>
                      <td className="py-1.5 pr-1">
                        <input className={BOX} disabled={!mayEdit}
                               aria-label="Moisture percent" value={r.moisture_pct}
                               onChange={(e) => set(r.key, "moisture_pct", e.target.value)} />
                      </td>
                      {/* TRIPS, AND IT IS NOT SAVED. It exists so the stack's
                          tonnage can be divided the way the mine's own book
                          divides it. Prefilled from the ROM sample; on a
                          shifting-material line there is no sample, so the
                          person types the count off the book. */}
                      <td className="py-1.5 pr-1">
                        <input className={BOX} disabled={!mayEdit}
                               inputMode="decimal"
                               aria-label="Trips" value={r.trips}
                               placeholder={r.rom_id === null ? "trips" : ""}
                               onChange={(e) => set(r.key, "trips", e.target.value)} />
                      </td>
                      <td className="py-1.5 pr-1">
                        <input className={BOX} disabled={!mayEdit}
                               aria-label="Quantity" value={r.qty_mt}
                               onChange={(e) => set(r.key, "qty_mt", e.target.value)} />
                      </td>
                      <td className="py-1.5 pl-1 text-right whitespace-nowrap">
                        {r.amended && (
                          <span title="A figure here no longer matches the ROM sample it came from"
                                className="mr-1 text-[9px] font-bold uppercase tracking-wider
                                           text-amber-700">
                            amended
                          </span>
                        )}
                        <button type="button" onClick={() => dropRow(r.key)}
                                disabled={!mayEdit} aria-label="Remove line"
                                className="p-1 rounded text-txt-light hover:text-danger
                                           hover:bg-red-50 disabled:opacity-30">
                          <Trash2 size={13} />
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
              {rows.length > 0 && (
                <tfoot>
                  <tr className="border-t-2 border-border bg-bg-section">
                    <td className={`${TH} text-left`} colSpan={4}>Wet &amp; Avg.</td>
                    <td className="py-1.5 pr-1 text-right bg-amber-50/60 border-l border-amber-200">—</td>
                    {/* A block number is a name, and names do not add up. */}
                    <td className="py-1.5 pr-1 bg-amber-50/60">—</td>
                    <td className="py-1.5 pr-1 text-right bg-amber-50/60 border-r border-amber-200">
                      <Fig v={totals.block} strong />
                    </td>
                    <td className="py-1.5 pr-1 text-right"><Fig v={totals.cr2o3} strong /></td>
                    <td className="py-1.5 pr-1 text-right"><Fig v={totals.feo} strong /></td>
                    <td className="py-1.5 pr-1 text-right"><Fig v={totals.ratio} dp={3} strong /></td>
                    <td className="py-1.5 pr-1 text-right"><Fig v={totals.moisture} strong /></td>
                    {/* The trip count the tonnage beside it was divided by.
                        Blank on a reopened stack, where the quantities are
                        already settled and nothing was re-divided. */}
                    <td className="py-1.5 pr-1 text-right">
                      <Fig v={totals.trips} dp={0} strong />
                    </td>
                    {/* Marked, not hidden. Hiding the running sum would take
                        away the one figure the person is watching as they
                        type; printing it unmarked claims the stack is
                        complete when a line still has no tonnage. */}
                    <td className="py-1.5 pr-1 text-right whitespace-nowrap">
                      <Fig v={totals.qty} dp={3} strong />
                      {totals.partial && (
                        <span className="ml-1 text-[10px] font-semibold text-warning"
                              title="So far. One or more lines have no quantity yet, so this is not the stack's total.">
                          so&nbsp;far
                        </span>
                      )}
                    </td>
                    <td />
                  </tr>
                </tfoot>
              )}
            </table>
          </div>

          {/* ── adding a location, asked for from the dropdown ─────────────── */}
          {newLocFor && (
            <div className="flex items-center gap-2 p-2 rounded bg-bg-soft border border-border">
              <input autoFocus className={`${SEL} max-w-xs text-left`}
                     placeholder="New location name"
                     value={newLoc}
                     onChange={(e) => setNewLoc(e.target.value)}
                     onKeyDown={(e) => {
                       if (e.key === "Enter") void addLocation(newLocFor);
                       if (e.key === "Escape") setNewLocFor(null);
                     }} />
              <button type="button" onClick={() => void addLocation(newLocFor)}
                      disabled={addingLoc || !newLoc.trim()}
                      className="px-2.5 py-1 rounded bg-accent text-white text-[11px]
                                 font-semibold inline-flex items-center gap-1
                                 disabled:opacity-40">
                {addingLoc ? <Loader2 size={12} className="animate-spin" />
                           : <Check size={12} />}
                Add
              </button>
              <button type="button" onClick={() => setNewLocFor(null)}
                      className="px-2.5 py-1 rounded border border-border text-[11px]
                                 text-txt-secondary hover:bg-bg-section">
                Cancel
              </button>
            </div>
          )}

          {/* ── what the screen is doing, said once ────────────────────────── */}
          <p className="text-[9px] text-txt-secondary leading-relaxed">
            <span className="font-bold text-navy">Two dates, and they are not the
            same date.</span>{" "}
            The <span className="font-semibold">Stack Creation Date</span> is when the
            stack was made, and the despatch key&apos;s month letter and year come from
            it — a stack built in October out of October and November ore is an October
            stack. The <span className="font-semibold">Production Date</span> beside the
            shift is what went in, and one stack routinely spans three days.{" "}
            <span className="font-semibold">The key is seven characters and the SAP
            batch is ten</span> — the four digits in between vary per stack and cannot
            be derived, so despatch is matched on the month letter, the year and the
            last four digits, which is unique across every batch ever despatched.
            <span className="font-semibold">What the parcel is, is fetched; what it
            measured, is typed.</span> The production date, Location, Material Type and
            Block Model (mRL, block number and its Cr<sub>2</sub>O<sub>3</sub>) come
            across from the day-wise ROM entry. The shift,{" "}
            Cr<sub>2</sub>O<sub>3</sub>%, FeO%, moisture and quantity are filled in
            here — the day-wise figure is the day&apos;s analysis, this one is the
            stack&apos;s own, and a fetched assay would make a reading nobody took look
            taken. A fetched figure changed here is marked{" "}
            <span className="font-semibold">amended</span> so the two screens differing
            is explained rather than discovered. Ratio and the Wet &amp; Avg. line are
            computed from the lines and are never stored.
          </p>
          </>
          )}
        </div>

        {/* ── footer ────────────────────────────────────────────────────── */}
        <div className="px-4 py-3 border-t border-border-light flex items-center gap-3 flex-wrap">
          {error && (
            <span className="text-[11px] text-danger font-semibold inline-flex items-center gap-1.5">
              <AlertTriangle size={13} /> {error}
            </span>
          )}
          {/* A div, not a span: the list below is block content, and a <ul>
              inside a <span> is invalid nesting that React warns on. */}
          {!error && problems.length > 0 && mayEdit && (
            <div className="text-[11px] text-amber-700 font-semibold">
              {problems.length === 1 ? problems[0].text : (
                <>
                  {/* Say which kind they are. "6 things to fix" on a stack
                      whose lines are merely waiting to be typed reads as six
                      mistakes; most of the time nothing is wrong yet. */}
                  {problems.every((pb) => pb.kind === "blank")
                    ? `${problems.length} things still to fill in:`
                    : problems.every((pb) => pb.kind === "wrong")
                      ? `${problems.length} things to fix before this can be saved:`
                      : `${problems.filter((pb) => pb.kind === "wrong").length} to fix and `
                        + `${problems.filter((pb) => pb.kind === "blank").length} still to fill in:`}
                  <ul className="list-disc ml-4 mt-0.5 font-normal">
                    {problems.map((pb, n) => <li key={n}>{pb.text}</li>)}
                  </ul>
                </>
              )}
            </div>
          )}
          {!error && !problem && done && (
            <span className="text-[11px] text-green-700 font-semibold inline-flex items-center gap-1.5">
              <Check size={13} /> {done}
            </span>
          )}
          {!mayEdit && stackQ.data && (
            <span className="text-[11px] text-txt-muted">
              You can read the stacks but not build one.
            </span>
          )}

          <div className="ml-auto flex items-center gap-2">
            <button type="button" onClick={onClose}
              className="px-3 py-1.5 rounded border border-border text-[12px]
                         text-txt-secondary hover:bg-bg-section">
              {inline ? "Cancel" : "Close"}
            </button>
            <button
              type="button"
              onClick={() => void submit()}
              disabled={!mayEdit || saving || Boolean(problem)}
              className="px-4 py-1.5 rounded bg-accent text-white text-[12px] font-semibold
                         inline-flex items-center gap-1.5 hover:bg-accent/90
                         disabled:opacity-40 disabled:cursor-not-allowed"
            >
              {saving ? <Loader2 size={13} className="animate-spin" />
                      : <Save size={13} />}
              Submit
            </button>
          </div>
        </div>
    </FormShell>
  );
}
