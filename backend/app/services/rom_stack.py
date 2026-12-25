"""The ROM stack: what the mine built out of its ROM, and the number it ships under.

A STACK IS A PARENT, ITS LINES ARE CHILDREN. One stack is several lines, and a
line is "this much of that ROM sample went into this stack" -- a SHARE of a
sample, not the sample. The mine's workbook proves it has to be: 3 November
carries a 27-trip sample of which nineteen trips went into one stack and the
rest into another.

A stack also spans days, and out of order -- stack 414 carries 31 October, 1
and 2 November -- which is why the stack has a creation date of its own and
every line keeps its own production date.

── NOTHING THAT CAN BE COMPUTED IS STORED ──────────────────────────────────
The workbook's WET AVG line is a weighted mean of the lines beneath it and is
typed by hand. THIRTEEN of its seventy-four do not reproduce from their own
lines; the other sixty-one are exact. So the method is right and those
thirteen are typing drift, and computing the line removes the whole class of
error rather than carrying it forward. Same for the Cr/Fe ratio, for the
reason services/rom_entry.py gives.

THE WEIGHT IS TONNAGE, NOT TRIPS. The workbook weights by trips, which assumes
every trip is the same size, and they are not -- its own stacks run from 6.7
to 12.2 MT a trip. The mine dropped trips from this form, so the weight is the
quantity that actually went in.

── THE NUMBER, AND WHY IT IS SEVEN CHARACTERS AND NOT TEN ──────────────────
A stack despatches under a SAP batch, and that batch is the only link between
what the mine stacked and what SAP shipped. All 855 batches ever despatched to
BAL are exactly ten characters: a month letter, a TWO-digit year, then seven
digits that are stack-specific.

Those seven cannot be derived. Both the ...1300 form and the ...300 form run
side by side every month and both are the mine's own -- November 2026 has
K261300414 and K263004121, and the workbook carries 414 and 4121 against them.

What IS reliable is the letter, the year and the LAST FOUR DIGITS: across all
855 batches, no two different batches share those three. So the key is

    month letter || two-digit year || four-digit tail      e.g.  K260414

and despatch is matched on `left(batch,3) || right(batch,4) = stack_key`.
A PLAIN EQUALITY JOIN ON BATCH RETURNS NOTHING, which is the one thing a
reader of this file has to know. The real ten-character batch is stored in
despatch_batch once SAP has posted it, and the match above is what finds it.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

# DESTINATIONS is re-exported rather than redefined: one vocabulary, in
# one place, so the two forms cannot come to disagree about what a
# parcel may be marked.
from app.services.rom_entry import (DEFAULT_DESTINATION, DESTINATIONS,
                                    block_number,
                                    ratio)
from app.services.sap_source import DESPATCHED, one_row_per_truck

#: This one runs on the MineHub session directly rather than through
#: sap_session, so the search path does not reach the feed and the
#: subquery has to name the schema the way the FROM clause does.
_ONE_TRUCK = one_row_per_truck("sap_odata_api.zsd_outbound_despatch")

# THE SIX THE MINE NAMED (24 Nov 2026). Shifting material is a shift value
# rather than a flag beside A/B/C because that is how their sheet reads and
# how they asked for the dropdown. The workbook spells these fourteen ways --
# 'A(Shifting material)', '(A) shifting material', 'B shifting', 'A+B', 'CON'
# and two blanks -- and this list is what stops that.
SHIFTS: tuple[str, ...] = (
    "A", "B", "C",
    "A(Shifting material)",
    "B(Shifting material)",
    "C(Shifting material)",
)

# The three that exist on the day-wise ROM analysis, and so the three a
# production date and shift can fetch anything for. The other three are typed.
ROM_SHIFTS = ("A", "B", "C")

# What a line save is allowed to write, and therefore what the audit log
# compares. stack_id and entry_id are not figures and are not in here.
#
# destination (migration 145) is one of these because it behaves like the
# grade beside it: fetched from the sample, overridable here, and audited.
# NOT to be confused with the stack's own material_type -- that bands the
# HEAP (HG/MG/LG/COB), this routes the PARCEL (FINES/COB).
LINE_FIELDS = ("rom_id", "on_date", "shift", "location_id",
               "block_mrl", "block_cr2o3_pct",
               "block_x", "block_y", "block_z",
               "cr2o3_pct", "feo_pct", "moisture_pct", "qty_mt",
               "destination")
STACK_FIELDS = ("created_on", "stack_no", "despatch_batch", "note")

# What a COB stack carries on its header in place of lines. Compared by the
# audit log the same way LINE_FIELDS are, because for a COB stack these ARE
# the figures -- there is no line whose change would otherwise record it.
COB_FIELDS = ("qty_mt", "cr2o3_pct", "feo_pct", "moisture_pct")

# The four values material_type may take. HG/MG/LG are the mine's own royalty
# bands; COB is the beneficiation plant's product, which is a different
# material and not a position on the grade scale. See migration 140.
MATERIAL_TYPES = ("HG", "MG", "LG", "COB")


def is_cob(material_type: str | None) -> bool:
    """A COB stack is the one shape that carries figures instead of lines."""
    return str(material_type or "").upper() == "COB"


def is_shifting(shift: str) -> bool:
    """Shifting material has no ROM sample behind it and never can have.

    The table enforces this too -- see migration 135's
    chk_mines_rom_stack_line_shifting_has_no_sample. Checked in both places
    because the screen needs to know before it offers to fetch anything, and
    the table needs to know because the screen is not the only way in.
    """
    return "Shifting" in shift


def stack_key(created_on: date, stack_no: str) -> str:
    """month letter + two-digit year + four-digit tail.

    THE SAME EXPRESSION THE DATABASE GENERATES, in Python, so the screen can
    show the number before the row exists. The column is GENERATED ALWAYS, so
    this is never written -- if the two ever disagreed the database's answer
    is the real one, and the test in the rehearsal harness is what keeps them
    from disagreeing.

    A=Jan ... L=Dec. Two digits of year, NOT three: 2026 is 26. A three-digit
    "260" reading looks right on one family of batches and breaks on the rest,
    and in 2030 it would collide head-on with the ...300 form.
    """
    return (chr(64 + created_on.month)
            + f"{created_on.year % 100:02d}"
            + pad_no(stack_no))


def pad_no(raw: str | int) -> str:
    """The tail, four digits, zero-padded.

    NOT COSMETIC. The workbook writes 414 where the batch ends 0414; typed raw
    those are different strings and the despatch link silently finds nothing.
    """
    return f"{str(raw).strip():0>4}"


# ── reading ─────────────────────────────────────────────────────────────────

_STACK_SELECT = """
    SELECT s.stack_id, s.created_on, s.stack_no, s.stack_key,
           s.despatch_batch, s.note, s.material_type,
           s.qty_mt, s.cr2o3_pct, s.feo_pct, s.moisture_pct,
           s.entry_id, s.entry_date, s.updated_at, s.updated_by
      FROM minehub.mines_rom_stack s
"""

_LINE_SELECT = """
    SELECT n.line_id, n.stack_id, n.rom_id, n.on_date, n.shift,
           n.location_id, l.name AS location,
           n.block_mrl, n.block_cr2o3_pct,
           n.block_x, n.block_y, n.block_z,
           n.cr2o3_pct, n.feo_pct, n.moisture_pct, n.qty_mt,
           n.destination, n.amended
      FROM minehub.mines_rom_stack_line n
      LEFT JOIN minehub.mines_rom_location l ON l.location_id = n.location_id
"""


def _line(r: Any) -> dict:
    d = dict(r)
    for k in ("block_cr2o3_pct", "cr2o3_pct", "feo_pct", "moisture_pct",
              "qty_mt"):
        d[k] = float(d[k]) if d[k] is not None else None
    # block_mrl stays a STRING -- a bench level is sometimes a span ("80-82")
    # that no float can carry. Same rule as the ROM entry.
    d["on_date"] = d["on_date"].isoformat()
    d["ratio"] = ratio(d["cr2o3_pct"], d["feo_pct"])
    d["is_shifting"] = is_shifting(d["shift"])
    # Assembled here exactly as it is on the sample (migration 146), from this
    # line's own parts -- which may have been overtyped, and the number then
    # says so of its own accord.
    d["block_number"] = block_number(d["block_mrl"], d["block_x"],
                                     d["block_y"], d["block_z"])
    return d


def _stack(r: Any) -> dict:
    d = dict(r)
    d["created_on"] = d["created_on"].isoformat()
    # CHARACTER(4) comes back space-padded on some drivers. The key is
    # generated from the stored value and is correct either way, but the tail
    # is shown on screen beside it and ' 414' would read as a different number.
    d["stack_no"] = str(d["stack_no"]).strip()
    for k in ("entry_date", "updated_at"):
        d[k] = d[k].isoformat() if d[k] is not None else None
    # A COB stack's figures live here rather than on lines it does not have.
    # numeric comes back as Decimal, which JSON cannot carry.
    for k in COB_FIELDS:
        d[k] = float(d[k]) if d.get(k) is not None else None
    d["is_cob"] = is_cob(d.get("material_type"))
    return d


def summarise_stack(stack: dict | None, lines: list[dict]) -> dict:
    """The line the screen shows above the figures, whichever shape it is.

    An ore stack is an assembly, so its summary is the weighted mean of what
    went into it. A COB stack is not: it has no lines to weight, and its own
    four figures ARE the summary. Taking summarise() over its empty line list
    would answer `0 MT, no assay` for a stack that plainly has both, which
    reads as a stack somebody forgot to fill in.
    """
    if stack is not None and stack.get("is_cob"):
        cr, fe = stack.get("cr2o3_pct"), stack.get("feo_pct")
        return {
            # Not nought and not one. A COB stack has no lines by rule, and
            # saying "0 lines" invites somebody to go looking for them.
            "lines": None,
            "qty_mt": stack.get("qty_mt"),
            "cr2o3_pct": cr,
            "feo_pct": fe,
            "moisture_pct": stack.get("moisture_pct"),
            "ratio": ratio(cr, fe),
            # Block model, shifting and amendment are all properties of a ROM
            # parcel. A concentrate stack never had one.
            "block_cr2o3_pct": None,
            "shifting_lines": 0,
            "amended_lines": 0,
        }
    return summarise(lines)


def summarise(lines: list[dict]) -> dict:
    """The stack's WET AVG line, computed from its own lines.

    Weighted by qty_mt. A line missing a figure is left out of BOTH sides of
    the division: counting its tonnage in the denominator would drag the mean
    towards nought in proportion to how much was never measured, which reads
    as a poor grade rather than as a partial one.
    """
    qty = sum(ln["qty_mt"] or 0.0 for ln in lines)

    def w(field: str) -> float | None:
        num = den = 0.0
        for ln in lines:
            v, q = ln.get(field), ln.get("qty_mt")
            if v is None or q is None:
                continue
            num += float(v) * float(q)
            den += float(q)
        return round(num / den, 3) if den > 0 else None

    cr, fe = w("cr2o3_pct"), w("feo_pct")
    return {
        "lines": len(lines),
        "qty_mt": round(qty, 3),
        "cr2o3_pct": cr,
        "feo_pct": fe,
        "moisture_pct": w("moisture_pct"),
        # From the weighted assays, NOT a weighted mean of the lines' own
        # ratios. A mean of ratios is not the ratio of the means, and the
        # workbook's own WET AVG line takes it this way.
        "ratio": ratio(cr, fe),
        "block_cr2o3_pct": w("block_cr2o3_pct"),
        "shifting_lines": sum(1 for ln in lines if ln["is_shifting"]),
        "amended_lines": sum(1 for ln in lines if ln["amended"]),
    }


def lines_of(pg: Session, stack_id: int) -> list[dict]:
    return [_line(r) for r in pg.execute(
        text(_LINE_SELECT + " WHERE n.stack_id = :s"
                            " ORDER BY n.on_date, n.shift, n.line_id"),
        {"s": stack_id}).mappings()]


def find_stack(pg: Session, created_on: date, stack_no: str) -> dict | None:
    """One stack by the two things the user types. None if it is not built yet.

    BY THE KEY, not by the pair. They determine each other, but the key is
    what carries the unique index and what despatch is matched on, so looking
    it up any other way would be a second route to the same row that could
    one day disagree with the first.
    """
    r = pg.execute(text(_STACK_SELECT + " WHERE s.stack_key = :k"),
                   {"k": stack_key(created_on, stack_no)}).mappings().first()
    return _stack(r) if r else None


def range_stacks(pg: Session, frm: date, to: date) -> list[dict]:
    """Every stack created in the window, newest first, with its lines.

    ONE QUERY FOR THE LINES, not one per stack. A month is about thirty
    stacks and four lines each; asking thirty times is thirty round trips to
    build one screen.
    """
    stacks = [_stack(r) for r in pg.execute(
        text(_STACK_SELECT + " WHERE s.created_on BETWEEN :f AND :t"
                             " ORDER BY s.created_on DESC, s.stack_no DESC"),
        {"f": frm, "t": to}).mappings()]
    if not stacks:
        return []
    ids = [s["stack_id"] for s in stacks]
    by_stack: dict[int, list[dict]] = {}
    for r in pg.execute(
            text(_LINE_SELECT + " WHERE n.stack_id = ANY(:ids)"
                                " ORDER BY n.on_date, n.shift, n.line_id"),
            {"ids": ids}).mappings():
        by_stack.setdefault(r["stack_id"], []).append(_line(r))
    for s in stacks:
        s["lines"] = by_stack.get(s["stack_id"], [])
        s["summary"] = summarise_stack(s, s["lines"])
    return stacks


def available_samples(pg: Session, on_date: date, shift: str) -> list[dict]:
    """The ROM samples a production date and shift offers, and what is left of each.

    `stacked_mt` is how much of the sample is already in stacks -- all of
    them, not just this one -- and `remaining_mt` is what the ROM entry
    recorded less that. A SAMPLE IS APPORTIONED ACROSS STACKS, so offering it
    again is correct; offering it without saying how much has already gone is
    how it gets counted twice.

    Nothing is refused on the strength of this. The mine's own tonnage and the
    sum of its shares are two separate measurements and are allowed to differ;
    the screen says so and lets a person decide, because a form that blocks on
    an arithmetic it cannot be sure of is a form people stop using.
    """
    if shift not in ROM_SHIFTS:
        # Shifting material was never filed as a sample, so there is nothing
        # to fetch. Returning empty rather than raising: the screen asks this
        # question every time the shift changes, and an error for the normal
        # case would be noise.
        return []
    rows = pg.execute(text("""
        SELECT e.rom_id, e.on_date, e.shift, e.location_id, l.name AS location,
               -- TRIPS, because the mine's own book apportions a stack's
               -- tonnage by them and not by the ROM tonnage. Proved on stack
               -- 4191 (7-9 Dec 2026): 21 + 5 + 3 trips over 570.460 MT
               -- reproduces the book's WET AVG of 53.03 Cr2O3 / 15.62 FeO
               -- exactly, which weighting by qty_mt does not.
               e.trips,
               e.qty_mt, e.moisture_pct, e.cr2o3_pct, e.feo_pct,
               e.block_mrl, e.block_cr2o3_pct, e.destination,
               e.block_x, e.block_y, e.block_z,
               COALESCE((SELECT SUM(n.qty_mt)
                           FROM minehub.mines_rom_stack_line n
                          WHERE n.rom_id = e.rom_id), 0) AS stacked_mt
          FROM minehub.mines_rom_entry e
          JOIN minehub.mines_rom_location l ON l.location_id = e.location_id
         WHERE e.on_date = :d AND e.shift = :s
         ORDER BY e.rom_id
    """), {"d": on_date, "s": shift}).mappings()

    out = []
    for r in rows:
        d = dict(r)
        for k in ("trips", "qty_mt", "moisture_pct", "cr2o3_pct", "feo_pct",
                  "block_cr2o3_pct", "stacked_mt"):
            d[k] = float(d[k]) if d[k] is not None else None
        d["on_date"] = d["on_date"].isoformat()
        d["ratio"] = ratio(d["cr2o3_pct"], d["feo_pct"])
        d["remaining_mt"] = round((d["qty_mt"] or 0.0) - (d["stacked_mt"] or 0.0), 3)
        d["block_number"] = block_number(d["block_mrl"], d["block_x"],
                                         d["block_y"], d["block_z"])
        out.append(d)
    return out


def _shape_sample(r: Any) -> dict:
    """One ROM sample as the entry screen wants it."""
    d = dict(r)
    for k in ("trips", "qty_mt", "moisture_pct", "cr2o3_pct", "feo_pct",
              "block_cr2o3_pct", "stacked_mt"):
        d[k] = float(d[k]) if d[k] is not None else None
    d["on_date"] = d["on_date"].isoformat()
    d["ratio"] = ratio(d["cr2o3_pct"], d["feo_pct"])
    d["remaining_mt"] = round((d["qty_mt"] or 0.0) - (d["stacked_mt"] or 0.0), 3)
    d["block_number"] = block_number(d["block_mrl"], d["block_x"],
                                     d["block_y"], d["block_z"])
    return d


def unstacked_samples(pg: Session) -> list[dict]:
    """Every ROM sample that has never been put on a stack.

    THE MINE'S RULE, 12 December 2026: a sample belongs to one stack. Once it
    is drawn on, it leaves this list for good -- so the person building
    tomorrow's stack cannot pick up a parcel that went into yesterday's, which
    is the way the same ore got counted twice.

    `available_samples` asks a different question and still offers a drawn-on
    sample with its remaining tonnage beside it, because correcting a stack
    that already holds one has to show it. This list is for choosing what to
    build next, and there a used sample is simply gone.

    Oldest first, deliberately: this is a backlog, and the oldest unstacked
    parcel is the one most likely to be forgotten.
    """
    rows = pg.execute(text("""
        SELECT e.rom_id, e.on_date, e.shift, e.location_id, l.name AS location,
               -- TRIPS, because the mine's own book apportions a stack's
               -- tonnage by them and not by the ROM tonnage. Proved on stack
               -- 4191 (7-9 Dec 2026): 21 + 5 + 3 trips over 570.460 MT
               -- reproduces the book's WET AVG of 53.03 Cr2O3 / 15.62 FeO
               -- exactly, which weighting by qty_mt does not.
               e.trips,
               e.qty_mt, e.moisture_pct, e.cr2o3_pct, e.feo_pct,
               e.block_mrl, e.block_cr2o3_pct, e.destination,
               e.block_x, e.block_y, e.block_z,
               0 AS stacked_mt
          FROM minehub.mines_rom_entry e
          JOIN minehub.mines_rom_location l ON l.location_id = e.location_id
         WHERE NOT EXISTS (SELECT 1
                             FROM minehub.mines_rom_stack_line n
                            WHERE n.rom_id = e.rom_id)
         ORDER BY e.on_date, e.shift, e.rom_id
    """)).mappings()
    return [_shape_sample(r) for r in rows]


# ── the despatch side ───────────────────────────────────────────────────────

def overdraw(pg: Session, stack_id: int | None,
             lines: list[dict]) -> list[str]:
    """Which lines take more of a sample than the sample still has.

    A SAMPLE IS APPORTIONED ACROSS STACKS, so what is left of one is its own
    tonnage less every share already taken. The shares to subtract are the
    OTHER stacks' -- this stack's stored lines are being replaced by the ones
    in hand, so counting them too would make every correction read as a
    second draw.

    -- WHY IT ALLOWS AN OVERDRAW IT DID NOT CAUSE -------------------------
    Twenty-three samples were already overdrawn when this was written, by
    stacks built from the mine's workbook: the sheet's M QTY and the typed
    ROM entry are two separate measurements and nobody reconciled them. A
    plain `taken > left` would refuse to save those stacks at all -- and an
    unsaveable stack is the exact fault this change exists to remove. So the
    bar is what the stack ALREADY draws: keep it, or reduce it, but never
    push it further past what the sample holds. A clean sample is held to the
    sample; a spoiled one can only improve.
    """
    want: dict[int, list[tuple[int, float]]] = {}
    for i, ln in enumerate(lines):
        if ln.get("rom_id"):
            want.setdefault(ln["rom_id"], []).append((i, float(ln["qty_mt"])))
    if not want:
        return []
    # `sid` is -1 for a stack that does not exist yet, never NULL: a
    # comparison against NULL is neither true nor false, so both subqueries
    # would come back empty and every overdraw would read as allowed. No
    # stack_id is -1, so a new stack matches nothing and `elsewhere` -- the
    # tonnage already taken by other stacks -- correctly means every line.
    rows = pg.execute(text("""
        SELECT e.rom_id, e.qty_mt,
               (e.trips IS NOT NULL AND e.qty_mt = e.trips * 10) AS nominal,
               COALESCE((SELECT SUM(n.qty_mt)
                           FROM minehub.mines_rom_stack_line n
                          WHERE n.rom_id = e.rom_id
                            AND n.stack_id <> :sid), 0)
                 AS elsewhere,
               COALESCE((SELECT SUM(n.qty_mt)
                           FROM minehub.mines_rom_stack_line n
                          WHERE n.rom_id = e.rom_id
                            AND n.stack_id = :sid), 0)
                 AS mine
          FROM minehub.mines_rom_entry e
         WHERE e.rom_id = ANY(:ids)
    """), {"ids": list(want), "sid": stack_id if stack_id else -1}).mappings()

    out: list[str] = []
    for r in rows:
        # A NOMINAL ROM FIGURE IS NOT A BALANCE TO HOLD ANYONE TO.
        # 29 of November 2026's 64 ROM rows were typed as exactly trips x 10
        # -- ten tonnes a trip, which is nobody's measurement. Across those
        # rows the stacks come to 1.135 times the ROM; across the rows that
        # ARE measurements they come to 0.715, and only 2 of 21 exceed it.
        # So 21 of the 23 "overdrawn" samples are not overdrawn at all: the
        # weighbridge figure on the stack is right and the ROM figure is
        # light. Enforcing against it would refuse real tonnage in favour of
        # a placeholder. December's 23 rows carry none of this, so the check
        # binds on everything entered since -- which is the point.
        if r["nominal"]:
            continue
        taken = sum(q for _, q in want[r["rom_id"]])
        left = float(r["qty_mt"]) - float(r["elsewhere"])
        # The floor described above: never refuse what is already stored.
        bar = max(left, float(r["mine"]))
        if taken > bar + 0.001:
            at = " and ".join(f"line {i + 1}" for i, _ in want[r["rom_id"]])
            out.append(
                f"{at[0].upper()}{at[1:]}: {taken:.3f} MT drawn from a sample "
                f"with {max(left, 0):.3f} MT left of its "
                f"{float(r['qty_mt']):.3f} MT. "
                f"Reduce it by {taken - bar:.3f} MT.")
    return out


def despatch_for(pg: Session, keys: list[str]) -> dict[str, dict]:
    """What SAP shipped under each stack key: {key: {batch, trips, qty_mt}}.

    THE MATCH IS ON A COMPUTED KEY, NOT ON BATCH. The stored key is seven
    characters and a batch is ten; the four digits between them vary per stack
    and cannot be derived. So the batch is reduced to the same seven -- its
    first three characters and its last four -- and compared with that. This
    is unique across all 855 batches ever despatched; see the module docstring.

    CUSTOMERNO = 'BAL' IS NOT OPTIONAL, for the reason services/quality_e2e.py
    gives at length: one stack ships to Balasore and to Jabamoyee on the same
    day under the same batch, and the two consignments are different ore.

    A stack with nothing here has not shipped yet, which is the normal state
    of a stack that was built this week -- not a fault and not a gap to chase.
    """
    if not keys:
        return {}
    rows = pg.execute(text(f"""
        SELECT left(batch, 3) || right(batch, 4) AS k,
               min(batch)                        AS batch,
               count(*)                          AS trips,
               SUM(CAST(NULLIF(TRIM(netweight), '') AS numeric(14,3))) AS qty_mt,
               min(gateoutdate)                  AS first_out,
               max(gateoutdate)                  AS last_out
          FROM sap_odata_api.zsd_outbound_despatch
         WHERE customerno = 'BAL'
           AND batch IS NOT NULL AND batch <> ''
           AND left(batch, 3) || right(batch, 4) = ANY(:keys)
           AND {_ONE_TRUCK}
           AND {DESPATCHED}
         GROUP BY 1
    """), {"keys": keys}).mappings()
    return {r["k"]: {
        "batch": r["batch"],
        "trips": int(r["trips"]),
        "qty_mt": float(r["qty_mt"]) if r["qty_mt"] is not None else None,
        "first_out": r["first_out"].isoformat() if r["first_out"] else None,
        "last_out": r["last_out"].isoformat() if r["last_out"] else None,
    } for r in rows}


# ── the audit trail ─────────────────────────────────────────────────────────

# _json and changed come from the ROM entry service rather than being written
# again here. They are not incidental helpers: changed() carries the Decimal
# rule that stops every re-save looking like a correction (Decimal('22.270')
# != 22.27 is TRUE in Python), and _json carries the Decimal-to-float
# coercion the log depends on. A second copy would be a second place for that
# rule to be got wrong, and the first time they drifted the audit trail would
# fill with changes that never happened -- which is the exact bug that
# comment in rom_entry.py was written about.
from app.services.rom_entry import _json, changed  # noqa: E402  (see above)

__all__ = ["SHIFTS", "ROM_SHIFTS", "LINE_FIELDS", "STACK_FIELDS",
           "is_shifting", "stack_key", "pad_no", "summarise", "lines_of",
           "find_stack", "range_stacks", "available_samples", "despatch_for",
           "log", "changed"]


def log(pg: Session, stack_id: int, key: str, action: str, part: str,
        old: dict | None, new: dict | None, actor: str) -> None:
    """One line of the audit trail.

    Called by the router inside its own transaction, never on its own -- a log
    row that commits while the change it describes rolls back is worse than no
    log at all.

    THE KEY IS COPIED IN, not joined. A deleted stack is the single most
    important thing in this table, and after the delete there is no row left
    to join to for the number it was known by.
    """
    pg.execute(text("""
        INSERT INTO minehub.mines_rom_stack_log
               (stack_id, stack_key, action, part, old_values, new_values,
                changed_by)
        VALUES (:id, :k, :a, :p,
                CAST(:old AS jsonb), CAST(:new AS jsonb), :by)
    """), {"id": stack_id, "k": key, "a": action, "p": part,
           "old": _json(old), "new": _json(new), "by": actor})
