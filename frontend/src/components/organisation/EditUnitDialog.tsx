"use client";

/**
 * Change anything about a department.
 *
 * Only the purpose was editable before, so a department carried whatever name
 * and code the September import gave it, forever. A chart HR maintains has to
 * let HR maintain it.
 *
 * THE CODE IS EDITABLE and says what it is for. Nothing looks a unit up by a
 * particular code at runtime, so locking it was protecting a rule that did
 * not exist — but migration files quote codes, so a rename is a real decision
 * and the dialog says so rather than letting it feel like a label change.
 *
 * Which arm — mine, plant, corporate, shared — is here too. It is what keeps
 * a finance department at the mine out of the mine's own chain, and it was
 * set by a migration with no way for anybody else to change it.
 */

import React, { useMemo, useState } from "react";
import { Loader2, X } from "lucide-react";

export interface EditableUnit {
  org_unit_id: number;
  name: string;
  code: string;
  unit_type: string;
  scope?: string | null;
  parent_id: number | null;
  purpose: string | null;
  status: string;
}

interface Props {
  unit: EditableUnit;
  units: Array<{ org_unit_id: number; name: string; code: string; parent_id: number | null }>;
  busy: boolean;
  error: string | null;
  onCancel: () => void;
  onSave: (body: Record<string, unknown>) => void;
}

const KINDS: Array<[string, string]> = [
  ["SITE", "Site — the whole place"],
  ["DIVISION", "Division — sits above departments"],
  ["DEPARTMENT", "Department"],
  ["SECTION", "Section — part of a department"],
];

const SCOPES: Array<[string, string]> = [
  ["MINE", "Mine — part of Kaliapani"],
  ["PLANT", "Plant"],
  ["CORPORATE", "Corporate — above the mine"],
  ["SHARED", "Shared — serves more than one"],
];

export default function EditUnitDialog({ unit, units, busy, error, onCancel, onSave }: Props) {
  const [name, setName] = useState(unit.name);
  const [code, setCode] = useState(unit.code);
  const [kind, setKind] = useState(unit.unit_type);
  const [scope, setScope] = useState(unit.scope ?? "MINE");
  const [parent, setParent] = useState<string>(
    unit.parent_id != null ? String(unit.parent_id) : "");
  const [purpose, setPurpose] = useState(unit.purpose ?? "");

  // Everything at or under this unit is out: a department cannot sit inside
  // itself, and the endpoint walks up to refuse it anyway.
  const parents = useMemo(() => {
    const under = new Set<number>([unit.org_unit_id]);
    let grew = true;
    while (grew) {
      grew = false;
      units.forEach((u) => {
        if (u.parent_id != null && under.has(u.parent_id) && !under.has(u.org_unit_id)) {
          under.add(u.org_unit_id); grew = true;
        }
      });
    }
    return units.filter((u) => !under.has(u.org_unit_id))
                .sort((a, b) => a.name.localeCompare(b.name));
  }, [units, unit]);

  const codeChanged = code.trim().toUpperCase() !== unit.code;

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-navy/30 p-4">
      <div className="w-full max-w-lg rounded-2xl bg-white shadow-xl">
        <div className="flex items-start gap-3 border-b border-border-light px-5 py-3">
          <div className="min-w-0">
            <h3 className="text-[14px] font-bold text-navy">{unit.name}</h3>
            <p className="text-[11.5px] text-txt-muted">Change the department itself</p>
          </div>
          <button type="button" onClick={onCancel} aria-label="Close"
                  className="ml-auto rounded p-1 text-txt-light hover:bg-slate-100">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="max-h-[70vh] space-y-3 overflow-y-auto px-5 py-4">
          <label className="block">
            <span className="mb-1 block text-[11px] font-semibold uppercase
                             tracking-wide text-txt-light">Name</span>
            <input value={name} onChange={(e) => setName(e.target.value)}
              id="unit-name" autoFocus
              className="w-full rounded-lg border border-border-light px-3 py-2
                         text-[13px] outline-none focus:border-indigo-400" />
          </label>

          <label className="block">
            <span className="mb-1 block text-[11px] font-semibold uppercase
                             tracking-wide text-txt-light">Code</span>
            <input value={code}
              onChange={(e) => setCode(e.target.value.toUpperCase())}
              id="unit-code"
              className="w-full rounded-lg border border-border-light px-3 py-2
                         font-mono text-[13px] outline-none focus:border-indigo-400" />
            <span className="mt-1 block text-[10.5px] text-txt-light">
              Capitals, numbers and underscores. This is how migrations and the
              SAP mapping name this department.
            </span>
            {codeChanged && (
              <span className="mt-1 block rounded bg-amber-50 px-2 py-1 text-[10.5px]
                               text-amber-900">
                Changing a code is more than a label. Anything written later that
                names <strong>{unit.code}</strong> will not find this department.
              </span>
            )}
          </label>

          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="mb-1 block text-[11px] font-semibold uppercase
                               tracking-wide text-txt-light">Kind</span>
              <select value={kind} onChange={(e) => setKind(e.target.value)}
                id="unit-kind"
                className="w-full rounded-lg border border-border-light px-3 py-2
                           text-[13px] outline-none focus:border-indigo-400">
                {KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            </label>

            <label className="block">
              <span className="mb-1 block text-[11px] font-semibold uppercase
                               tracking-wide text-txt-light">Which arm</span>
              <select value={scope} onChange={(e) => setScope(e.target.value)}
                id="unit-scope"
                className="w-full rounded-lg border border-border-light px-3 py-2
                           text-[13px] outline-none focus:border-indigo-400">
                {SCOPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            </label>
          </div>

          <label className="block">
            <span className="mb-1 block text-[11px] font-semibold uppercase
                             tracking-wide text-txt-light">Sits under</span>
            <select value={parent} onChange={(e) => setParent(e.target.value)}
              id="unit-parent"
              className="w-full rounded-lg border border-border-light px-3 py-2
                         text-[13px] outline-none focus:border-indigo-400">
              <option value="">Nothing — it stands on its own</option>
              {parents.map((u) => (
                <option key={u.org_unit_id} value={u.org_unit_id}>{u.name}</option>
              ))}
            </select>
            <span className="mt-1 block text-[10.5px] text-txt-light">
              This is the department list, not the reporting line. Who a post
              reports to is set on the post.
            </span>
          </label>

          <label className="block">
            <span className="mb-1 block text-[11px] font-semibold uppercase
                             tracking-wide text-txt-light">What it is for</span>
            <textarea value={purpose} onChange={(e) => setPurpose(e.target.value)}
              id="unit-purpose" rows={3}
              placeholder="So the next person reading this knows what it covers"
              className="w-full rounded-lg border border-border-light px-3 py-2
                         text-[13px] outline-none focus:border-indigo-400" />
          </label>

          {error && (
            <p className="rounded-lg bg-rose-50 px-3 py-2 text-[11.5px] text-rose-700">
              {error}
            </p>
          )}
        </div>

        <div className="flex justify-end gap-2 border-t border-border-light px-5 py-3">
          <button type="button" onClick={onCancel}
                  className="rounded-lg px-3 py-1.5 text-[12px] font-semibold
                             text-txt-muted hover:bg-slate-100">
            Cancel
          </button>
          <button type="button" disabled={busy || !name.trim() || !code.trim()}
            onClick={() => onSave({
              name: name.trim(),
              code: code.trim().toUpperCase(),
              unit_type: kind,
              scope,
              parent_id: parent ? Number(parent) : null,
              purpose,
            })}
            className="inline-flex items-center gap-1.5 rounded-lg bg-navy px-3 py-1.5
                       text-[12px] font-semibold text-white hover:bg-navy/90
                       disabled:opacity-40">
            {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            Save
          </button>
        </div>
      </div>
    </div>
  );
}
