"use client";
/**
 * Equipment Registry.
 *
 * Opens with the machines that are transmitting telematics nobody can attribute
 * to anything, because clearing that list IS the task — 42 machines currently
 * send data under names no register claims. Registering from one of those rows
 * carries the telematics name across, so the common path never involves typing
 * a code twice and then wondering why the join does not work.
 */
import { matchesSearch } from "@/lib/search";
import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Building2, Check, CheckSquare, ChevronDown, ChevronRight, CircleSlash, Cpu, Download, Gauge, Layers, LayoutGrid, Link2, Loader2, MessageSquare, Plus, Radio, Rows3, Search, SlidersHorizontal, Tag, Trash2, X, Zap,
} from "lucide-react";
import api from "@/lib/api";
import ColumnFilter, {
  optionsFrom, matches, SortHeader, type SortDir,
} from "./ColumnFilter";
import CommentThread from "@/components/comments/CommentThread";
import {
  TagChips, TagEditor, TagManager, useTagCatalogue, type AssetTag,
} from "./AssetTags";
import { useAuth } from "@/contexts/useAuth";
import AssetForm from "./AssetForm";
import Dialog from "./Dialog";
import { toCsv, download } from "./spreadsheet";
import { ago as changedWhen, exactly as changedExactly } from "./when";
import {
  Alert, Button, Card, CardHeader, Chip, EmptyRow, StatBar, Td, Th, TONE_DOT,
  inputClass, type Tone,
} from "./ui";

interface Summary {
  assets: number; assets_active: number; aliases: number; asset_types: number;
  people: number; organisations: number; events: number;
}
interface Asset {
  asset_id: number; asset_ref?: string | null; fleet_code: string; nickname?: string | null;
  registration_no: string | null; make: string | null; model: string | null;
  ownership: string; status: string; asset_type: string; category: string;
  propulsion?: string | null; fuel_type?: string | null;
  owner: string | null; alias_count: number; alias_systems: string | null;
  /** The register has always sent this and the screen never read it, which
   *  is part of why nobody noticed 63 machines had none. */
  department?: string | null;
  version?: number; approval_status?: string;
  updated_at?: string | null; created_at?: string | null;
  last_changed_by?: string | null; last_changed_name?: string | null;
  /** What the mine calls it — new, hired, carrying a breaker. Several at
   *  once, which is why it is a list and not a column. */
  tags?: AssetTag[] | null;
}
interface Identity { asset_identity_id: number; system: string; external_code: string }
interface Unmapped {
  vehicle_desc: string; feed: string; rows_: number; last_seen: string;
  days_silent: number | null;
  suggested_asset_id: number | null; suggested_fleet_code: string | null;
  suggested_nickname: string | null; suggested_reason: string | null;
}
interface FeedHealth {
  feeds: { feed: string; rows_: number; names: number; last_seen: string; days_silent: number | null }[];
  days_silent: number | null;
}

/** Approval state is separate from operating state — a machine can be running
    while its record is still awaiting review. */
const APPROVAL_TONE: Record<string, Tone> = {
  DRAFT: "slate", SUBMITTED: "amber", SENT_BACK: "rose", APPROVED: "emerald",
};

/** Who changed it, by name where the employee master knows one. IMPORT and
 *  other non-people keep the id they were recorded under. */
function changedBy(a: Asset): string {
  return (a.last_changed_name || a.last_changed_by || "").trim();
}

const STATUS_TONE: Record<string, Tone> = {
  ACTIVE: "emerald", MAINTENANCE: "amber", STANDBY: "sky", IDLE: "slate",
  OFF_ROAD: "amber", CANNIBALISED: "violet", SCRAPPED: "rose", DISPOSED: "rose",
};

/** How each stage is said out loud. */
const STAGE_LABEL: Record<string, string> = {
  ACTIVE: "Working", MAINTENANCE: "In workshop", STANDBY: "Standby",
  IDLE: "Idle", OFF_ROAD: "Off road", CANNIBALISED: "Cannibalised",
  SCRAPPED: "Scrapped", DISPOSED: "Disposed",
};

/** Still part of the working fleet. A scrapped tipper is a record, not a
 *  machine, and it should not be the first thing on the register — three of
 *  them sat at the top of the list purely because their codes begin with A. */
const IN_SERVICE = ["ACTIVE", "MAINTENANCE", "STANDBY", "IDLE"];

/** Everything that is no longer part of the working fleet. The register opens
 *  without these, and the count of them is the difference between "130
 *  machines" and "123 on the list" — a gap that went unexplained until it was
 *  given its own figure. */
const RETIRED = ["OFF_ROAD", "CANNIBALISED", "SCRAPPED", "DISPOSED"];

/** Sorting by status alphabetically puts Cannibalised above Working, which is
 *  nobody's idea of order. The useful order is how far through its life a
 *  machine is. */
const STAGE_RANK: Record<string, number> = {
  ACTIVE: 0, MAINTENANCE: 1, STANDBY: 2, IDLE: 3,
  OFF_ROAD: 4, CANNIBALISED: 5, SCRAPPED: 6, DISPOSED: 7,
};

const STATUS_VIEWS: { id: string; label: string }[] = [
  { id: "IN_SERVICE", label: "In service" },
  { id: "", label: "All machines" },
  { id: "ACTIVE", label: "Working" },
  { id: "MAINTENANCE", label: "In workshop" },
  { id: "STANDBY", label: "Standby" },
  { id: "IDLE", label: "Idle" },
  { id: "OFF_ROAD", label: "Off road" },
  { id: "CANNIBALISED", label: "Cannibalised" },
  { id: "SCRAPPED", label: "Scrapped" },
  { id: "DISPOSED", label: "Disposed" },
];

/** Equipment categories get their own hue so a long register stays scannable. */
const CATEGORY_TONE: Record<string, Tone> = {
  EXCAVATION: "violet", HAULAGE: "sky", DRILLING: "indigo", DOZING: "teal",
  GRADING: "emerald", LIFTING: "amber", WATER: "sky", PUMP: "teal",
  SUPPORT: "slate", LIGHTING: "amber", LMV: "slate", OTHER: "slate",
};

export interface StageRow {
  stage_id: number; code: string; label: string; sort_order: number;
  is_active: boolean; in_fleet: boolean; in_service: boolean;
  on_sheet: boolean; can_deploy: boolean; expects_return: boolean;
  needs_dispose_right: boolean; is_system: boolean; machines?: number;
}

/** The stage list as the mine maintains it (migration 206), with the constants
 *  above as the fallback until it loads — or if it cannot be read at all.
 *  Falling back to an empty list would make every machine look retired. */
export function useStageMaster() {
  const [rows, setRows] = React.useState<StageRow[]>([]);
  const load = React.useCallback(() => {
    api.get("/minehub/stages")
      .then((r) => setRows(r.data?.stages ?? []))
      .catch(() => setRows([]));
  }, []);
  React.useEffect(() => { load(); }, [load]);

  return React.useMemo(() => {
    const live = rows.filter((r) => r.is_active);
    const inService = live.length
      ? live.filter((r) => r.in_service).map((r) => r.code) : IN_SERVICE;
    const retired = live.length
      ? live.filter((r) => !r.in_fleet).map((r) => r.code) : RETIRED;
    const label: Record<string, string> = { ...STAGE_LABEL };
    const rank: Record<string, number> = { ...STAGE_RANK };
    live.forEach((r, i) => { label[r.code] = r.label; rank[r.code] = i; });
    const views = live.length
      ? [{ id: "IN_SERVICE", label: "In service" }, { id: "", label: "All machines" },
         ...live.map((r) => ({ id: r.code, label: r.label }))]
      : STATUS_VIEWS;
    return { rows, live, inService, retired, label, rank, views, reload: load };
  }, [rows, load]);
}

/** One place that knows what each stage selection means, because three
 *  separate copies of the same two lines is how "retired" ends up filtering
 *  the table and not the filter menus. The two lists come from the master
 *  now, so a stage the mine adds is filtered correctly without a code change. */
function atStage(a: { status: string }, stage: string,
                 inService: string[], retired: string[]): boolean {
  if (stage === "IN_SERVICE") return inService.includes(a.status);
  if (stage === "RETIRED") return retired.includes(a.status);
  if (stage) return a.status === stage;
  return true;
}

type SortKey = "machine" | "type" | "makemodel" | "owner" | "linked"
             | "changed" | "status";

/**
 * Who owns a machine, decided once.
 *
 * The cell used to read `a.owner ?? "Hired"`, so a hired machine whose owner
 * was never recorded displayed a confident "Hired" — a word that repeats the
 * Ownership column and answers nothing. Worse, the Owner filter was built
 * from the raw owner field, which is null on every machine BAL owns: the menu
 * listed three contractors totalling 17 rows out of 123 and offered no way to
 * ask for our own machines at all.
 *
 * Cell, filter menu, sort and grouping now all read this, so the thing you can
 * see is the thing you can filter to.
 */
function ownerOf(a: Asset): { value: string; missing: boolean } {
  if (a.ownership !== "HIRED") return { value: "BAL", missing: false };
  const name = (a.owner ?? "").trim();
  return name ? { value: name, missing: false }
              : { value: "Hired, owner not recorded", missing: true };
}

/** SCREAMING_SNAKE is how the database says it and not how anybody reads it. */
function titleCase(v: string): string {
  return v.replace(/_/g, " ").toLowerCase().replace(/^./, (c) => c.toUpperCase());
}

interface Section { key: string; label: string; tone: Tone; rows: Asset[] }

type GroupKey = "" | "category" | "asset_type" | "status" | "owner" | "make"
              | "propulsion" | "approval_status";

const GROUPS: { id: GroupKey; label: string }[] = [
  { id: "category",       label: "Category" },
  { id: "asset_type",     label: "Type" },
  { id: "status",         label: "Stage" },
  { id: "owner",          label: "Owner" },
  { id: "make",           label: "Make" },
  { id: "propulsion",     label: "Electric or not" },
  { id: "approval_status", label: "Approval" },
];

/** A stable hue per value, so the same contractor is the same colour every
 *  time the page is opened and a grouped list stays scannable. Categories and
 *  stages have meanings attached to their colours already and keep them. */
const HUES: Tone[] = ["violet", "indigo", "teal", "sky", "amber", "emerald", "rose"];
function hueFor(value: string): Tone {
  const h = [...value].reduce((a, c) => a + c.charCodeAt(0), 0);
  return HUES[h % HUES.length];
}

/** Which heading a machine falls under, said the way a person would say it. */
function groupOf(a: Asset, key: GroupKey): { value: string; tone: Tone } {
  switch (key) {
    case "category":
      return { value: titleCase(a.category || "Uncategorised"),
               tone: CATEGORY_TONE[a.category] ?? "slate" };
    case "asset_type":
      return { value: a.asset_type || "No type set", tone: hueFor(a.asset_type || "") };
    case "status":
      return { value: STAGE_LABEL[a.status] ?? titleCase(a.status),
               tone: STATUS_TONE[a.status] ?? "slate" };
    case "owner": {
      const { value, missing } = ownerOf(a);
      return { value,
               tone: missing ? "rose" : value === "BAL" ? "slate" : hueFor(value) };
    }
    case "make":
      return { value: a.make || "Make not recorded", tone: hueFor(a.make || "") };
    case "propulsion":
      return a.propulsion === "EV" ? { value: "Electric", tone: "emerald" }
           : a.propulsion === "HYBRID" ? { value: "Hybrid", tone: "sky" }
           : { value: "Diesel and the rest", tone: "slate" };
    case "approval_status":
      return { value: titleCase(a.approval_status || "Unknown"),
               tone: APPROVAL_TONE[a.approval_status ?? ""] ?? "slate" };
    default:
      return { value: "", tone: "slate" };
  }
}

/** What each column sorts on, and what the two directions are called there.
 *  "A to Z" on a date column is the reason people click sort twice. */
const SORT_WORDS: Record<SortKey, [string, string]> = {
  machine:   ["A to Z", "Z to A"],
  type:      ["A to Z", "Z to A"],
  makemodel: ["A to Z", "Z to A"],
  owner:     ["A to Z", "Z to A"],
  linked:    ["Fewest links first", "Most links first"],
  changed:   ["Oldest first", "Changed most recently"],
  status:    ["Working first", "Scrapped first"],
};

/** Notes on a machine, on the row rather than inside it.
 *
 *  An open note is amber: somebody asked for something and nobody has closed
 *  it. Once they are all closed the badge stays, in grey, because "this
 *  machine has been talked about" is itself worth seeing before you expand.
 *  Unread is marked with a dot rather than a second number -- two numbers on
 *  a badge this size is a puzzle, not a signal. */
function NoteBadge({ count, onOpen }: {
  count?: { total: number; open: number; unread: number };
  onOpen: () => void;
}) {
  if (!count?.total) return null;
  const open = count.open > 0;
  return (
    <button
      onClick={onOpen}
      title={`${count.total} note${count.total === 1 ? "" : "s"}`
             + (count.open ? `, ${count.open} still open` : "")
             + (count.unread ? `, ${count.unread} you have not read` : "")}
      className={`mt-1 inline-flex items-center gap-1 rounded-full px-2 py-0.5
                  text-[10.5px] font-semibold ring-1 transition-colors
                  ${open ? "bg-amber-bg ring-amber-ring text-amber hover:bg-amber/15"
                         : "bg-slate-bg ring-slate-ring text-slate hover:bg-slate/15"}`}>
      <MessageSquare className="w-3 h-3" />
      {open ? `${count.open} open` : count.total}
      {count.unread > 0 && (
        <span className="w-1.5 h-1.5 rounded-full bg-rose" aria-label="unread" />
      )}
    </button>
  );
}

export default function EquipmentPanel({ addOpen, onAddOpenChange, onFormOpenChange, onChanged }: {
  addOpen?: boolean; onAddOpenChange?: (v: boolean) => void;
  /** The registration sheet is on screen — editing counts, not just adding. */
  onFormOpenChange?: (v: boolean) => void;
  onChanged?: () => void;
}) {
  const can = useAuth((s) => s.can);
  const mayManage = can("platform.registry.manage");

  const [summary, setSummary] = useState<Summary | null>(null);
  const [assets, setAssets] = useState<Asset[]>([]);
  /* How many notes each machine carries, and whether any are new to me.
     The register is the only place notes are written, and until this badge
     existed a machine with three open modification requests looked exactly
     like one nobody had ever said anything about -- so the one person using
     the feature was writing into a row nobody had reason to expand. */
  const [notes, setNotes] = useState<Record<string,
    { total: number; open: number; unread: number }>>({});
  const [unmapped, setUnmapped] = useState<Unmapped[]>([]);
  const [feedHealth, setFeedHealth] = useState<FeedHealth | null>(null);
  //: Which machine each queued name will be linked to. Seeded from the
  //: server's suggestion, overridable per row, so a disagreement costs one
  //: dropdown rather than abandoning the queue.
  const [linkTo, setLinkTo] = useState<Record<string, number | null>>({});
  const [linking, setLinking] = useState(false);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [expanded, setExpanded] = useState<number | null>(null);
  const [propulsion, setPropulsion] = useState("");
  /** Labels the register is narrowed to. Several narrow rather than widen:
   *  NEW and CRUSHER means the new machines carrying a crusher, which is
   *  what somebody ticking both actually wants. */
  const [tagFilter, setTagFilter] = useState<string[]>([]);
  const [labelsOpen, setLabelsOpen] = useState(false);
  const catalogue = useTagCatalogue();
  // The register opens on the machines that still work. Everything ever
  // registered is one click away, but a list that leads with four scrapped
  // lorries is a list people stop trusting to show them the fleet.
  const [stage, setStage] = useState("IN_SERVICE");
  const M = useStageMaster();
  const [stageAdmin, setStageAdmin] = useState(false);
  // Every column filters, and they narrow together: type Excavator and owner
  // DASHMESH is a question somebody actually asks, and answering it with two
  // separate screens is how people go back to the spreadsheet.
  // Category, fuel and approval have no column of their own — eight columns
  // is already a wide table — but they are three of the questions people
  // actually arrive with: what haulage have we got, what still runs on
  // diesel, what is sitting in draft. They get a toolbar instead.
  const [by, setBy] = useState({ type: "", owner: "", make: "", model: "",
                                 linked: "", category: "", fuel: "", approval: "" });
  // The server hands the list over in fleet-code order, so that is what the
  // table claims to be doing until somebody says otherwise.
  const [sort, setSort] = useState<{ key: SortKey; dir: SortDir }>(
    { key: "machine", dir: "asc" });
  const sortBy = (key: SortKey) => (dir: SortDir) => setSort({ key, dir });
  // A table is the right shape for comparing a column down the page; cards are
  // the right shape for reading one machine at a time, and for a phone, where
  // eight columns become a horizontal scroll nobody performs.
  const [view, setView] = useState<"table" | "cards">("table");
  // Clicking the unregistered figure should take you to the unregistered list,
  // not merely inform you that it exists.
  const queue = React.useRef<HTMLDivElement>(null);
  // Which machines are picked out. Kept as ids rather than as rows, so a
  // selection survives the list being re-sorted, re-filtered or reloaded.
  const [picked, setPicked] = useState<Set<number>>(new Set());
  // Where the last click landed, so shift-click can mean "and everything
  // between", which is what anybody who has used a list expects it to mean.
  const anchor = React.useRef<number | null>(null);
  const set = (k: keyof typeof by) => (v: string) => setBy((b) => ({ ...b, [k]: v }));
  const clearAll = () => {
    setBy({ type: "", owner: "", make: "", model: "", linked: "",
            category: "", fuel: "", approval: "" });
    setStage("IN_SERVICE"); setPropulsion(""); setQuery("");
  };

  // What the list is cut into. Separate from sorting: sorting decides the
  // order of 123 rows, grouping decides how many lists there are.
  const [group, setGroup] = useState<GroupKey>("");

  // Hybrids count as electric here. A fleet that is going electric is asked
  // "how far along are we", and a machine that runs on a battery half the time
  // is part of the answer rather than neither.
  // How many the current view is leaving out, so the count in the title is
  // never quietly wrong about the size of the fleet.
  const hidden = React.useMemo(
    () => (stage === "IN_SERVICE"
      ? assets.filter((a) => !M.inService.includes(a.status)).length : 0),
    [assets, stage, M.inService]);

  const inService = React.useMemo(
    () => assets.filter((a) => M.inService.includes(a.status)).length,
    [assets, M.inService]);
  const retired = React.useMemo(
    () => assets.filter((a) => M.retired.includes(a.status)).length,
    [assets, M.retired]);

  // Built from the rows the other filters leave, so the menus never offer a
  // value that would return nothing — picking a make and finding an empty
  // table is the moment somebody decides the filter is broken.
  const pool = React.useMemo(
    () => assets.filter((a) => atStage(a, stage, M.inService, M.retired)),
    [assets, stage]);

  const menus = React.useMemo(() => ({
    type: optionsFrom(pool, (a) => a.asset_type, (v) => v, "No type set"),
    category: optionsFrom(pool, (a) => a.category, titleCase, "Uncategorised"),
    fuel: optionsFrom(pool, (a) => a.fuel_type, titleCase, "Not recorded"),
    approval: optionsFrom(pool, (a) => a.approval_status, titleCase, null),
    // Derived, not raw: every machine has an owner in the sense people mean,
    // and the ones whose contractor is missing are worth being able to list.
    owner: optionsFrom(pool, (a) => ownerOf(a).value, (v) => v, null),
    make: optionsFrom(pool, (a) => a.make),
    model: optionsFrom(pool, (a) => a.model),
    linked: [
      { value: "LINKED", label: "Linked to another system",
        count: pool.filter((a) => a.alias_count).length },
      { value: "NONE", label: "Not linked yet",
        count: pool.filter((a) => !a.alias_count).length },
    ],
  }), [pool]);

  const narrowed = Boolean(by.type || by.owner || by.make || by.model
    || by.linked || by.category || by.fuel || by.approval
    || propulsion || tagFilter.length || query.trim() || stage !== "IN_SERVICE");

  const evCount = React.useMemo(
    () => assets.filter((a) => a.propulsion === "EV" || a.propulsion === "HYBRID").length,
    [assets]);

  const [identities, setIdentities] = useState<Identity[]>([]);
  const [prefill, setPrefill] = useState<{ fleet_code?: string; telematics_code?: string }>({});
  const [editingId, setEditingId] = useState<number | null>(null);
  // Forty-two rows of telematics names is a queue, not a reading list. It opens
  // showing enough to judge the size of the job.
  const [allUnmapped, setAllUnmapped] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [s, a, u, h] = await Promise.all([
        api.get("/minehub/summary"),
        api.get("/minehub/assets"),
        api.get("/minehub/unmapped-telematics"),
        api.get("/minehub/telematics-feed-health"),
      ]);
      setSummary(s.data); setAssets(a.data ?? []); setFeedHealth(h.data ?? null);
      const rows: Unmapped[] = u.data ?? [];
      setUnmapped(rows);
      setLinkTo(Object.fromEntries(rows.map((r) => [r.vehicle_desc, r.suggested_asset_id])));
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setError(d ?? "Could not reach the platform database.");
    } finally { setLoading(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);

  // Whether the registration sheet is on screen. Declared with the other hooks
  // rather than beside the branch that uses it: a hook placed after an early
  // return runs on some renders and not others, and React counts them.
  const formOpen = Boolean(addOpen || editingId);
  useEffect(() => { onFormOpenChange?.(formOpen); }, [formOpen, onFormOpenChange]);
  useEffect(() => {
    if (!notice) return;
    const t = setTimeout(() => setNotice(null), 4000);
    return () => clearTimeout(t);
  }, [notice]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return assets.filter((a) => {
      if (!atStage(a, stage, M.inService, M.retired)) return false;
      if (!matches(a.asset_type, by.type)) return false;
      if (!matches(a.category, by.category)) return false;
      if (!matches(a.fuel_type, by.fuel)) return false;
      if (!matches(a.approval_status, by.approval)) return false;
      if (by.owner && ownerOf(a).value !== by.owner) return false;
      if (!matches(a.make, by.make)) return false;
      if (!matches(a.model, by.model)) return false;
      if (by.linked === "LINKED" && !a.alias_count) return false;
      if (by.linked === "NONE" && a.alias_count) return false;
      if (propulsion === "EV" && a.propulsion !== "EV" && a.propulsion !== "HYBRID") return false;
      if (propulsion === "NON_EV" && a.propulsion === "EV") return false;
      if (tagFilter.length) {
        const worn = new Set((a.tags ?? []).map((t) => t.code));
        if (!tagFilter.every((c) => worn.has(c))) return false;
      }
      if (!q) return true;
      return matchesSearch(q, [a.fleet_code, a.nickname, a.registration_no, a.make, a.model, a.asset_type]);
    });
  }, [assets, query, propulsion, tagFilter, stage, by]);

  // Ordered after filtering, so the sort applies to what is on screen rather
  // than to a list most of which is not.
  const sorted = useMemo(() => {
    const dir = sort.dir === "asc" ? 1 : -1;
    const keyOf = (a: Asset): string | number => {
      switch (sort.key) {
        case "machine":   return (a.nickname || a.fleet_code || "").toLowerCase();
        case "type":      return (a.asset_type ?? "").toLowerCase();
        case "makemodel": return [a.make, a.model].filter(Boolean).join(" ").toLowerCase();
        // Our own machines group under one heading rather than scattering
        // through the contractors alphabetically.
        case "owner":     return ownerOf(a).value.toLowerCase();
        case "linked":    return a.alias_count ?? 0;
        case "changed":   return new Date(a.updated_at ?? a.created_at ?? 0).getTime();
        case "status":    return M.rank[a.status] ?? 99;
      }
    };
    // A blank make is not the first make alphabetically, it is a gap in the
    // record. Gaps go to the end whichever way the column is pointing.
    const rank = (v: string | number) =>
      typeof v === "string" && v === "" ? "￿" : v;
    return [...filtered].sort((x, y) => {
      const a = rank(keyOf(x)), b = rank(keyOf(y));
      if (a === b) return (x.fleet_code || "").localeCompare(y.fleet_code || "");
      const cmp = typeof a === "number" && typeof b === "number"
        ? a - b : String(a).localeCompare(String(b));
      return cmp * dir;
    });
  }, [filtered, sort]);

  // The ordered rows, cut into headed sections. Ungrouped is one section with
  // no heading, so the table below has a single shape to render rather than
  // two.
  const sections = useMemo(() => {
    if (!group) return [{ key: "", label: "", tone: "slate" as Tone, rows: sorted }];
    const seen = new Map<string, { key: string; label: string; tone: Tone; rows: Asset[] }>();
    for (const a of sorted) {
      const { value, tone } = groupOf(a, group);
      let s = seen.get(value);
      if (!s) { s = { key: value, label: value, tone, rows: [] }; seen.set(value, s); }
      s.rows.push(a);
    }
    const out = [...seen.values()];
    // Stages run in life order; everything else leads with the biggest group,
    // because "which category do we have most of" is the question grouping by
    // category was asked in order to answer.
    if (group === "status") {
      const rank = (l: string) => {
        const code = Object.keys(STAGE_LABEL).find((k) => STAGE_LABEL[k] === l);
        return M.rank[code ?? ""] ?? 99;
      };
      out.sort((x, y) => rank(x.label) - rank(y.label));
    } else {
      out.sort((x, y) => y.rows.length - x.rows.length || x.label.localeCompare(y.label));
    }
    return out;
  }, [sorted, group]);

  // ── picking machines out ──────────────────────────────────────────────
  // A selection only ever means rows you can see. Filtering the list down and
  // then acting on something scrolled out of existence is the bug this avoids.
  const visible = useMemo(() => sections.flatMap((x) => x.rows), [sections]);

  /* One call for the whole list rather than one per row -- the difference
     between a badge and a slow page. Keyed by asset_id as a string, because
     that is what JSON object keys are. */
  useEffect(() => {
    const ids = assets.map((a) => a.asset_id);
    if (!ids.length) { setNotes({}); return; }
    let dropped = false;
    void api.get("/comments/meta/counts",
                 { params: { entity_type: "ASSET", ids: ids.join(",") } })
      .then((r) => { if (!dropped) setNotes(r.data ?? {}); })
      .catch(() => { if (!dropped) setNotes({}); });
    return () => { dropped = true; };
  }, [assets]);
  const pickedHere = useMemo(
    () => visible.filter((a) => picked.has(a.asset_id)), [visible, picked]);
  const allPicked = visible.length > 0 && pickedHere.length === visible.length;

  const pick = (a: Asset, shift: boolean) => {
    setPicked((was) => {
      const next = new Set(was);
      const at = visible.findIndex((r) => r.asset_id === a.asset_id);
      const from = anchor.current === null
        ? at : visible.findIndex((r) => r.asset_id === anchor.current);
      // Shift extends from the last one clicked, and the whole range takes
      // the state the clicked row is moving to — so dragging back over a
      // range you just picked un-picks it.
      const span = shift && from >= 0 && at >= 0
        ? visible.slice(Math.min(from, at), Math.max(from, at) + 1)
        : [a];
      const turningOn = !was.has(a.asset_id);
      for (const r of span) {
        if (turningOn) next.add(r.asset_id); else next.delete(r.asset_id);
      }
      return next;
    });
    anchor.current = a.asset_id;
  };

  // The header box works on the rows on screen and leaves the rest of the
  // selection alone, so "search, select all, search again, select all" builds
  // one selection instead of replacing it.
  const pickAll = () => {
    setPicked((was) => {
      const next = new Set(was);
      for (const a of visible) {
        if (allPicked) next.delete(a.asset_id); else next.add(a.asset_id);
      }
      return next;
    });
    anchor.current = null;
  };

  // A selection survives a search. People search for one machine, tick it,
  // search for the next and tick that — dropping the first on the second
  // search made picking a handful of machines by name impossible. What is
  // selected but not on screen is said in the bar, so nothing is acted on
  // unseen. Only machines that have left the register entirely are dropped.
  useEffect(() => {
    setPicked((was) => {
      if (was.size === 0) return was;
      const known = new Set(assets.map((a) => a.asset_id));
      const kept = [...was].filter((id) => known.has(id));
      return kept.length === was.size ? was : new Set(kept);
    });
  }, [assets]);
  const pickedAll = useMemo(
    () => assets.filter((a) => picked.has(a.asset_id)), [assets, picked]);
  const pickedHidden = pickedAll.length - pickedHere.length;
  const pickedWithDept = pickedAll.filter((a) => a.department).length;

  // ── one department on many machines ───────────────────────────────────
  // A machine cannot go for approval without one and most of the register
  // has none, so the alternative to this is sixty-three trips through the
  // form for a single dropdown.
  const [units, setUnits] = useState<{ org_unit_id: number; name: string }[]>([]);
  const [bulkDept, setBulkDept] = useState("");
  const [deptBusy, setDeptBusy] = useState(false);

  useEffect(() => {
    if (!mayManage) return;
    api.get("/minehub/org-units")
       .then((r) => setUnits(r.data ?? []))
       .catch(() => setUnits([]));
  }, [mayManage]);

  const setDepartment = async (onlyBlank: boolean) => {
    if (!bulkDept || pickedAll.length === 0) return;
    setDeptBusy(true); setError(null);
    try {
      const r = await api.post("/minehub/assets/set-department", {
        org_unit_id: Number(bulkDept),
        asset_ids: pickedAll.map((a) => a.asset_id),
        only_blank: onlyBlank,
      });
      setNotice(r.data?.message ?? "Department updated.");
      await load();
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setError(d ?? "Could not set the department.");
    } finally {
      setDeptBusy(false);
    }
  };

  // ── one label on many machines ────────────────────────────────────────
  const [bulkTag, setBulkTag] = useState("");
  const [bulkBusy, setBulkBusy] = useState(false);
  const applyTag = async (action: "add" | "remove") => {
    if (!bulkTag || pickedAll.length === 0) return;
    setBulkBusy(true); setError(null);
    try {
      const r = await api.post("/minehub/tags/apply", {
        code: bulkTag, action, asset_ids: pickedAll.map((a) => a.asset_id),
      });
      setNotice(r.data?.message ?? "Labels updated.");
      await load(); void catalogue.reload();
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setError(d ?? "Could not change the labels.");
    } finally {
      setBulkBusy(false);
    }
  };

  // ── out to a spreadsheet ──────────────────────────────────────────────
  // The headings the importer reads back, so a register exported, corrected in
  // Excel and sent straight back needs nobody to map anything.
  const exportRows = (rows: Asset[]) => {
    const headings = ["Machine", "Reference", "Name", "Registration", "Type",
                      "Category", "Make", "Model", "Owner", "Ownership",
                      "Status", "Approval", "Propulsion", "Fuel",
                      "Linked systems", "Changed", "Changed by"];
    download(toCsv(headings, rows.map((a) => [
      a.fleet_code, a.asset_ref ?? "", a.nickname ?? "", a.registration_no ?? "",
      a.asset_type ?? "", a.category ?? "", a.make ?? "", a.model ?? "",
      ownerOf(a).missing ? "" : ownerOf(a).value,
      a.ownership === "HIRED" ? "Hired" : "Own",
      STAGE_LABEL[a.status] ?? a.status,
      titleCase(a.approval_status ?? ""),
      a.propulsion === "EV" ? "Electric" : a.propulsion === "HYBRID" ? "Hybrid" : "",
      a.fuel_type ?? "", a.alias_systems ?? "",
      // The date rather than "changed today", because a spreadsheet outlives
      // the day it was taken on.
      (a.updated_at ?? a.created_at ?? "").slice(0, 10),
      changedBy(a),
    ])), `fleet-register-${new Date().toISOString().slice(0, 10)}.csv`);
    setNotice(`${rows.length} machine${rows.length === 1 ? "" : "s"} exported.`);
  };

  // A filter set to BLANK is the NUL character, which renders as nothing at
  // all. The chip has to say what the menu said.
  const said = (menu: { value: string; label: string }[], v: string) =>
    menu.find((o) => o.value === v)?.label ?? v;

  // What is currently narrowing the list, each one removable on its own. The
  // filters live in the column headings, which is the right place to set them
  // and a poor place to notice five of them at once.
  const active: { label: string; clear: () => void }[] = [
    ...(stage !== "IN_SERVICE" ? [{
      label: stage === "" ? "All machines" : stage === "RETIRED" ? "Retired"
             : (STAGE_LABEL[stage] ?? stage),
      clear: () => setStage("IN_SERVICE") }] : []),
    ...(propulsion ? [{ label: propulsion === "EV" ? "Electric" : "Not electric",
                        clear: () => setPropulsion("") }] : []),
    ...(by.category ? [{ label: said(menus.category, by.category),
                         clear: () => set("category")("") }] : []),
    ...(by.type   ? [{ label: said(menus.type, by.type),
                       clear: () => set("type")("") }] : []),
    ...(by.fuel   ? [{ label: said(menus.fuel, by.fuel),
                       clear: () => set("fuel")("") }] : []),
    ...(by.approval ? [{ label: said(menus.approval, by.approval),
                         clear: () => set("approval")("") }] : []),
    ...(by.make   ? [{ label: said(menus.make, by.make),
                       clear: () => set("make")("") }] : []),
    ...(by.model  ? [{ label: said(menus.model, by.model),
                       clear: () => set("model")("") }] : []),
    ...(by.owner  ? [{ label: by.owner, clear: () => set("owner")("") }] : []),
    ...(by.linked ? [{ label: by.linked === "LINKED" ? "Linked to another system"
                              : "Not linked yet",
                       clear: () => set("linked")("") }] : []),
    ...(query.trim() ? [{ label: `matching “${query.trim()}”`,
                          clear: () => setQuery("") }] : []),
  ];

  const openIdentities = async (id: number) => {
    if (expanded === id) { setExpanded(null); return; }
    setExpanded(id);
    try { setIdentities((await api.get(`/minehub/assets/${id}/identities`)).data ?? []); }
    catch { setIdentities([]); }
  };

  const startRegister = (u?: Unmapped) => {
    setPrefill(u ? { fleet_code: u.vehicle_desc, telematics_code: u.vehicle_desc } : {});
    onAddOpenChange?.(true);
  };

  /** Point queued telematics names at machines already in the register.

      Linking is the common case and registering is the exception, which is
      the opposite of how this queue used to read. Every name here already has
      a machine; creating a second record for it would split that machine's
      hours and fuel across two rows with nothing to say they are one. */
  const suggestedNames = useMemo(
    () => unmapped
      .filter((u) => u.suggested_asset_id && linkTo[u.vehicle_desc] === u.suggested_asset_id)
      .map((u) => u.vehicle_desc),
    [unmapped, linkTo],
  );

  const linkQueued = async (names: string[]) => {
    const links = names
      .map((n) => ({ external_code: n, asset_id: linkTo[n] }))
      .filter((l): l is { external_code: string; asset_id: number } => !!l.asset_id);
    if (!links.length) return;
    setLinking(true);
    try {
      const { data } = await api.post("/minehub/telematics/link", { links });
      const done = data?.linked?.length ?? 0;
      const skipped = data?.skipped ?? [];
      setNotice(
        skipped.length
          ? `Linked ${done}. ${skipped.length} skipped — ${skipped[0].why}`
          : `Linked ${done} ${done === 1 ? "machine" : "machines"} to their telematics.`,
      );
      await load();
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setError(d ?? "Could not link those names.");
    } finally { setLinking(false); }
  };

  const addAlias = async (assetId: number, system: string, code: string) => {
    try {
      await api.post(`/minehub/assets/${assetId}/identities`, { system, external_code: code.trim() });
      setNotice("Identity linked.");
      setIdentities((await api.get(`/minehub/assets/${assetId}/identities`)).data ?? []);
      await load();
    } catch (e: unknown) {
      const d = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setError(d ?? "Could not link that identity.");
    }
  };

  const removeAlias = async (id: number, assetId: number) => {
    try {
      await api.delete(`/minehub/assets/identities/${id}`);
      setIdentities((await api.get(`/minehub/assets/${assetId}/identities`)).data ?? []);
      await load();
    } catch { setError("Could not remove that identity."); }
  };

  if (loading) {
    return <div className="flex justify-center py-20"><Loader2 className="w-6 h-6 animate-spin text-gold" /></div>;
  }

  // Registration takes the whole panel rather than sitting above the tiles and
  // the unregistered list. Filling a long form beneath a dashboard made it
  // unclear what the screen was for, and left the save button a scroll away
  // from anything explaining it.
  if (formOpen) {
    return (
      <Card tone="gold">
        <div className="p-5">
          <AssetForm
            assetId={editingId ?? undefined}
            prefill={prefill}
            onSaved={() => { void load(); onChanged?.(); }}
            onDone={() => {
              onAddOpenChange?.(false); setEditingId(null); setPrefill({});
              setNotice("Machine registered."); void load(); onChanged?.();
            }}
            onCancel={() => { onAddOpenChange?.(false); setEditingId(null); setPrefill({}); void load(); }} />
        </div>
      </Card>
    );
  }

  return (
    <div className="space-y-4">
      {error && <Alert tone="error">{error}</Alert>}
      {notice && (
        <Alert tone="success"><span className="inline-flex items-center gap-2"><Check className="w-4 h-4" />{notice}</span></Alert>
      )}


      {/* Registry state. One band, six figures, and the ones that are also
          controls say so by being clickable — the register's own numbers are
          the most natural filter on it. */}
      {summary && (
        <StatBar items={[
          { label: "Machines", value: assets.length, tone: "sky", icon: Cpu,
            hint: summary.organisations
              ? `${summary.organisations} contractors own hired ones`
              : "all owned by BAL",
            title: "Show every machine, whatever its stage",
            onClick: () => setStage(""), active: stage === "" },
          { label: "In service", value: inService, tone: "emerald", icon: Check,
            // Said from the master, not written down: this read "working, in
            // workshop, standby or idle" and would have gone quietly wrong the
            // first time the mine changed which stages count as in service.
            hint: M.inService.map((c) => (M.label[c] ?? c).toLowerCase()).join(", ")
                  + (stage === "IN_SERVICE" ? " — click to show all" : ""),
            title: stage === "IN_SERVICE"
              ? "Stop filtering — show every machine on the register"
              : "Show only the machines still in service",
            // Every figure in this band is a toggle, including the one that
            // happens to be on when the screen opens. A control that does
            // nothing when you click it reads as a broken control, and the
            // way back to all 130 machines was buried in a column menu.
            onClick: () => setStage(stage === "IN_SERVICE" ? "" : "IN_SERVICE"),
            active: stage === "IN_SERVICE" },
          // The figure that explains why the register says 130 and the list
          // says 123. It was the difference nobody could account for.
          { label: "Retired", value: retired,
            tone: retired ? "slate" : "emerald", icon: CircleSlash,
            hint: "off road, cannibalised or scrapped",
            title: retired ? "Show the machines that have left service" : undefined,
            onClick: retired
              ? () => setStage(stage === "RETIRED" ? "" : "RETIRED")
              : undefined,
            active: stage === "RETIRED" },
          { label: "Electric", value: evCount,
            tone: evCount ? "emerald" : "slate", icon: Zap,
            hint: assets.length
              ? `${Math.round(100 * evCount / assets.length)}% of the register`
              : "nothing registered yet",
            title: evCount ? "Show only battery and hybrid machines" : undefined,
            onClick: evCount
              ? () => setPropulsion(propulsion === "EV" ? "" : "EV") : undefined,
            active: propulsion === "EV" },
          { label: "Identities linked", value: summary.aliases,
            tone: summary.aliases ? "violet" : "amber", icon: Link2,
            hint: summary.aliases
              ? "names other systems use"
              : "nothing joins to telematics yet",
            title: "Show the machines no other system can be joined to",
            onClick: () => set("linked")(by.linked === "NONE" ? "" : "NONE"),
            active: by.linked === "NONE" },
          { label: "Unregistered", value: unmapped.length,
            tone: unmapped.length ? "amber" : "emerald", icon: Radio,
            hint: "transmitting under unknown names",
            title: unmapped.length ? "Go to the unregistered list" : undefined,
            onClick: unmapped.length
              ? () => queue.current?.scrollIntoView({ behavior: "smooth", block: "start" })
              : undefined },
        ]} />
      )}

      {/* What the mine has got and what it is doing, in one strip. Until now
          this took the register, the pre-deployment sheet and two filters to
          work out. Each chip filters the list below, so it is a summary you
          can act on rather than one you read and then go looking. */}
      <StageStrip stage={stage} onPick={setStage} label={M.label} />

      {/* The register */}
      <Card tone="sky">
        <CardHeader title={`Fleet register · ${filtered.length}`} icon={Cpu} tone="sky"
          subtitle={narrowed
            ? `${filtered.length} of ${assets.length} machines`
              + (hidden > 0 ? `, and ${hidden} retired ones are hidden` : "")
            : "Own and hired machines. Every heading both orders the list and "
              + "filters it; expand a row to link the names other systems use."}
          actions={
            <>
              {/* Where the stage list is maintained. Beside the register
                  because this is the screen where somebody discovers the
                  stage they need does not exist yet. */}
              <Button variant="secondary" onClick={() => setStageAdmin(true)}
                title="Add a stage, rename one, or change what it means">
                <SlidersHorizontal className="w-3.5 h-3.5" /> Stages
              </Button>
              {/* Two shapes for the same rows. The choice sits beside the
                  search rather than in a menu, because it is the kind of
                  thing people flip back and forth. */}
              <div className="inline-flex rounded-lg border border-border bg-bg-light p-0.5">
                {([["table", Rows3, "One row each, for comparing a column"],
                   ["cards", LayoutGrid, "One card each, for reading a machine"]] as const)
                  .map(([id, Icon, why]) => (
                  <button key={id} type="button" onClick={() => setView(id)}
                    title={why} aria-pressed={view === id}
                    className={`inline-flex items-center justify-center rounded-[6px] px-2 py-1
                                transition-colors
                                ${view === id
                                  ? "bg-bg-base text-navy shadow-sm ring-1 ring-border-light"
                                  : "text-txt-light hover:text-navy"}`}>
                    <Icon className="w-3.5 h-3.5" />
                  </button>
                ))}
              </div>
              <div className="relative">
                <Search className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 text-txt-light" />
                <input id="eq-search" value={query} onChange={(e) => setQuery(e.target.value)}
                  placeholder="Search by reference, code, make…"
                  className="bg-bg-base border border-border rounded-lg pl-8 pr-3 py-1.5 text-[12px]
                             text-txt-primary placeholder:text-txt-light focus:outline-none focus:border-gold w-full sm:w-[320px] lg:w-[440px] xl:w-[520px]" />
              </div>
              <Button size="sm" variant="secondary"
                onClick={() => exportRows(visible)}
                disabled={visible.length === 0}
                title="Download this list as a spreadsheet, filters and order and all">
                <Download className="w-3.5 h-3.5" /> Export
              </Button>
              {mayManage && (
                <Button size="sm" variant="primary" onClick={() => startRegister()}>
                  <Plus className="w-3.5 h-3.5" /> Add
                </Button>
              )}
            </>
          } />
        {/* What you can do with what you picked. It replaces nothing and
            covers nothing — it appears above the list when there is a
            selection and is gone the moment there is not. */}
        {picked.size > 0 && (
          <div className="px-5 py-2.5 border-b border-border-light bg-navy/[0.04]
                          flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 text-[12.5px]
                             font-semibold text-navy">
              <CheckSquare className="w-3.5 h-3.5 text-gold-dark" />
              {pickedAll.length} selected
            </span>
            {pickedHidden > 0 && (
              <span className="text-[11.5px] text-txt-muted"
                title={pickedAll.filter((a) => !pickedHere.includes(a))
                  .map((a) => a.fleet_code || a.asset_ref).join(", ")}>
                ({pickedHidden} not in this list)
              </span>
            )}
            {!allPicked && visible.length > 0 && (
              <button type="button" onClick={pickAll}
                className="text-[11.5px] font-semibold text-gold-dark hover:underline
                           underline-offset-2">
                Select all {visible.length}{pickedHidden > 0 ? " here" : ""}
              </button>
            )}
            <span className="flex-1" />
            {/* SET THE DEPARTMENT ON ALL OF THEM. The column is empty on most
                of the register and approval refuses without it, so the only
                alternative is the form, once per machine. Splitting the
                action in two keeps the careless case safe: "Set on 40"
                reassigns everything picked, "Only the 28 blank" leaves the
                twelve that already had one exactly as they were. */}
            {mayManage && units.length > 0 && (
              <span className="inline-flex items-center gap-1.5">
                <Building2 className="w-3.5 h-3.5 text-txt-light" />
                <select value={bulkDept} onChange={(e) => setBulkDept(e.target.value)}
                  aria-label="Department for the selected machines" disabled={deptBusy}
                  className="h-8 rounded-lg border border-slate-200 bg-white px-2 text-[12px]">
                  <option value="">Department…</option>
                  {units.map((u) => (
                    <option key={u.org_unit_id} value={u.org_unit_id}>{u.name}</option>
                  ))}
                </select>
                <Button size="sm" variant="secondary" disabled={!bulkDept || deptBusy}
                  onClick={() => void setDepartment(false)}>
                  Set on {pickedAll.length}
                </Button>
                {pickedWithDept > 0 && pickedWithDept < pickedAll.length && (
                  <Button size="sm" variant="secondary" disabled={!bulkDept || deptBusy}
                    title={`${pickedWithDept} of them already have a department and would be left alone`}
                    onClick={() => void setDepartment(true)}>
                    Only the {pickedAll.length - pickedWithDept} blank
                  </Button>
                )}
              </span>
            )}
            {mayManage && catalogue.tags.some((t) => t.is_active) && (
              <span className="inline-flex items-center gap-1.5">
                <Tag className="w-3.5 h-3.5 text-txt-light" />
                <select value={bulkTag} onChange={(e) => setBulkTag(e.target.value)}
                  aria-label="Label for the selected machines" disabled={bulkBusy}
                  className="h-8 rounded-lg border border-slate-200 bg-white px-2 text-[12px]">
                  <option value="">Label…</option>
                  {catalogue.tags.filter((t) => t.is_active).map((t) => (
                    <option key={t.code} value={t.code}>{t.label}</option>
                  ))}
                </select>
                <Button size="sm" variant="secondary" disabled={!bulkTag || bulkBusy}
                  onClick={() => void applyTag("add")}>
                  Add to {pickedAll.length}
                </Button>
                <Button size="sm" variant="secondary" disabled={!bulkTag || bulkBusy}
                  onClick={() => void applyTag("remove")}>
                  Remove
                </Button>
              </span>
            )}
            <Button size="sm" variant="secondary" onClick={() => exportRows(pickedAll)}>
              <Download className="w-3.5 h-3.5" /> Export these
            </Button>
            <button type="button" onClick={() => { setPicked(new Set()); anchor.current = null; }}
              className="inline-flex items-center gap-1 text-[11.5px] font-semibold
                         text-txt-muted hover:text-navy">
              <X className="w-3 h-3" /> Clear
            </button>
          </div>
        )}

        {/* The questions that have no column of their own, plus the control
            that decides how many lists this is. Kept on one line above the
            table rather than folded into a "Filters" drawer: a filter nobody
            can see is a filter nobody uses. */}
        <div className="px-5 py-2.5 border-b border-border-light
                        flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold
                           text-txt-light mr-0.5">
            <SlidersHorizontal className="w-3.5 h-3.5" /> Narrow by
          </span>
          {/* A control for a column that is empty in every row would open on
              "Nothing to filter by", which is a control that wasted a click. */}
          {menus.category.length > 1 && (
            <ColumnFilter variant="control" label="Category" allLabel="Any category"
              value={by.category} options={menus.category} onChange={set("category")} />
          )}
          {menus.fuel.length > 1 && (
            <ColumnFilter variant="control" label="Fuel" allLabel="Any fuel"
              value={by.fuel} options={menus.fuel} onChange={set("fuel")} />
          )}
          {menus.approval.length > 1 && (
            <ColumnFilter variant="control" label="Approval" allLabel="Any approval"
              value={by.approval} options={menus.approval} onChange={set("approval")} />
          )}

          {/* Labels narrow like any other filter, but they are chips
              rather than a dropdown: there are few of them, they are
              coloured, and the colour is how people recognise them on the
              rows above. A dropdown would hide exactly the thing that makes
              them readable. */}
          {catalogue.tags.some((t) => t.is_active && t.machines > 0) && (
            <>
              <span className="w-px self-stretch bg-border-light mx-1" />
              <span className="inline-flex items-center gap-1.5 text-[11px]
                               font-semibold text-txt-light">
                <Tag className="w-3.5 h-3.5" /> Labelled
              </span>
              {catalogue.tags.filter((t) => t.is_active && t.machines > 0)
                .map((t) => {
                  const on = tagFilter.includes(t.code);
                  return (
                    <button key={t.code} type="button"
                      onClick={() => setTagFilter(on
                        ? tagFilter.filter((c) => c !== t.code)
                        : [...tagFilter, t.code])}
                      title={on ? `Stop narrowing to ${t.label}`
                                : `${t.machines} machine${t.machines === 1 ? "" : "s"}`}
                      className={on ? "" : "opacity-55 hover:opacity-100"}>
                      <Chip tone={t.tone} dot={false} className={on ? "ring-2" : ""}>
                        {t.label}
                        <span className="ml-1 tabular-nums opacity-70">{t.machines}</span>
                      </Chip>
                    </button>
                  );
                })}
            </>
          )}

          <span className="w-px self-stretch bg-border-light mx-1" />
          <button type="button" onClick={() => setLabelsOpen(!labelsOpen)}
            className={`inline-flex items-center gap-1 rounded-md px-2 py-1
                        text-[11px] font-semibold transition-colors
                        ${labelsOpen ? "bg-navy text-white"
                                     : "text-txt-light hover:text-navy hover:bg-bg-soft"}`}>
            <Tag className="w-3.5 h-3.5" />
            {labelsOpen ? "Done" : "Manage labels"}
          </button>

          <span className="w-px self-stretch bg-border-light mx-1" />

          {/* Grouping is not a filter — nothing is hidden by it — so it sits
              apart from the three that are. Same control, though: choosing
              nothing is the way back to one flat list, which is exactly what
              clearing a filter means. */}
          <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold
                           text-txt-light">
            <Layers className="w-3.5 h-3.5" /> Group by
          </span>
          <ColumnFilter variant="control" label="" allLabel="Nothing"
            value={group} onChange={(v) => setGroup(v as GroupKey)}
            options={GROUPS.filter((g) => g.id).map((g) => ({
              value: g.id, label: g.label,
              // How many headings this would make. "Category: 9" tells you
              // whether you are about to get a useful outline or a list of
              // one-row groups.
              count: new Set(pool.map((a) => groupOf(a, g.id).value)).size,
            }))} />
          {group && (
            <span className="text-[11px] text-txt-muted tabular-nums">
              {sections.length} {sections.length === 1 ? "group" : "groups"}
            </span>
          )}
        </div>

        {labelsOpen && (
          <div className="px-5 py-4 border-b border-border-light bg-bg-light">
            <TagManager tags={catalogue.tags} mayManage={mayManage}
              onChanged={() => { void catalogue.reload(); void load(); }}
              onFilter={(code) => {
                setTagFilter([code]);
                setLabelsOpen(false);
              }} />
          </div>
        )}

        {/* Set in the column headings, shown together here. Five filters you
            can only see by opening five menus is five filters somebody
            forgets is on, and then reports the register as missing rows. */}
        {active.length > 0 && (
          <div className="px-5 py-2.5 border-b border-border-light bg-bg-light/60
                          flex flex-wrap items-center gap-1.5">
            <span className="font-condensed text-[9.5px] font-bold uppercase
                             tracking-[.13em] text-txt-light mr-0.5">
              Showing only
            </span>
            {active.map((c) => (
              <button key={c.label} type="button" onClick={c.clear}
                title={`Stop filtering by ${c.label}`}
                className="group inline-flex items-center gap-1.5 rounded-full border
                           border-gold/40 bg-gold/[0.07] pl-2.5 pr-1.5 py-1
                           text-[11px] font-semibold text-gold-dark
                           hover:bg-gold/15 transition">
                {c.label}
                <X className="w-3 h-3 opacity-60 group-hover:opacity-100" />
              </button>
            ))}
            <button type="button" onClick={clearAll}
              className="ml-1 text-[11px] font-semibold text-txt-muted
                         hover:text-navy underline underline-offset-2">
              Clear all
            </button>
          </div>
        )}

        {view === "cards" ? (
          <CardGrid sections={sections} grouped={Boolean(group)}
            onOpen={setEditingId} empty={assets.length === 0}
            picked={picked} onPick={pick} />
        ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[720px]">
            <thead>
              <tr>
                <Th className="w-9 pr-0">
                  <input type="checkbox" aria-label="Select every machine in this list"
                    title={allPicked ? "Clear the selection" : "Select all in this list"}
                    checked={allPicked} onChange={pickAll}
                    className="accent-gold w-3.5 h-3.5 align-middle cursor-pointer" />
                </Th>
                <Th className="w-8" />
                <Th><SortHeader label="Machine" sort={sort.key === "machine" ? sort.dir : null}
                      onSort={sortBy("machine")} sortLabels={SORT_WORDS.machine} /></Th>
                <Th><ColumnFilter label="Type" value={by.type}
                      options={menus.type} onChange={set("type")}
                      sort={sort.key === "type" ? sort.dir : null}
                      onSort={sortBy("type")} sortLabels={SORT_WORDS.type} /></Th>
                <Th className="hidden md:table-cell">
                  <span className="inline-flex items-center gap-2">
                    <ColumnFilter label="Make" value={by.make}
                      options={menus.make} onChange={set("make")}
                      sort={sort.key === "makemodel" ? sort.dir : null}
                      onSort={sortBy("makemodel")} sortLabels={SORT_WORDS.makemodel} />
                    <span className="text-txt-light/40">/</span>
                    <ColumnFilter label="Model" value={by.model}
                      options={menus.model} onChange={set("model")} />
                  </span>
                </Th>
                <Th><ColumnFilter label="Owner" value={by.owner}
                      options={menus.owner} onChange={set("owner")}
                      sort={sort.key === "owner" ? sort.dir : null}
                      onSort={sortBy("owner")} sortLabels={SORT_WORDS.owner} /></Th>
                <Th><ColumnFilter label="Linked" value={by.linked}
                      options={menus.linked} onChange={set("linked")}
                      allLabel="Linked or not"
                      sort={sort.key === "linked" ? sort.dir : null}
                      onSort={sortBy("linked")} sortLabels={SORT_WORDS.linked} /></Th>

                {/* The column is the control. Somebody scanning the status
                    column is already asking "show me the ones that are…", and
                    making them look elsewhere for the control is the part that
                    gets missed. */}
                <Th className="text-right">
                  <ColumnFilter label="Status" value={stage === "IN_SERVICE" ? "" : stage}
                    align="right" allLabel="In service (default)"
                    sort={sort.key === "status" ? sort.dir : null}
                    onSort={sortBy("status")} sortLabels={SORT_WORDS.status}
                    options={[
                      { value: "ALL", label: "All machines", count: assets.length },
                      ...(retired
                        ? [{ value: "RETIRED", label: "Retired — any stage",
                             count: retired }]
                        : []),
                      ...M.views
                        .filter((v) => v.id && v.id !== "IN_SERVICE")
                        .map((v) => ({
                          value: v.id, label: v.label,
                          count: assets.filter((a) => a.status === v.id).length,
                        }))
                        .filter((o) => o.count > 0),
                    ]}
                    onChange={(v) => setStage(
                      v === "" ? "IN_SERVICE" : v === "ALL" ? "" : v)} />
                </Th>
                {/* Last, after the stage. What a machine is doing is the
                    thing people come to the row for; how fresh the record is
                    is what they check second. */}
                <Th className="hidden lg:table-cell text-right">
                  <SortHeader label="Changed" align="right"
                    sort={sort.key === "changed" ? sort.dir : null}
                    onSort={sortBy("changed")} sortLabels={SORT_WORDS.changed} /></Th>
              </tr>
            </thead>
            <tbody>
              {sorted.length === 0 && (
                <EmptyRow colSpan={9}>
                  {assets.length === 0
                    ? "No machine registered yet — start from the list above, those are transmitting already."
                    : "No machine matches that search."}
                </EmptyRow>
              )}
              {sections.map((sec) => (
                <React.Fragment key={sec.key || "_all"}>
                {group && (
                  <tr>
                    <td colSpan={9} className="px-4 py-2 bg-bg-light border-y border-border">
                      <span className="inline-flex items-center gap-2">
                        <span className={`w-2.5 h-2.5 rounded-sm ${TONE_DOT[sec.tone]}`} />
                        <span className="font-semibold text-[12.5px] text-navy">{sec.label}</span>
                        <span className="text-[11px] text-txt-light tabular-nums">
                          {sec.rows.length}
                        </span>
                      </span>
                    </td>
                  </tr>
                )}
                {sec.rows.map((a) => (
                <React.Fragment key={a.asset_id}>
                  <tr className={`transition-colors ${picked.has(a.asset_id)
                    ? "bg-gold/[0.06]" : "hover:bg-bg-light"}`}>
                    <Td className="pr-0">
                      <input type="checkbox" checked={picked.has(a.asset_id)}
                        aria-label={`Select ${a.fleet_code}`}
                        onChange={() => undefined}
                        onClick={(e) => pick(a, e.shiftKey)}
                        className="accent-gold w-3.5 h-3.5 align-middle cursor-pointer" />
                    </Td>
                    <Td className="pr-0">
                      <button onClick={() => openIdentities(a.asset_id)} aria-label="Show identities"
                        className="text-txt-light hover:text-navy">
                        {expanded === a.asset_id ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
                      </button>
                    </Td>
                    <Td>
                      <button onClick={() => setEditingId(a.asset_id)}
                        className="text-left group">
                        <div className="font-semibold text-navy text-[13px] group-hover:text-gold-dark
                                        group-hover:underline underline-offset-2 transition-colors">
                          {a.nickname || a.fleet_code}
                        </div>
                        <div className="text-[11px] text-txt-light font-mono flex flex-wrap items-center gap-1.5">
                          {a.asset_ref && (
                            <span className="text-violet font-bold">{a.asset_ref}</span>
                          )}
                          <span>{a.fleet_code}{a.registration_no ? ` · ${a.registration_no}` : ""}</span>
                        </div>
                      </button>
                      <span className="flex items-center gap-1.5 flex-wrap mt-1">
                        <NoteBadge count={notes[String(a.asset_id)]}
                          onOpen={() => setExpanded(
                            expanded === a.asset_id ? null : a.asset_id)} />
                        {/* Three, then a count. A machine wearing six labels
                            must not push the fleet code out of its column. */}
                        <TagChips tags={a.tags} max={3} />
                      </span>
                    </Td>
                    <Td>
                      <span className="inline-flex items-center gap-1.5">
                        <Chip tone={CATEGORY_TONE[a.category] ?? "slate"} dot={false}>{a.asset_type}</Chip>
                        {/* Only the electric ones are marked. Badging every
                            diesel machine as "not electric" is noise on a fleet
                            that is mostly diesel. */}
                        {(a.propulsion === "EV" || a.propulsion === "HYBRID") && (
                          <Chip tone={a.propulsion === "EV" ? "emerald" : "sky"} dot={false}
                                title={a.propulsion === "EV" ? "Electric" : "Hybrid"}>
                            <Zap className="w-3 h-3" />
                            {a.propulsion === "EV" ? "EV" : "Hybrid"}
                          </Chip>
                        )}
                      </span>
                    </Td>
                    <Td className="hidden md:table-cell text-txt-muted">
                      {[a.make, a.model].filter(Boolean).join(" ") || "—"}
                    </Td>
                    <Td><OwnerCell a={a} /></Td>
                    <Td>
                      {a.alias_count === 0
                        ? <Chip tone="amber">none</Chip>
                        : <span className="text-[11px] font-mono text-txt-muted">{a.alias_systems}</span>}
                    </Td>
                    <Td className="text-right whitespace-nowrap">
                      {a.approval_status && a.approval_status !== "APPROVED" && (
                        <Chip tone={APPROVAL_TONE[a.approval_status] ?? "slate"} className="mr-1.5">
                          {a.approval_status.replace("_", " ").toLowerCase()}
                        </Chip>
                      )}
                      <Chip tone={STATUS_TONE[a.status] ?? "slate"}>
                        {STAGE_LABEL[a.status] ?? a.status.toLowerCase()}
                      </Chip>
                    </Td>
                    {/* How stale a row is deserves to be scannable down the
                        page: a register that cannot say when a machine was
                        last touched asks people to trust every row equally,
                        and a tipper last edited in 2019 has not earned the
                        same confidence as one edited this morning. */}
                    <Td className="hidden lg:table-cell whitespace-nowrap text-right">
                      <span className="block text-[11.5px] text-txt-muted"
                        title={changedExactly(a.updated_at ?? a.created_at)}>
                        {changedWhen(a.updated_at ?? a.created_at)}
                      </span>
                      {changedBy(a) && (
                        <span className="block text-[10.5px] text-txt-light truncate max-w-[16ch]"
                          title={a.last_changed_name
                            ? `${a.last_changed_name} (${a.last_changed_by})`
                            : a.last_changed_by ?? ""}>
                          {changedBy(a)}
                        </span>
                      )}
                    </Td>
                  </tr>

                  {expanded === a.asset_id && (
                    <tr className="bg-bg-light">
                      <Td /><Td /><Td colSpan={7} className="pb-4">
                        <div className="text-[10.5px] font-bold uppercase tracking-[.12em] text-txt-light mb-2 font-condensed">
                          What other systems call this machine
                        </div>
                        {identities.length === 0 ? (
                          <p className="text-txt-muted text-[12px] mb-3">
                            Nothing linked yet — this machine&apos;s telematics, handover and
                            weighbridge records cannot be joined to it.
                          </p>
                        ) : (
                          <div className="flex flex-wrap gap-2 mb-3">
                            {identities.map((i) => (
                              <span key={i.asset_identity_id}
                                className="inline-flex items-center gap-2 rounded-lg bg-bg-base ring-1 ring-border px-2.5 py-1 text-[11.5px]">
                                <span className="text-txt-light font-semibold">{i.system}</span>
                                <span className="font-mono text-navy">{i.external_code}</span>
                                {mayManage && (
                                  <button onClick={() => removeAlias(i.asset_identity_id, a.asset_id)}
                                    className="text-txt-light hover:text-rose" aria-label="Remove">
                                    <Trash2 className="w-3 h-3" />
                                  </button>
                                )}
                              </span>
                            ))}
                          </div>
                        )}
                        {mayManage && <AliasAdder onAdd={(s, c) => addAlias(a.asset_id, s, c)} />}

                        {/* What the mine calls it. Here rather than on a
                            settings screen, because the moment somebody
                            decides a machine is "the one with the crusher"
                            is the moment they are looking at it. */}
                        <div className="mt-4">
                          <div className="text-[10.5px] font-bold uppercase
                                          tracking-[.12em] text-txt-light mb-2
                                          font-condensed">
                            What the mine calls it
                          </div>
                          <TagEditor assetId={a.asset_id}
                            fleetCode={a.fleet_code || a.asset_ref || "this machine"}
                            tags={a.tags} catalogue={catalogue.tags}
                            mayManage={mayManage}
                            onChanged={() => void load()}
                            onCatalogueChanged={() => void catalogue.reload()} />
                        </div>

                        {/* Notes live where the machine is, not on a screen
                            somebody has to remember to open. */}
                        <div className="mt-4">
                          <CommentThread entityType="ASSET" entityId={a.asset_id}
                            title={`Notes on ${a.fleet_code || a.asset_ref || "this machine"}`} />
                        </div>
                      </Td>
                    </tr>
                  )}
                </React.Fragment>
                ))}
                </React.Fragment>
              ))}
            </tbody>
          </table>
        </div>
        )}
      </Card>
      {/* The queue: telematics names with nothing to attribute them to.

          This is a LINKING queue. It used to be headed "machines transmitting
          but unregistered" with a Register button on every row, which was two
          mistakes in one line: the machines are nearly all in the register
          already, and registering from here would have created a second record
          for each -- 43 duplicates on a fleet of 97, every tipper's hours and
          fuel split across two rows that nothing joins back together.

          So each row now names the machine it means and why, and the action is
          to link. Registering stays available for a name that really is new. */}
      {unmapped.length > 0 && (
        <div ref={queue}>
        <Card tone="amber">
          <CardHeader
            title={`${unmapped.length} telematics ${unmapped.length === 1 ? "name" : "names"} not linked to a machine`}
            icon={Radio} tone="amber"
            subtitle="Their running hours, fuel and utilisation cannot reach any machine until they are linked. Linking points the feed at a machine the register already holds — it does not create a second record."
            actions={
              <div className="flex items-center gap-2">
                {suggestedNames.length > 0 && mayManage && (
                  <Button size="sm" variant="primary" disabled={linking}
                    onClick={() => void linkQueued(suggestedNames)}>
                    {linking ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
                             : <Link2 className="w-3.5 h-3.5" />}
                    Link all {suggestedNames.length} suggested
                  </Button>
                )}
                {unmapped.length > 8 && (
                  <Button size="sm" variant="secondary" onClick={() => setAllUnmapped((v) => !v)}>
                    {allUnmapped ? "Show fewer" : `Show all ${unmapped.length}`}
                  </Button>
                )}
              </div>
            } />

          {/* Whether anything is still arriving is a fact about the feed, not
              about this list, and it changes what the list means: a name that
              stopped sending a month ago is not a machine waiting to be linked,
              it is a feed somebody needs to go and look at. */}
          {feedHealth?.days_silent != null && feedHealth.days_silent > 2 && (
            <div className="px-5 py-3 border-b border-border-light bg-rose/[0.06]
                            flex flex-wrap items-center gap-x-2 gap-y-1 text-[12.5px]">
              <CircleSlash className="w-4 h-4 text-rose shrink-0" />
              <span className="font-semibold text-rose-dark">
                Nothing has arrived from the telematics feed for {feedHealth.days_silent} days.
              </span>
              <span className="text-txt-muted">
                Last record {String(feedHealth.feeds[0]?.last_seen ?? "").slice(0, 16).replace("T", " ")}.
                Linking still works, but no new hours will follow until the feed runs again.
              </span>
            </div>
          )}

          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px]">
              <thead>
                <tr><Th>Telematics name</Th><Th>Feed</Th><Th className="text-right">Records</Th>
                    <Th>Last record</Th><Th>Link to machine</Th><Th className="text-right">Action</Th></tr>
              </thead>
              <tbody>
                {(allUnmapped ? unmapped : unmapped.slice(0, 8)).map((u) => {
                  const chosen = linkTo[u.vehicle_desc] ?? null;
                  return (
                  <tr key={`${u.feed}-${u.vehicle_desc}`} className="hover:bg-bg-light transition-colors align-top">
                    <Td className="font-mono text-[12px] text-navy font-semibold">{u.vehicle_desc}</Td>
                    <Td><Chip tone={u.feed === "MAN" ? "sky" : "violet"} dot={false}>{u.feed}</Chip></Td>
                    <Td className="text-right tabular-nums">{u.rows_.toLocaleString()}</Td>
                    <Td className="text-txt-muted whitespace-nowrap">
                      {String(u.last_seen ?? "").slice(0, 10)}
                    </Td>
                    <Td>
                      {mayManage ? (
                        <>
                          <select
                            value={chosen ?? ""}
                            onChange={(e) => setLinkTo((m) => ({
                              ...m,
                              [u.vehicle_desc]: e.target.value ? Number(e.target.value) : null,
                            }))}
                            className="w-full max-w-[260px] px-2 py-1.5 text-[12.5px] rounded-md
                                       border border-border bg-white text-navy
                                       focus:outline-none focus:ring-2 focus:ring-gold/40">
                            <option value="">— choose a machine —</option>
                            {assets.map((a) => (
                              <option key={a.asset_id} value={a.asset_id}>
                                {a.fleet_code}
                                {a.nickname && a.nickname !== a.fleet_code ? ` · ${a.nickname}` : ""}
                                {/* A retired machine is still the right answer for
                                    history, but whoever picks it should know. */}
                                {a.status && a.status !== "ACTIVE" ? ` (${a.status.toLowerCase().replace("_", " ")})` : ""}
                              </option>
                            ))}
                          </select>
                          {/* The reason, not just the answer. A suggestion
                              nobody can check is worse than none. */}
                          <div className="mt-1 text-[11.5px] leading-snug">
                            {u.suggested_reason && chosen === u.suggested_asset_id ? (
                              <span className="text-emerald-dark">{u.suggested_reason}</span>
                            ) : u.suggested_reason ? (
                              <span className="text-txt-muted">
                                suggested {u.suggested_fleet_code} — {u.suggested_reason}
                              </span>
                            ) : (
                              <span className="text-amber-dark">
                                No clear match — more than one machine could be meant.
                              </span>
                            )}
                          </div>
                        </>
                      ) : (
                        <span className="text-[12.5px] text-txt-muted">
                          {u.suggested_fleet_code ?? "—"}
                        </span>
                      )}
                    </Td>
                    <Td className="text-right whitespace-nowrap">
                      {mayManage && (
                        <div className="inline-flex flex-col items-end gap-1">
                          <Button size="sm" variant="primary" disabled={!chosen || linking}
                            onClick={() => void linkQueued([u.vehicle_desc])}>
                            <Link2 className="w-3.5 h-3.5" /> Link
                          </Button>
                          <button type="button" onClick={() => startRegister(u)}
                            className="text-[11.5px] text-txt-muted hover:text-navy underline
                                       underline-offset-2 transition-colors">
                            register as new
                          </button>
                        </div>
                      )}
                    </Td>
                  </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {!allUnmapped && unmapped.length > 8 && (
            <button type="button" onClick={() => setAllUnmapped(true)}
              className="w-full px-5 py-3 text-[12.5px] font-semibold text-gold-dark
                         border-t border-border-light hover:bg-gold/[0.05] transition-colors">
              {unmapped.length - 8} more waiting to be linked
            </button>
          )}
        </Card>
        </div>
      )}

      {stageAdmin && (
        <StageAdminDialog
          rows={M.rows}
          onClose={() => setStageAdmin(false)}
          onSaved={() => { M.reload(); onChanged?.(); }}
        />
      )}

    </div>
  );
}

/** Every machine by the stage it is in, and by class within it.
 *
 *  Compact on purpose: one line of chips answers "what have we got", and the
 *  class breakdown stays folded because it is the second question, not the
 *  first. Nine stages as nine tiles would push the register off the screen.
 */
function StageStrip({ stage, onPick, label }: {
  stage: string; onPick: (s: string) => void; label: Record<string, string>;
}) {
  const [data, setData] = useState<{
    stages: { code: string; label: string; machines: number; in_fleet: boolean;
              owned: number; hired: number }[];
    classes: { type_name: string; total: number; by_stage: Record<string, number> }[];
    total: number; in_fleet: number; in_service: number; on_sheet: number;
  } | null>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    api.get("/minehub/stages/summary").then((r) => setData(r.data)).catch(() => {});
  }, []);

  if (!data) return null;
  const shown = data.stages.filter((s) => s.machines > 0);
  const cols = shown.map((s) => s.code);

  return (
    <div className="rounded-xl border border-border-light bg-bg-base px-3 py-2">
      <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
        <span className="text-[10px] uppercase tracking-wide text-txt-light mr-1">
          By stage
        </span>
        {shown.map((s) => (
          <button key={s.code} type="button"
            onClick={() => onPick(stage === s.code ? "IN_SERVICE" : s.code)}
            title={`${s.owned} owned, ${s.hired} hired`
                   + (s.in_fleet ? "" : " — not counted in the fleet")}
            className={`inline-flex items-baseline gap-1 rounded-md px-1.5 py-0.5
                        text-[11px] border transition-colors
                        ${stage === s.code
                          ? "border-navy bg-navy text-white"
                          : s.in_fleet
                            ? "border-border bg-bg-light text-txt-secondary hover:border-navy"
                            : "border-border-light bg-transparent text-txt-light hover:border-border"}`}>
            <span className="tabular-nums font-semibold">{s.machines}</span>
            <span>{s.label}</span>
          </button>
        ))}
        <span className="text-[11px] text-txt-light ml-auto tabular-nums">
          {data.in_fleet} in the fleet of {data.total} · {data.on_sheet} on the sheet
        </span>
        <button type="button" onClick={() => setOpen((v) => !v)}
          className="text-[11px] text-navy hover:underline ml-1.5">
          {open ? "hide classes" : "by class"}
        </button>
      </div>

      {open && (
        <div className="mt-2 overflow-x-auto">
          <table className="text-[11px] w-full">
            <thead>
              <tr className="text-txt-light">
                <th className="text-left font-medium pb-1 pr-3">Class</th>
                {cols.map((c) => (
                  <th key={c} className="font-medium pb-1 px-1.5 whitespace-nowrap">
                    {label[c] ?? c}
                  </th>
                ))}
                <th className="font-medium pb-1 pl-2 text-right">All</th>
              </tr>
            </thead>
            <tbody>
              {data.classes.map((c) => (
                <tr key={c.type_name} className="border-t border-border-light">
                  <td className="py-1 pr-3 text-txt-secondary whitespace-nowrap">
                    {c.type_name}
                  </td>
                  {cols.map((code) => (
                    <td key={code} className="py-1 px-1.5 text-center tabular-nums">
                      {/* A dash, not a nought: the eye skips a dash and stops
                          on a figure, which is the whole use of this table. */}
                      {c.by_stage[code]
                        ? <span className="text-txt-primary">{c.by_stage[code]}</span>
                        : <span className="text-txt-light">—</span>}
                    </td>
                  ))}
                  <td className="py-1 pl-2 text-right tabular-nums font-medium">
                    {c.total}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/** The stage list, and what each stage means.
 *
 *  Until migration 206 this was a CHECK constraint naming eight words, and
 *  fourteen places in the code each kept their own copy of which of them meant
 *  "not working". The six switches here are those fourteen copies: each column
 *  is a question some screen asks about a machine, answered once.
 *
 *  The switches are shown as a grid rather than as a form per stage because
 *  the useful question is almost always a comparison down a column -- "which
 *  stages count in the fleet" -- and a form per stage makes that nine clicks.
 */
function StageAdminDialog({ rows, onClose, onSaved }: {
  rows: StageRow[]; onClose: () => void; onSaved: () => void;
}) {
  const FLAGS = [
    ["in_fleet", "In fleet", "Counts in production, fuel and manpower figures"],
    ["in_service", "In service", "Counts in the register's In service filter"],
    ["on_sheet", "On sheet", "The pre-deployment sheet asks about it each morning"],
    ["can_deploy", "Can work", "Readiness lets a machine in this stage be deployed"],
    ["expects_return", "Returns", "The form offers a date it is expected back"],
    ["needs_dispose_right", "Write-off", "Only the write-off right may set it"],
  ] as const;

  const [draft, setDraft] = useState<StageRow[]>(rows);
  const [adding, setAdding] = useState(false);
  const [code, setCode] = useState("");
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const flip = (id: number, k: string) => setDraft((d) => d.map((r) =>
    r.stage_id === id ? { ...r, [k]: !(r as unknown as Record<string, boolean>)[k] } : r));

  const dirty = React.useMemo(() => draft.filter((d) => {
    const was = rows.find((r) => r.stage_id === d.stage_id);
    return was && FLAGS.some(([k]) =>
      (was as unknown as Record<string, boolean>)[k]
      !== (d as unknown as Record<string, boolean>)[k]);
  }), [draft, rows]);

  async function save() {
    setBusy(true); setErr("");
    try {
      for (const d of dirty) {
        await api.put(`/minehub/stages/${d.stage_id}`,
          Object.fromEntries(FLAGS.map(([k]) =>
            [k, (d as unknown as Record<string, boolean>)[k]])));
      }
      onSaved(); onClose();
    } catch (e) {
      setErr((e as { response?: { data?: { detail?: string } } })
             ?.response?.data?.detail
             || "That did not save. Try again.");
    } finally { setBusy(false); }
  }

  async function add() {
    if (!code.trim() || !label.trim()) {
      setErr("A stage needs a code and a name."); return;
    }
    setBusy(true); setErr("");
    try {
      await api.post("/minehub/stages", {
        code, label,
        // A stage somebody adds is off by default on every switch but one:
        // it can be worked. Anything else would change what the dashboard
        // counts the moment it is saved, before anybody has mapped it.
        can_deploy: true, in_fleet: true, in_service: false,
        on_sheet: false, expects_return: false, needs_dispose_right: false,
        sort_order: 90,
      });
      setCode(""); setLabel(""); setAdding(false); onSaved();
    } catch (e) {
      setErr((e as { response?: { data?: { detail?: string } } })
             ?.response?.data?.detail
             || "That did not save. Try again.");
    } finally { setBusy(false); }
  }

  return (
    <Dialog open title="The stages a machine can be in" width={820}
      onCancel={onClose} onConfirm={dirty.length ? save : onClose}
      confirmLabel={dirty.length ? `Save ${dirty.length} change${dirty.length === 1 ? "" : "s"}` : "Done"}
      cancelLabel={dirty.length ? "Cancel" : "Close"} busy={busy}>
      <p className="text-xs text-txt-muted mb-3">
        Each column is a question the portal asks about a machine. Set it here
        and every screen follows — the register, the pre-deployment sheet,
        production, fuel and manpower.
      </p>

      <div className="overflow-x-auto -mx-1 px-1">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-txt-light">
              <th className="text-left font-medium pb-1.5">Stage</th>
              <th className="text-right font-medium pb-1.5 pr-3">Machines</th>
              {FLAGS.map(([k, head, why]) => (
                <th key={k} title={why}
                  className="font-medium pb-1.5 px-1.5 whitespace-nowrap">
                  {head}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {draft.filter((r) => r.is_active).map((r) => (
              <tr key={r.stage_id} className="border-t border-border-light">
                <td className="py-1.5 pr-2">
                  <span className="font-medium text-txt-primary">{r.label}</span>
                  {!r.is_system && (
                    <span className="ml-1.5 text-[10px] text-txt-light">added here</span>
                  )}
                </td>
                <td className="py-1.5 pr-3 text-right tabular-nums text-txt-secondary">
                  {r.machines ?? 0}
                </td>
                {FLAGS.map(([k]) => (
                  <td key={k} className="py-1.5 px-1.5 text-center">
                    <input type="checkbox" className="cursor-pointer"
                      checked={!!(r as unknown as Record<string, boolean>)[k]}
                      onChange={() => flip(r.stage_id, k)}
                      aria-label={`${r.label}: ${k}`} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {adding ? (
        <div className="mt-3 p-2.5 rounded-lg bg-surface-sunken flex flex-wrap items-end gap-2">
          <div>
            <label className="block text-[10px] text-txt-light mb-0.5">Code</label>
            <input value={code} className={inputClass + " w-36"}
              placeholder="DE_HIRED"
              onChange={(e) => setCode(e.target.value.toUpperCase())} />
          </div>
          <div>
            <label className="block text-[10px] text-txt-light mb-0.5">Name</label>
            <input value={label} className={inputClass + " w-44"}
              placeholder="De-hired"
              onChange={(e) => setLabel(e.target.value)} />
          </div>
          <Button size="sm" variant="primary" disabled={busy}
            onClick={() => void add()}>Add</Button>
          <Button size="sm" variant="secondary"
            onClick={() => { setAdding(false); setErr(""); }}>Cancel</Button>
          <p className="basis-full text-[10.5px] text-txt-light">
            It starts in the fleet and able to work, with everything else off,
            so adding one changes no figure until you map it.
          </p>
        </div>
      ) : (
        <button type="button" onClick={() => setAdding(true)}
          className="mt-3 text-xs text-navy hover:underline">
          + Add a stage
        </button>
      )}

      {err && <div className="mt-2"><Alert tone="error">{err}</Alert></div>}
    </Dialog>
  );
}

/**
 * The same register as cards.
 *
 * A table is for reading one column down a hundred rows; this is for reading
 * one machine. It is also what survives a phone, where eight columns become a
 * sideways scroll that nobody performs — so the same list is available in a
 * shape that wraps.
 *
 * Every card carries the same facts in the same places, so the eye can move
 * between them without re-reading: name and reference at the top, what it is
 * and what it runs on in the middle, who owns it and when it last moved along
 * the bottom.
 */
function CardGrid({ sections, grouped, onOpen, empty, picked, onPick }: {
  sections: Section[]; grouped: boolean;
  onOpen: (id: number) => void; empty: boolean;
  picked: Set<number>; onPick: (a: Asset, shift: boolean) => void;
}) {
  if (sections.every((s) => s.rows.length === 0)) {
    return (
      <p className="px-5 py-12 text-center text-[13px] text-txt-light">
        {empty
          ? "No machine registered yet — start from the unregistered list below, those are transmitting already."
          : "No machine matches that search."}
      </p>
    );
  }
  return (
    <div className="p-4 space-y-5">
      {sections.map((sec) => (
        <section key={sec.key || "_all"}>
          {grouped && (
            <h3 className="flex items-center gap-2 mb-2.5">
              <span className={`w-2.5 h-2.5 rounded-sm ${TONE_DOT[sec.tone]}`} />
              <span className="font-semibold text-[12.5px] text-navy">{sec.label}</span>
              <span className="text-[11px] text-txt-light tabular-nums">{sec.rows.length}</span>
              <span className="flex-1 h-px bg-border-light" />
            </h3>
          )}
          <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-3">
      {sec.rows.map((a) => (
        // The checkbox sits over the card rather than inside it: a card is a
        // button, and a checkbox inside a button is neither valid nor
        // clickable in the way people expect.
        <div key={a.asset_id} className="relative">
        <input type="checkbox" checked={picked.has(a.asset_id)}
          aria-label={`Select ${a.fleet_code}`}
          onChange={() => undefined}
          onClick={(e) => { e.stopPropagation(); onPick(a, e.shiftKey); }}
          className="absolute top-3 left-3 z-10 accent-gold w-3.5 h-3.5 cursor-pointer" />
        <button type="button" onClick={() => onOpen(a.asset_id)}
          className={`w-full h-full text-left rounded-xl border bg-bg-base p-3.5 pl-9
                      shadow-sm hover:border-gold hover:shadow-md hover:-translate-y-px
                      focus:outline-none focus-visible:ring-2 focus-visible:ring-gold/40
                      transition-all flex flex-col gap-2.5
                      ${picked.has(a.asset_id)
                        ? "border-gold ring-1 ring-gold/25" : "border-border-light"}`}>
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <div className="font-semibold text-navy text-[13.5px] truncate">
                {a.nickname || a.fleet_code}
              </div>
              <div className="text-[11px] font-mono text-txt-light truncate">
                {a.asset_ref && <span className="text-violet font-bold">{a.asset_ref}</span>}
                {a.asset_ref && " · "}{a.fleet_code}
              </div>
            </div>
            <span className="shrink-0 flex flex-col items-end gap-1">
              <Chip tone={STATUS_TONE[a.status] ?? "slate"}>
                {STAGE_LABEL[a.status] ?? a.status.toLowerCase()}
              </Chip>
              {a.approval_status && a.approval_status !== "APPROVED" && (
                <Chip tone={APPROVAL_TONE[a.approval_status] ?? "slate"}>
                  {a.approval_status.replace("_", " ").toLowerCase()}
                </Chip>
              )}
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <Chip tone={CATEGORY_TONE[a.category] ?? "slate"} dot={false}>{a.asset_type}</Chip>
            {(a.propulsion === "EV" || a.propulsion === "HYBRID") && (
              <Chip tone={a.propulsion === "EV" ? "emerald" : "sky"} dot={false}>
                <Zap className="w-3 h-3" />{a.propulsion === "EV" ? "EV" : "Hybrid"}
              </Chip>
            )}
            <OwnerCell a={a} />
          </div>

          {/* A dash rather than nothing: a card with a missing line reads as a
              card with a different shape, and the grid stops being scannable. */}
          <div className="text-[11.5px] text-txt-muted truncate">
            <Gauge className="w-3 h-3 inline-block mr-1.5 -mt-px text-txt-light" />
            {[a.make, a.model].filter(Boolean).join(" ") || "make and model not recorded"}
          </div>

          <div className="mt-auto pt-2 border-t border-border-light
                          flex items-center justify-between gap-2 text-[11px]">
            <span className="text-txt-light truncate"
              title={changedExactly(a.updated_at ?? a.created_at)}>
              {changedWhen(a.updated_at ?? a.created_at)}
              {changedBy(a) ? ` by ${changedBy(a)}` : ""}
            </span>
            <span className="shrink-0 inline-flex items-center gap-1 text-txt-light font-mono">
              <Link2 className="w-3 h-3" />
              {a.alias_count ? a.alias_systems : "none"}
            </span>
          </div>
        </button>
        </div>
      ))}
          </div>
        </section>
      ))}
    </div>
  );
}

/** Who owns it, in one place so the table and the cards cannot drift apart.
 *  A hired machine with no contractor recorded is shown as the gap it is
 *  rather than as the word "Hired", which was true and told you nothing. */
function OwnerCell({ a }: { a: Asset }) {
  const { value, missing } = ownerOf(a);
  if (value === "BAL") return <Chip tone="slate" dot={false}>BAL</Chip>;
  if (missing) {
    return (
      <Chip tone="rose" dot={false} title="Hired, but no contractor is recorded against it">
        owner missing
      </Chip>
    );
  }
  return <Chip tone="amber" dot={false}>{value}</Chip>;
}

function AliasAdder({ onAdd }: { onAdd: (system: string, code: string) => void }) {
  const [system, setSystem] = useState("TELEMATICS");
  const [code, setCode] = useState("");
  const submit = () => { if (code.trim()) { onAdd(system, code); setCode(""); } };
  return (
    <div className="flex flex-wrap items-center gap-2">
      <select value={system} onChange={(e) => setSystem(e.target.value)}
        className="bg-bg-base border border-border rounded-lg px-2.5 py-1.5 text-[12px] text-txt-primary focus:outline-none focus:border-gold">
        {["TELEMATICS", "HOTO", "WEIGHBRIDGE", "RFID", "SAP", "SECURITY", "LEGACY"].map((s) => (
          <option key={s} value={s}>{s}</option>
        ))}
      </select>
      <input value={code} onChange={(e) => setCode(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter") submit(); }}
        placeholder="The name that system uses, e.g. MAN18"
        className={`${inputClass} font-mono w-[280px] max-w-full py-1.5`} />
      <Button size="sm" variant="secondary" onClick={submit} disabled={!code.trim()}>
        <Link2 className="w-3.5 h-3.5" /> Link
      </Button>
    </div>
  );
}
