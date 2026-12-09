"use client";

/**
 * The labels the mine puts on machines.
 *
 * ── WHY ──────────────────────────────────────────────────────────────────────
 * The daily pre-deployment status sheet is full of them, and every one is
 * written inside a machine's name because there was nowhere else to put it:
 *
 *     SANY 480 (EXCAVATOR) (NEW)
 *     Excavator Zaxis-220-8 (Crusher)
 *     TATA HITACHI 210 (EXCAVATOR -BRAKER)
 *     Tata Hitachi 490-Geocore
 *
 * A label inside a name cannot be filtered, cannot be counted, and has to be
 * retyped identically by everybody who makes a list — so it never is, and the
 * same machine is "BRAKER" on one sheet and "Breaker" on the next.
 *
 * ── WHY CHOSEN, NOT TYPED ────────────────────────────────────────────────────
 * Free text on each machine gives you NEW, new, New and "NEW " inside a month,
 * and a filter that finds a quarter of what it should. Choosing from a
 * catalogue costs one extra step the first time a label is needed and nothing
 * after that — and renaming it then corrects every machine at once.
 *
 * ── WHY RETIRED RATHER THAN DELETED ──────────────────────────────────────────
 * Deleting a label would silently strip it from every machine carrying it, and
 * the mine would find out by noticing a list had got shorter. Retiring takes it
 * out of the picker and leaves the machines alone: withdrawn from future use,
 * not erased from the past.
 */

import React, { useCallback, useEffect, useState } from "react";
import { Loader2, Plus, Tag, Undo2, X } from "lucide-react";

import api from "@/lib/api";
import { Alert, Button, Chip, inputClass, TONE_DOT, type Tone } from "./ui";

export interface AssetTag {
  code: string;
  label: string;
  tone: Tone;
  is_active: boolean;
}

export interface CatalogueTag extends AssetTag {
  asset_tag_id: number;
  note: string | null;
  machines: number;
  in_operation: number;
}

/** The colours a label may wear. Matches the CHECK on asset_tag.tone — the
 *  database is the authority, and this list exists so the picker cannot offer
 *  one that would be refused. */
const TONES: Tone[] = ["emerald", "sky", "indigo", "violet", "teal",
                       "amber", "rose", "gold", "navy", "slate"];

function errorFrom(e: unknown, fallback: string): string {
  const d = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
  return typeof d === "string" ? d : fallback;
}

// ── the catalogue, fetched once per screen ───────────────────────────────────
export function useTagCatalogue() {
  const [tags, setTags] = useState<CatalogueTag[]>([]);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    try {
      const r = await api.get("/minehub/tags");
      setTags(r.data ?? []);
    } catch {
      setTags([]);                    // a label is not worth breaking a screen
    } finally { setLoading(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);
  return { tags, loading, reload: load };
}

// ── what a machine wears, on its row ─────────────────────────────────────────
export function TagChips({ tags, max }: { tags?: AssetTag[] | null; max?: number }) {
  if (!tags?.length) return null;
  const shown = max ? tags.slice(0, max) : tags;
  const hidden = tags.length - shown.length;
  return (
    <span className="inline-flex items-center gap-1 flex-wrap">
      {shown.map((t) => (
        <Chip key={t.code} tone={t.tone} dot={false}
              title={t.is_active ? t.label
                                 : `${t.label} — retired, but this machine still carries it`}
              className={t.is_active ? "" : "opacity-55"}>
          {t.label}
        </Chip>
      ))}
      {hidden > 0 && (
        <span className="text-[10.5px] font-semibold text-txt-light"
              title={tags.slice(shown.length).map((t) => t.label).join(", ")}>
          +{hidden}
        </span>
      )}
    </span>
  );
}

// ── putting them on and taking them off ──────────────────────────────────────
export function TagEditor({ assetId, fleetCode, tags, catalogue, mayManage,
                            onChanged, onCatalogueChanged }: {
  assetId: number;
  fleetCode: string;
  tags?: AssetTag[] | null;
  catalogue: CatalogueTag[];
  mayManage: boolean;
  onChanged: () => void;
  onCatalogueChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [fresh, setFresh] = useState("");

  // WHAT THIS MACHINE WEARS, ONCE SOMEBODY HAS TOUCHED IT.
  //
  // The prop is the register's copy, and it only catches up after a save has
  // round-tripped and the whole list has been fetched again. Reading the set
  // from it meant the SECOND click of two quick ones computed its set from
  // before the first — so ticking Crusher then New said "now NEW and no
  // longer CRUSHER" and silently took the first one off again.
  //
  // The endpoint already answers with the resulting set, so that is what is
  // held here. Cleared when the editor moves to another machine.
  const [mine, setMine] = useState<AssetTag[] | null>(null);
  useEffect(() => { setMine(null); setSaid(null); setError(null); }, [assetId]);

  const worn = new Set((mine ?? tags ?? []).map((t) => t.code));

  // Retired labels this machine still carries stay offered, so they can be
  // taken off. A label you can see but cannot remove is a dead end.
  const offer = catalogue.filter((t) => t.is_active || worn.has(t.code));

  const save = async (codes: string[]) => {
    setBusy(true); setError(null);
    try {
      const r = await api.put(`/minehub/assets/${assetId}/tags`, { codes });
      setMine(r.data?.tags ?? []);
      setSaid(r.data?.message ?? null);
      onChanged();
    } catch (e) {
      setError(errorFrom(e, "Those labels could not be saved."));
    } finally { setBusy(false); }
  };

  const toggle = (code: string) => {
    const next = worn.has(code)
      ? [...worn].filter((c) => c !== code)
      : [...worn, code];
    void save(next);
  };

  const create = async () => {
    const label = fresh.trim();
    if (!label) return;
    setBusy(true); setError(null);
    try {
      const r = await api.post("/minehub/tags", { label });
      onCatalogueChanged();
      setFresh(""); setAdding(false);
      await save([...worn, r.data.code]);
    } catch (e) {
      setError(errorFrom(e, "That label could not be added."));
      setBusy(false);
    }
  };

  if (!mayManage) {
    return tags?.length ? (
      <div className="flex items-center gap-2 flex-wrap">
        <TagChips tags={tags} />
      </div>
    ) : (
      <p className="text-[12px] text-txt-light">
        No labels on {fleetCode}.
      </p>
    );
  }

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-1.5 flex-wrap">
        {offer.map((t) => {
          const on = worn.has(t.code);
          return (
            <button key={t.code} type="button" disabled={busy}
              onClick={() => toggle(t.code)}
              title={t.is_active
                ? (on ? `Take ${t.label} off ${fleetCode}`
                      : `Put ${t.label} on ${fleetCode}`)
                : `${t.label} is retired — it can come off, but not back on`}
              className={`transition-opacity ${busy ? "opacity-50" : "hover:opacity-80"}`}>
              <Chip tone={t.tone} dot={false}
                    className={on ? "ring-2" : "opacity-45 grayscale-[35%]"}>
                {t.label}
              </Chip>
            </button>
          );
        })}

        {adding ? (
          <span className="inline-flex items-center gap-1">
            <input autoFocus value={fresh} maxLength={40}
              onChange={(e) => setFresh(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") { e.preventDefault(); void create(); }
                if (e.key === "Escape") { setAdding(false); setFresh(""); }
              }}
              placeholder="New label…"
              className={`${inputClass} !py-1 !text-[12px] w-36`} />
            <Button size="sm" variant="primary" disabled={busy || !fresh.trim()}
                    onClick={() => void create()}>
              {busy ? <Loader2 className="w-3 h-3 animate-spin" /> : "Add"}
            </Button>
            <button type="button" onClick={() => { setAdding(false); setFresh(""); }}
                    className="text-txt-light hover:text-rose">
              <X className="w-3.5 h-3.5" />
            </button>
          </span>
        ) : (
          <button type="button" onClick={() => setAdding(true)} disabled={busy}
            className="inline-flex items-center gap-1 rounded-full border border-dashed
                       border-border-light px-2 py-0.5 text-[10.5px] font-semibold
                       text-txt-light hover:text-navy hover:border-navy/40">
            <Plus className="w-3 h-3" /> New label
          </button>
        )}
      </div>

      {error && <Alert tone="error">{error}</Alert>}
      {!error && said && <p className="text-[11.5px] text-txt-muted">{said}</p>}
    </div>
  );
}

// ── the catalogue itself ─────────────────────────────────────────────────────
export function TagManager({ tags, mayManage, onChanged, onFilter }: {
  tags: CatalogueTag[];
  mayManage: boolean;
  onChanged: () => void;
  /** Narrow the register to a label, from the catalogue. */
  onFilter?: (code: string) => void;
}) {
  const [busy, setBusy] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const [editing, setEditing] = useState<number | null>(null);
  const [name, setName] = useState("");
  const [fresh, setFresh] = useState("");
  const [making, setMaking] = useState(false);

  const change = async (id: number, patch: Record<string, unknown>) => {
    setBusy(id); setError(null);
    try {
      const r = await api.patch(`/minehub/tags/${id}`, patch);
      setSaid(r.data?.message ?? null);
      setEditing(null);
      onChanged();
    } catch (e) {
      setError(errorFrom(e, "That label could not be changed."));
    } finally { setBusy(null); }
  };

  const create = async () => {
    const label = fresh.trim();
    if (!label) return;
    setBusy(-1); setError(null);
    try {
      const r = await api.post("/minehub/tags", { label });
      setSaid(r.data?.message ?? null);
      setFresh(""); setMaking(false);
      onChanged();
    } catch (e) {
      setError(errorFrom(e, "That label could not be added."));
    } finally { setBusy(null); }
  };

  const live = tags.filter((t) => t.is_active);
  const retired = tags.filter((t) => !t.is_active);

  return (
    <div className="space-y-3">
      <p className="text-[12px] text-txt-muted leading-relaxed">
        What the mine calls its machines. These are the brackets already being
        typed into names on the daily status sheet — <em>(NEW)</em>,{" "}
        <em>(Crusher)</em>, <em>-Geocore</em> — put somewhere a filter can
        reach them. A machine may carry as many as apply.
      </p>

      {error && <Alert tone="error">{error}</Alert>}
      {!error && said && <Alert tone="success">{said}</Alert>}

      <div className="rounded-lg border border-border-light overflow-hidden">
        {live.map((t) => (
          <div key={t.asset_tag_id}
            className="flex items-center gap-2 px-3 py-2 border-b border-border-light
                       last:border-0 hover:bg-bg-soft">
            {editing === t.asset_tag_id ? (
              <input autoFocus value={name} maxLength={40}
                onChange={(e) => setName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void change(t.asset_tag_id, { label: name });
                  if (e.key === "Escape") setEditing(null);
                }}
                className={`${inputClass} !py-1 !text-[12px] w-40`} />
            ) : (
              <button type="button" disabled={!onFilter}
                onClick={() => onFilter?.(t.code)}
                title={onFilter ? `Show the machines carrying ${t.label}` : undefined}
                className={onFilter ? "hover:opacity-75" : ""}>
                <Chip tone={t.tone} dot={false}>{t.label}</Chip>
              </button>
            )}

            <span className="text-[11px] text-txt-light font-mono">{t.code}</span>

            <span className="ml-auto flex items-center gap-3">
              {/* The count is what makes this honest. A label on nothing is
                  either brand new or abandoned, and the mine cannot tell
                  which without being told how many machines wear it. */}
              <span className="text-[11.5px] text-txt-muted tabular-nums">
                {t.machines === 0 ? "on no machine"
                  : `${t.machines} machine${t.machines === 1 ? "" : "s"}`}
                {t.in_operation > 0 && t.in_operation !== t.machines
                  && `, ${t.in_operation} working`}
              </span>

              {mayManage && (
                <span className="flex items-center gap-1">
                  {/* A swatch is a colour, not a chip with the padding
                      squeezed out of it. TONE_DOT is the solid class for
                      each tone, which is exactly what a swatch needs. */}
                  {TONES.map((tone) => (
                    <button key={tone} type="button" aria-label={`Colour it ${tone}`}
                      onClick={() => void change(t.asset_tag_id, { tone })}
                      title={tone}
                      className={`w-3.5 h-3.5 rounded-full transition-transform
                                  ${TONE_DOT[tone]}
                                  ${tone === t.tone
                                    ? "ring-2 ring-offset-1 ring-navy scale-110"
                                    : "opacity-60 hover:opacity-100 hover:scale-110"}`} />
                  ))}
                </span>
              )}

              {mayManage && (
                <>
                  <button type="button" disabled={busy === t.asset_tag_id}
                    onClick={() => { setEditing(t.asset_tag_id); setName(t.label); }}
                    className="text-[11px] font-semibold text-txt-light hover:text-navy">
                    Rename
                  </button>
                  <button type="button" disabled={busy === t.asset_tag_id}
                    onClick={() => void change(t.asset_tag_id, { is_active: false })}
                    title={t.machines
                      ? `The ${t.machines} machine${t.machines === 1 ? "" : "s"} carrying it keep it`
                      : "Take it out of the picker"}
                    className="text-[11px] font-semibold text-txt-light hover:text-rose">
                    Retire
                  </button>
                </>
              )}
            </span>
          </div>
        ))}

        {live.length === 0 && (
          <p className="px-3 py-4 text-[12px] text-txt-light text-center">
            No labels yet.
          </p>
        )}
      </div>

      {mayManage && (making ? (
        <div className="flex items-center gap-2">
          <input autoFocus value={fresh} maxLength={40}
            onChange={(e) => setFresh(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void create();
              if (e.key === "Escape") { setMaking(false); setFresh(""); }
            }}
            placeholder="What is it called? — Hired, Night shift only, Patra Carrier…"
            className={`${inputClass} !py-1.5 !text-[12.5px] flex-1`} />
          <Button variant="primary" size="sm" disabled={busy === -1 || !fresh.trim()}
                  onClick={() => void create()}>
            {busy === -1 ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : "Add label"}
          </Button>
          <Button size="sm" onClick={() => { setMaking(false); setFresh(""); }}>
            Cancel
          </Button>
        </div>
      ) : (
        <Button size="sm" onClick={() => setMaking(true)}>
          <Plus className="w-3.5 h-3.5" /> Add a label
        </Button>
      ))}

      {retired.length > 0 && (
        <div>
          <p className="text-[10.5px] font-bold uppercase tracking-wide text-txt-light mb-1.5">
            Retired — still on the machines that had them
          </p>
          <div className="flex items-center gap-1.5 flex-wrap">
            {retired.map((t) => (
              <span key={t.asset_tag_id} className="inline-flex items-center gap-1">
                <Chip tone={t.tone} dot={false} className="opacity-50">{t.label}</Chip>
                <span className="text-[10.5px] text-txt-light tabular-nums">
                  {t.machines}
                </span>
                {mayManage && (
                  <button type="button" title="Put it back in the picker"
                    onClick={() => void change(t.asset_tag_id, { is_active: true })}
                    className="text-txt-light hover:text-emerald">
                    <Undo2 className="w-3 h-3" />
                  </button>
                )}
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

export const TagIcon = Tag;
