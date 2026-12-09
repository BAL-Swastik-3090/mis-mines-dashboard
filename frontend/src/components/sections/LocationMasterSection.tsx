"use client";
/**
 * The Location Master: one list of places, for every form in the dashboard.
 *
 * ── WHY THIS SCREEN REPLACED THE FACES LIST ─────────────────────────────────
 * A place in this mine was recorded in up to three tables at once. mine_face
 * held 17 working faces for the excavation plan; mines_rom_location held 5
 * for the ROM screens, with no uniqueness rule of any kind; and location held
 * 27 with 26 tables pointing at it. The same ground therefore had several
 * records — Pit Bottom West had FOUR, and one of them carried a note reading
 * "Awaiting the mine's word on whether this is BAL West", written three weeks
 * before anybody had a screen on which to answer it.
 *
 * This is that screen.
 *
 * ── PHASE 1: NOTHING IS REPOINTED ───────────────────────────────────────────
 * Every form still writes exactly where it wrote before. What this screen
 * does is maintain the master, record the wordings that reach it, and let
 * somebody say which row of an older master is the same ground as which
 * location. Phase 2 moves the forms, one at a time, following that map.
 *
 * It must follow the map and may not do arithmetic: face_no and location_id
 * are both small integers and they mean different places. Face 4 is Pit
 * Bottom West; location 4 is East.
 *
 * ── THE PANEL SUGGESTS, IT DOES NOT DECIDE ──────────────────────────────────
 * Each unplaced row is shown with a suggestion and with what that suggestion
 * ALREADY answers for. The commonest wrong merge is the second face being
 * pulled onto ground the first already holds — "East ob" looks exactly like
 * location "East", but location "East" is already Pit Bottom East. The screen
 * shows that in red and makes the person choose.
 */
import { Fragment, useMemo, useState } from "react";
import {
  AlertTriangle, Check, Layers, Loader2, MapPin, Plus, Undo2, X,
} from "lucide-react";
import {
  Alert, Button, Card, CardHeader, Chip, EmptyRow, Field, Td, Th, inputClass,
} from "@/components/minehub/ui";
import Toast from "@/components/minehub/Toast";
import {
  useLocationMaster, type MasterLocation, type UnplacedSource,
} from "@/hooks/useLocationMaster";
import MineFacesSection from "./MineFacesSection";

/** Which of the three older lists a row came from, in the width of a chip. */
const sourceLabel = (t: string) =>
  t === "mine_face" ? "face" : t === "mines_rom_location" ? "rom" : "shift";

/** How a suggestion was reached, in words a person can weigh. */
const HOW_SAYS: Record<string, { tone: "sky" | "amber"; text: string }> = {
  alias: { tone: "sky", text: "a wording already agreed points here" },
  name:  { tone: "sky", text: "the names match" },
  bare:  { tone: "amber", text: "matches only once ORE/OB is dropped — weakest" },
  typo:  { tone: "amber", text: "reads like a misspelling" },
};

const TYPE_TONE: Record<string, "sky" | "amber" | "slate" | "emerald"> = {
  FACE: "emerald", PIT: "emerald", BENCH: "emerald",
  DUMP: "amber", STOCKYARD: "amber", STOCKPILE: "amber",
  OTHER: "slate",
};

export default function LocationMasterSection() {
  const { data, saveLocation, placeSource, unplaceSource } = useLocationMaster();
  const [toast, setToast] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState({ name: "", location_type: "FACE",
                                        face_kind: "", note: "" });
  /** Per unplaced row: the location chosen, or "new" to give it its own. */
  const [choice, setChoice] = useState<Record<string, string>>({});

  const master = data.data;
  /** Everything already placed, so a mis-click is not a one-way door. */
  const placed = useMemo(() => master?.placed ?? [], [master]);
  const locations = useMemo(() => master?.locations ?? [], [master]);
  const unplaced = useMemo(() => master?.unplaced ?? [], [master]);
  const mayEdit = Boolean(master?.may_edit);

  const keyOf = (u: UnplacedSource) => `${u.source_table}#${u.source_id}`;

  /**
   * What the dropdown starts on.
   *
   * A suggestion is offered up front ONLY when the place it names answers for
   * nothing else yet. Where it already holds another record the default falls
   * back to "its own place", because that is the reversible choice: a place
   * added in error is deleted, while a merge pulls two sets of rows together
   * under one id and the mine's own record of which was which is gone. The
   * red warning beside it says to look; the default must not quietly do the
   * thing the warning is about.
   */
  const defaultChoice = (u: UnplacedSource) =>
    u.suggest && (u.taken_by.length === 0 || u.taken_by_same_name)
      ? String(u.suggest) : "new";

  /** Places grouped by type, which is how somebody looks for one. */
  const byType = useMemo(() => {
    const m = new Map<string, MasterLocation[]>();
    locations.forEach((l) => {
      const list = m.get(l.location_type) ?? [];
      list.push(l);
      m.set(l.location_type, list);
    });
    return [...m.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  }, [locations]);

  const say = (e: unknown, fallback: string) => {
    const d = (e as { response?: { data?: { detail?: string } } })
      ?.response?.data?.detail;
    setError(typeof d === "string" ? d : fallback);
  };

  const place = async (u: UnplacedSource) => {
    const picked = choice[keyOf(u)] ?? defaultChoice(u);
    setError(null);
    try {
      const body: Record<string, unknown> = {
        source_table: u.source_table, source_id: u.source_id,
      };
      if (picked === "new") {
        body.new_name = u.name;
        body.new_type = u.face_kind ? "FACE" : "OTHER";
        body.face_kind = u.face_kind ?? undefined;
      } else {
        body.location_id = Number(picked);
      }
      const r = await placeSource.mutateAsync(body);
      // Say how many filed rows moved. Placing one face can repoint
      // thousands, and somebody who clicked expecting a note on a list
      // should see that it was more than a note.
      const moved = Object.values(r.rows_repointed ?? {})
        .reduce((a: number, b) => a + Number(b), 0);
      const also = moved > 0
        ? ` ${moved.toLocaleString()} filed row${moved === 1 ? "" : "s"} now point there.`
        : "";
      setToast((picked === "new"
        ? `“${u.name}” added to the master as its own place.`
        : `“${u.name}” is now location #${r.location_id}.`) + also);
    } catch (e) { say(e, "That could not be placed."); }
  };

  const unplace = async (u: { source_table: string; source_id: number;
                              name: string }) => {
    setError(null);
    try {
      const r = await unplaceSource.mutateAsync({
        source_table: u.source_table, source_id: u.source_id });
      const moved = Object.values(r.rows_repointed ?? {})
        .reduce((a: number, b) => a + Number(b), 0);
      setToast(`“${u.name}” is back on the list to be placed.`
        + (moved > 0
           ? ` ${moved.toLocaleString()} filed row${moved === 1 ? "" : "s"} no longer name a place.`
           : ""));
    } catch (e) { say(e, "That could not be undone."); }
  };

  const addPlace = async () => {
    setError(null);
    try {
      await saveLocation.mutateAsync({
        name: draft.name, location_type: draft.location_type,
        face_kind: draft.face_kind || undefined,
        note: draft.note || undefined,
      });
      setToast(`“${draft.name}” added.`);
      setAdding(false);
      setDraft({ name: "", location_type: "FACE", face_kind: "", note: "" });
    } catch (e) { say(e, "That could not be added."); }
  };

  if (data.isLoading) {
    return (
      <div className="flex items-center gap-2 text-txt-muted text-[13px] p-6">
        <Loader2 className="h-4 w-4 animate-spin" /> Reading the location master…
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {error && <Alert tone="error">{error}</Alert>}

      {/* ── WHAT IS NOT ON THE MASTER YET ──────────────────────────────── */}
      {unplaced.length > 0 && (
        <Card>
          <CardHeader
            icon={AlertTriangle}
            tone="amber"
            title={`${unplaced.length} record${unplaced.length === 1 ? "" : "s"} not yet on the master`}
            subtitle="From the two older lists. Each is shown with what it resembles and how much data it carries. Nothing is merged until you say so."
          />
          <div className="overflow-x-auto">
            <table className="w-full text-[12.5px]">
              <thead>
                <tr>
                  <Th>From</Th><Th>Name</Th><Th className="text-right">Rows</Th>
                  <Th>Looks like</Th><Th>Place it as</Th><Th />
                </tr>
              </thead>
              <tbody>
                {unplaced.map((u) => {
                  const k = keyOf(u);
                  const picked = choice[k] ?? defaultChoice(u);
                  const how = u.how ? HOW_SAYS[u.how] : null;
                  // Shown against the SUGGESTION, not against the selection:
                  // the person needs the warning while deciding, not only
                  // after they have already picked the thing it warns about.
                  const clash = u.taken_by.length > 0 && !u.taken_by_same_name;
                  return (
                    <tr key={k} className="border-t border-line align-top">
                      <Td>
                        <span className="font-mono text-[11.5px] text-txt-muted">
                          {sourceLabel(u.source_table)} #{u.source_id}
                        </span>
                      </Td>
                      <Td>
                        <span className="font-semibold">{u.name}</span>
                        {u.face_kind && (
                          <Chip tone="slate" dot={false} className="ml-1.5">
                            {u.face_kind}
                          </Chip>
                        )}
                        {u.status !== "ACTIVE" && (
                          <Chip tone="slate" dot={false} className="ml-1.5">
                            not worked
                          </Chip>
                        )}
                        {u.note && (
                          <p className="text-[11.5px] text-txt-muted mt-0.5">{u.note}</p>
                        )}
                      </Td>
                      <Td className="text-right tabular-nums">{u.rows.toLocaleString()}</Td>
                      <Td>
                        {u.suggest_name ? (
                          <>
                            <span>#{u.suggest} {u.suggest_name}</span>
                            <span className="text-txt-light"> · {u.suggest_type}</span>
                            {how && (
                              <p className="text-[11.5px] text-txt-muted">{how.text}</p>
                            )}
                          </>
                        ) : (
                          <span className="text-txt-muted">nothing resembles it</span>
                        )}
                        {/* The warning that stops the commonest wrong merge. */}
                        {clash && (
                          <p className="text-[11.5px] text-rose-600 mt-0.5">
                            That place already answers for {u.taken_by.join("; ")}.
                            Only choose it if this is the same ground.
                          </p>
                        )}
                        {/* Same wording in two forms is the point, not a risk. */}
                        {u.taken_by.length > 0 && u.taken_by_same_name && (
                          <p className="text-[11.5px] text-txt-muted mt-0.5">
                            Already placed there under the same name, from{" "}
                            {u.taken_by.join("; ")}.
                          </p>
                        )}
                      </Td>
                      <Td>
                        <select
                          className={inputClass}
                          disabled={!mayEdit}
                          value={picked}
                          onChange={(e) =>
                            setChoice((p) => ({ ...p, [k]: e.target.value }))}
                        >
                          <option value="new">Add “{u.name}” as its own place</option>
                          {locations.map((l) => (
                            <option key={l.location_id} value={l.location_id}>
                              #{l.location_id} {l.name} · {l.location_type}
                            </option>
                          ))}
                        </select>
                      </Td>
                      <Td>
                        <Button size="sm" disabled={!mayEdit || placeSource.isPending}
                                onClick={() => void place(u)}>
                          <Check className="h-3.5 w-3.5" /> Place
                        </Button>
                      </Td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <p className="text-[12px] text-txt-muted px-3 pb-3">
            Placing a record writes down the wording too, so the same name is
            never asked about again — by any form.
          </p>
        </Card>
      )}

      {/* ── THE MASTER ─────────────────────────────────────────────────── */}
      <Card>
        <CardHeader
          icon={MapPin}
          title="Location Master"
          subtitle={`${locations.length} places · ${master?.aliases.length ?? 0} wordings resolve to them`}
          actions={mayEdit && (
            <Button size="sm" onClick={() => setAdding((v) => !v)}>
              <Plus className="h-3.5 w-3.5" /> Add a place
            </Button>
          )}
        />

        {adding && (
          <div className="px-3 pb-3 grid grid-cols-1 md:grid-cols-4 gap-2 items-end">
            <Field label="Name" required>
              <input className={inputClass} value={draft.name}
                     onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
            </Field>
            <Field label="Type">
              <select className={inputClass} value={draft.location_type}
                      onChange={(e) => setDraft({ ...draft, location_type: e.target.value })}>
                {(master?.types ?? []).map((t) => <option key={t}>{t}</option>)}
              </select>
            </Field>
            <Field label="Yields" hint="only for a place that is worked">
              <select className={inputClass} value={draft.face_kind}
                      onChange={(e) => setDraft({ ...draft, face_kind: e.target.value })}>
                <option value="">—</option>
                {(master?.face_kinds ?? []).map((k) => <option key={k}>{k}</option>)}
              </select>
            </Field>
            <div className="flex gap-2">
              <Button size="sm" variant="primary"
                      disabled={!draft.name.trim() || saveLocation.isPending}
                      onClick={() => void addPlace()}>Add</Button>
              <Button size="sm" variant="secondary"
                      onClick={() => setAdding(false)}>Cancel</Button>
            </div>
          </div>
        )}

        <div className="overflow-x-auto">
          <table className="w-full text-[12.5px]">
            <thead>
              <tr>
                <Th>#</Th><Th>Name</Th><Th>Code</Th><Th>Within</Th>
                <Th>Yields</Th><Th className="text-right">Wordings</Th>
                <Th className="text-right">Older records</Th><Th>Status</Th>
              </tr>
            </thead>
            <tbody>
              {byType.map(([type, list]) => (
                <Fragment key={type}>
                  <tr className="bg-slate-50">
                    <Td colSpan={8}>
                      <span className="text-[11px] font-semibold tracking-wide
                                       uppercase text-txt-muted">
                        {type}
                      </span>
                    </Td>
                  </tr>
                  {list.map((l) => (
                    <tr key={l.location_id} className="border-t border-line">
                      <Td className="font-mono text-[11.5px] text-txt-muted">
                        {l.location_id}
                      </Td>
                      <Td>
                        <span className="font-semibold">{l.name}</span>
                        {l.note && (
                          <p className="text-[11.5px] text-txt-muted">{l.note}</p>
                        )}
                      </Td>
                      <Td className="font-mono text-[11.5px]">{l.code}</Td>
                      <Td className="text-txt-muted">{l.parent_name ?? "—"}</Td>
                      <Td>
                        {l.face_kind
                          ? <Chip tone={TYPE_TONE[type] ?? "slate"} dot={false}>
                              {l.face_kind}
                            </Chip>
                          : <span className="text-txt-light">—</span>}
                      </Td>
                      <Td className="text-right tabular-nums">{l.aliases}</Td>
                      <Td className="text-right tabular-nums">
                        {l.linked_sources > 0 ? l.linked_sources : "—"}
                      </Td>
                      <Td>
                        <Chip tone={l.status === "ACTIVE" ? "emerald" : "slate"}
                              dot={false}>
                          {l.status === "ACTIVE" ? "in use" : l.status.toLowerCase()}
                        </Chip>
                      </Td>
                    </tr>
                  ))}
                </Fragment>
              ))}
              {locations.length === 0 && (
                <EmptyRow colSpan={8}>No locations yet.</EmptyRow>
              )}
            </tbody>
          </table>
        </div>
      </Card>

      {/* ── WHAT HAS BEEN PLACED, AND HOW TO TAKE IT BACK ──────────────── */}
      {placed.length > 0 && (
        <Card>
          <CardHeader
            icon={Check}
            tone="emerald"
            title={`${placed.length} record${placed.length === 1 ? "" : "s"} placed`}
            subtitle="Older-master rows somebody has said are the same ground as a location. Un-placing returns the row to the panel above; the wording it taught the master is kept."
          />
          <div className="overflow-x-auto">
            <table className="w-full text-[12.5px]">
              <thead>
                <tr>
                  <Th>From</Th><Th>Name</Th><Th>Is</Th>
                  <Th>Said by</Th><Th />
                </tr>
              </thead>
              <tbody>
                {placed.map((p) => (
                  <tr key={`${p.source_table}#${p.source_id}`}
                      className="border-t border-line">
                    <Td>
                      <span className="font-mono text-[11.5px] text-txt-muted">
                        {sourceLabel(p.source_table)} #{p.source_id}
                      </span>
                    </Td>
                    <Td className="font-semibold">{p.name}</Td>
                    <Td>
                      #{p.location_id} {p.location_name}
                      <span className="text-txt-light"> · {p.location_type}</span>
                      {p.note && (
                        <p className="text-[11.5px] text-txt-muted">{p.note}</p>
                      )}
                    </Td>
                    <Td className="text-txt-muted">{p.entry_id}</Td>
                    <Td>
                      <Button size="sm" variant="secondary"
                              disabled={!mayEdit || unplaceSource.isPending}
                              onClick={() => void unplace(p)}>
                        <Undo2 className="h-3.5 w-3.5" /> Un-place
                      </Button>
                    </Td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {/* ── THE FACE LIST, STILL THE EXCAVATION PLAN'S OWN ─────────────── */}
      <Card>
        <CardHeader
          icon={Layers}
          tone="slate"
          title="Mining faces"
          subtitle="Still the list the excavation plan picks from, and still maintained here, until Phase 2 points that plan at the master above."
        />
        <div className="px-1 pb-1">
          <MineFacesSection />
        </div>
      </Card>

      <Toast tone="success" message={toast} onClose={() => setToast(null)} />
    </div>
  );
}
