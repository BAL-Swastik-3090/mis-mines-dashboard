"use client";

import { LABEL_CLASS } from "./tokens";

export type SpecCol<T> = {
  key: string;
  head: string;
  /** Right for anything numeric. Figures that are not right-aligned cannot be
   *  compared down a column, which is the only reason to put them in one. */
  align?: "left" | "right";
  render: (row: T) => React.ReactNode;
};

/**
 * The ledger table — hairline rules, mono column heads, figures that line up.
 *
 * ── WHY A COMPONENT RATHER THAN A STYLED <table> ────────────────────────────
 * There are thirty-odd tables on this dashboard and no two of them agree. Some
 * right-align tonnages, some do not. Some use tabular numerals, most do not,
 * so a column of figures is ragged and cannot be read downward. Several give
 * every row a border and a hover, which turns a table of eight rows into eight
 * objects with no relationship. That drift is what happens to a pattern that
 * lives in thirty files.
 *
 * ── TABULAR NUMERALS ARE NOT COSMETIC ───────────────────────────────────────
 * In a proportional face a 1 is narrower than a 7, so 1,141.50 and 7,747.50
 * end at different places and the decimal points in a column wander. On a
 * screen where somebody is checking whether this morning's figure matches the
 * book, a wandering decimal point is the difference between seeing an error
 * and scrolling past it. `tabular-nums` is applied to every right-aligned
 * column automatically — a caller cannot forget it.
 *
 * ── IT DOES NOT SORT, FILTER OR PAGINATE ────────────────────────────────────
 * Deliberately. Those belong to the screen, which knows what the rows mean and
 * where they came from; a table component that owns them ends up owning the
 * data layer too. This renders rows in the order it is handed them.
 */
export default function SpecTable<T>({
  cols,
  rows,
  getKey,
  empty = "No rows",
  className = "",
}: {
  cols: SpecCol<T>[];
  rows: T[];
  getKey: (row: T, i: number) => string;
  /** What to show instead of an empty grid. An empty table should look
   *  deliberately empty, not like one that failed to load. */
  empty?: string;
  className?: string;
}) {
  if (rows.length === 0) {
    return (
      <p className={`py-6 text-center font-jetbrains text-[11px] uppercase
                     tracking-[.14em] text-txt-light ${className}`}>
        {empty}
      </p>
    );
  }

  return (
    <div className={`overflow-x-auto ${className}`}>
      <table className="w-full border-collapse">
        <thead>
          <tr>
            {cols.map((c) => (
              <th
                key={c.key}
                className={`${LABEL_CLASS} !tracking-[.16em] whitespace-nowrap
                            border-b border-border px-3 pb-2 pt-0
                            ${c.align === "right" ? "text-right" : "text-left"}`}
              >
                {c.head}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={getKey(r, i)} className="border-b border-border-light">
              {cols.map((c) => (
                <td
                  key={c.key}
                  className={`px-3 py-2.5 text-[13px] text-txt-primary
                              ${c.align === "right"
                                ? "text-right font-jetbrains tabular-nums"
                                : "text-left"}`}
                >
                  {c.render(r)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
