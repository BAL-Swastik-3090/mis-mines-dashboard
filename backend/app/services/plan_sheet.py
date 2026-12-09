"""A month of a plan, as a workbook: the template out, and the sheet back in.

The grid already takes an Excel PASTE. This is the other half — the mine keeps
its plan in a workbook, and asking somebody to open that workbook, select a
block and paste it into a browser is asking them to do by hand what a file
upload does by itself. It is also the step where a wrong month, a wrong
column or a typed unit gets noticed, because a paste lands silently and a
parse can refuse.

── IT TOUCHES NO DATABASE ───────────────────────────────────────────────────
parse() returns rows and problems. Nothing is written. The screen shows the
preview, the person presses File, and the EXISTING save path stores it — the
one with the absent-is-not-blank rule and the history trail. A second write
path would be a second place for those rules to drift out of agreement.

── EVERY PROBLEM, NOT THE FIRST ─────────────────────────────────────────────
Same as the de-silting upload, and for the same reason: a person fixing a
spreadsheet wants the list, not a dialog thirty times. Problems carry the
sheet's own row number, because that is what they are looking at.

── THE MONTH IS THE USER'S, NOT THE FILE'S ──────────────────────────────────
The screen asks which month before the file is chosen. A date outside it is
an error. A sheet quietly carrying November while December was selected is
the failure this exists to catch.
"""
from __future__ import annotations

import io
import re
from calendar import monthrange
from datetime import date, datetime
from typing import Any

#: An .xlsx of one month's plan is 20-odd kB.
MAX_UPLOAD = 5 * 1024 * 1024

#: How far down to look for the header row before giving up. The mine's sheets
#: carry a title, a logo and sometimes a blank band above the headings.
_HEADER_SCAN_ROWS = 25

#: Rows that end the data. A sheet's own Total is not a day.
_STOP_WORDS = {"total", "grand total", "sum", "month total", "mtd"}


class SheetError(Exception):
    """A readable file whose CONTENTS do not qualify. Carries every problem."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems[:3]))


# ── reading cells ───────────────────────────────────────────────────────────

def _as_date(v: Any) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    # The mine writes 01-12-2026, 1/12/2026 and 2026-12-01 in the same column.
    # Day-first is tried before month-first because this is an Indian sheet;
    # an ambiguous 05-06-2026 is the fifth of June, and reading it as 6 May
    # would put a day in the wrong month without anybody noticing.
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%b-%Y", "%d %b %Y",
                "%d-%m-%y", "%d/%m/%y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _as_number(v: Any) -> tuple[float | None, str | None]:
    """(value, complaint). A blank is (None, None) -- absent, not wrong."""
    if v is None:
        return None, None
    if isinstance(v, (int, float)):
        return float(v), None
    s = str(v).strip()
    if not s or s in {"-", "--", "NA", "N/A", "na", "nil"}:
        return None, None
    # Thousands separators go. A trailing unit does NOT: "292 cum" is how the
    # old MySQL column came to hold a string, and silently stripping it would
    # be agreeing to it.
    cleaned = s.replace(",", "").strip()
    try:
        return float(cleaned), None
    except ValueError:
        if re.match(r"^-?[\d.]+\s*[a-zA-Z/%]+$", cleaned):
            return None, (f"{s!r} has its unit typed into the figure. "
                          "Put the number alone in the cell.")
        return None, f"{s!r} is not a number."


def _norm(s: Any) -> str:
    """A heading, flattened, so 'Ore MT', 'ore  mt' and 'ORE_MT' all match."""
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


# ── the template out ────────────────────────────────────────────────────────

def build_template(plan, year: int, month: int,
                   shape_rows: list[dict] | None = None) -> bytes:
    """One month, headed and dated, with the figures left blank.

    shape_rows, when given, is the key of every row the mine filed in some
    earlier month. The excavation plan is filed per day PER SHIFT PER FACE --
    fourteen rows a day in November -- and a template that listed only the
    days would make the person rebuild that structure by hand every month.
    Despatch and the COB plant are one row a day and need no shape.
    """
    import openpyxl                                     # heavy; on use
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"{plan.label[:20]} {year}-{month:02d}"

    head = [h for _c, h, _g in plan.columns]
    groups = [g for _c, _h, g in plan.columns]
    key_head = ["Date"] + [h for _c, h in plan.extra_key]

    # Band row, then heading row -- the same two-row head the screen shows, so
    # the sheet and the screen read alike.
    ws.append([""] * len(key_head) + groups)
    ws.append(key_head + head)

    bold = Font(bold=True)
    fill = PatternFill("solid", fgColor="E8EEF7")
    for row in (1, 2):
        for cell in ws[row]:
            cell.font = bold
            cell.fill = fill
            cell.alignment = Alignment(horizontal="center", wrap_text=True)

    first = date(year, month, 1)
    last = date(year, month, monthrange(year, month)[1])

    if plan.extra_key and shape_rows:
        # Every (shift, face) the mine used last time, against every day.
        shape = sorted({tuple(r[c] for c, _h in plan.extra_key)
                        for r in shape_rows})
        for d in (date.fromordinal(o) for o in
                  range(first.toordinal(), last.toordinal() + 1)):
            for combo in shape:
                ws.append([d.strftime("%d-%m-%Y"), *combo])
    else:
        for d in (date.fromordinal(o) for o in
                  range(first.toordinal(), last.toordinal() + 1)):
            ws.append([d.strftime("%d-%m-%Y")] + [""] * (len(key_head) - 1))

    widths = [12] + [10] * (len(key_head) - 1) + [
        28 if c in plan.text_columns else 12 for c, _h, _g in plan.columns]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    ws.freeze_panes = ws.cell(row=3, column=len(key_head) + 1)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ── the sheet back in ───────────────────────────────────────────────────────

def _find_header(ws, plan) -> tuple[int, dict[str, int]]:
    """The row carrying the headings, and which sheet column each lives in.

    Matched on the flattened heading, then on the database column name, so a
    sheet exported from this screen and a sheet the mine wrote by hand both
    read. The date column answers to several things the mine calls it.
    """
    want: dict[str, set[str]] = {}
    want[plan.date_col] = {_norm(x) for x in
                           ("date", "day", "plan date", "prod date",
                            plan.date_col)}
    for c, h in plan.extra_key:
        want[c] = {_norm(h), _norm(c)}
    for c, h, g in plan.columns:
        want[c] = {_norm(h), _norm(c), _norm(f"{g} {h}")}

    best: tuple[int, dict[str, int]] | None = None
    for r in range(1, min(_HEADER_SCAN_ROWS, ws.max_row) + 1):
        found: dict[str, int] = {}
        for col in range(1, ws.max_column + 1):
            cell = _norm(ws.cell(row=r, column=col).value)
            if not cell:
                continue
            for name, names in want.items():
                if name in found:
                    continue
                if cell in names:
                    found[name] = col
        # The date must be there, and at least one figure, or it is not a
        # header row -- a band row of group names would otherwise qualify.
        if plan.date_col in found and len(found) >= 2:
            if best is None or len(found) > len(best[1]):
                best = (r, found)
    if best is None:
        raise SheetError([
            f"No header row found in the first {_HEADER_SCAN_ROWS} rows. "
            f"Expected a row with a date column and the plan's headings "
            f"({', '.join(h for _c, h, _g in plan.columns[:4])}...). "
            "Download the template if the sheet was not made from one."])
    return best


def parse(plan, payload: bytes, year: int, month: int) -> dict[str, Any]:
    """A workbook as one month of one plan. Touches no database."""
    import openpyxl                                     # heavy; on use

    try:
        wb = openpyxl.load_workbook(io.BytesIO(payload), data_only=True)
    except Exception as e:                              # noqa: BLE001
        raise SheetError([f"That file could not be opened as an Excel "
                          f"workbook ({type(e).__name__})."]) from e

    ws = wb.worksheets[0]
    hdr, where = _find_header(ws, plan)

    missing = [h for c, h, _g in plan.columns if c not in where]
    first = date(year, month, 1)
    last = date(year, month, monthrange(year, month)[1])

    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    seen: dict[tuple, int] = {}

    for r in range(hdr + 1, ws.max_row + 1):
        raw_d = ws.cell(row=r, column=where[plan.date_col]).value
        cells = {c: ws.cell(row=r, column=col).value
                 for c, col in where.items() if c != plan.date_col}

        if raw_d is None and not any(v is not None for v in cells.values()):
            continue
        if isinstance(raw_d, str) and raw_d.strip().lower() in _STOP_WORDS:
            break

        d = _as_date(raw_d)
        if d is None:
            problems.append(f"Row {r}: {raw_d!r} is not a date.")
            continue
        if not (first <= d <= last):
            problems.append(
                f"Row {r}: {d:%d-%m-%Y} is not in {first:%B %Y}, the month "
                "chosen for this upload.")
            continue

        rec: dict[str, Any] = {plan.date_col: d.isoformat()}

        bad_key = False
        for c, h in plan.extra_key:
            v = cells.get(c)
            if v is None or str(v).strip() == "":
                problems.append(f"Row {r} ({d:%d-%m-%Y}): {h} is blank, and "
                                "it is part of what names the row.")
                bad_key = True
                continue
            rec[c] = int(v) if c.endswith("_id") and str(v).strip().isdigit() \
                else str(v).strip()
        if bad_key:
            continue

        key = tuple(rec[c] for c in plan.key_columns)
        if key in seen:
            problems.append(
                f"Row {r} ({d:%d-%m-%Y}): the same row is already on row "
                f"{seen[key]}. " +
                ("A day can have only one plan." if not plan.extra_key else
                 "A day, shift and face together can have only one plan."))
            continue
        seen[key] = r

        for c, h, _g in plan.columns:
            if c not in where:
                continue
            v = cells.get(c)
            if c in plan.text_columns:
                rec[c] = ("" if v is None else str(v).strip()[:200])
                continue
            num, complaint = _as_number(v)
            if complaint:
                problems.append(f"Row {r} ({d:%d-%m-%Y}) {h}: {complaint}")
                continue
            if num is not None and num < 0:
                problems.append(f"Row {r} ({d:%d-%m-%Y}) {h}: {num:g} is "
                                "negative. A plan cannot be less than nothing.")
                continue
            # A blank cell CLEARS that figure, because the person uploaded a
            # whole month and a blank in it is a statement about that day.
            # This differs from the API's absent-is-not-blank rule, and
            # deliberately: there, a caller sends the columns it knows about.
            rec[c] = None if num is None else num
        rows.append(rec)

    if not rows and not problems:
        problems.append(
            f"No rows for {first:%B %Y} were found below the headings on row "
            f"{hdr}. Check the file is the right month.")

    return {
        "header_row": hdr,
        "sheet": ws.title,
        "columns_found": [c for c in where if c != plan.date_col],
        "columns_missing": missing,
        "rows": rows,
        "problems": problems,
    }


# ── the mine's own shape: a cross-tab ───────────────────────────────────────
# Everything above reads a flat sheet -- one row per day per shift per face,
# which is what this screen's own template produces. The mine does not write
# its plan that way. KCM_Plan_Dec26_Shiftwise.xlsx, and every month before it,
# is a CROSS-TAB with a three-row header:
#
#   row 2   ORE . . . . . . . . . . . .   OB (Cum) . . . . . . .    band
#   row 3   Pit bottom East  Pit bottom East . . . North OB . . .   place
#   row 4   A Shift          B Shift         . . . A Shift  . . .   shift
#   row 5   Grade-LG         Grade-LG        . . . Nil      . . .   grade
#   row 6+  one row per date, twenty figure columns
#
# One date row becomes up to fifteen database rows. Nothing in the file says
# "OB CuM" or "Face #", so _find_header cannot see it at all -- uploading the
# mine's real plan returned "No header row found", and there was no way to
# import the thing this screen exists to hold.
#
# THE SHAPE IS NOT FIXED AND MUST NOT BE ASSUMED. Ore carries A and B shift;
# overburden carries A, B and C. The places change as the pit is worked --
# that is what a face IS. So the header is READ, not matched against a list:
# whatever places and shifts it names are what the month has.

#: 'A Shift', 'B-shift', 'SHIFT C' -- the shift row, however it is written.
_SHIFT_RE = re.compile(r"^(?:shift\s*)?([abc])(?:\s*[-\s]?\s*shift)?$", re.I)

#: 'Grade-HG' / 'HG' / 'Grade HG'. 'Nil' is overburden, which has no grade.
_GRADE_RE = re.compile(r"^(?:grade\s*[-\s]?\s*)?(hg|mg|lg)$", re.I)

_GRADE_COL = {"hg": "hg_qty", "mg": "mg_qty", "lg": "lg_qty"}

#: Every figure a cross-tab column can feed.
_MATRIX_FIELDS = ("ob_qty_cum", "ore_qty", "hg_qty", "mg_qty", "lg_qty")


def _shift_of(v: Any) -> str | None:
    m = _SHIFT_RE.match(str(v or "").strip())
    return m.group(1).upper() if m else None


def _fill_right(ws, row: int, upto: int) -> list[str]:
    """One row of headings with merged cells carried across.

    openpyxl gives the value only on a merged range's top-left cell and None
    on the rest, so the band row reads 'ORE' then eleven blanks. Carrying the
    last value rightwards is what makes "which band is column H in" an
    answerable question.
    """
    out, last = [""], ""
    for c in range(1, upto + 1):
        v = ws.cell(row=row, column=c).value
        t = str(v).strip() if v is not None else ""
        if t:
            last = t
        out.append(last)
    return out


def _is_total(t: str) -> bool:
    return "total" in _norm(t)


def find_matrix(ws) -> dict | None:
    """The cross-tab header, or None if this sheet is not one.

    Looks for a row naming at least two shifts. That is specific enough that
    the flat template -- one 'Shift' column, no 'A Shift' cell anywhere --
    can never be mistaken for a cross-tab.
    """
    for r in range(2, min(_HEADER_SCAN_ROWS, ws.max_row) + 1):
        shifts = {c: _shift_of(ws.cell(row=r, column=c).value)
                  for c in range(1, ws.max_column + 1)}
        shifts = {c: s for c, s in shifts.items() if s}
        if len(shifts) < 2:
            continue

        places = _fill_right(ws, r - 1, ws.max_column)
        band = (_fill_right(ws, r - 2, ws.max_column) if r >= 3
                else [""] * (ws.max_column + 2))
        grades = {c: str(ws.cell(row=r + 1, column=c).value or "").strip()
                  for c in range(1, ws.max_column + 1)}

        # The date column: whichever column says so on any header row, else
        # the first -- a sheet that simply starts with dates is common.
        date_col = None
        for c in range(1, ws.max_column + 1):
            for rr in (r - 1, r, r - 2):
                if rr >= 1 and _norm(ws.cell(row=rr, column=c).value) in (
                        "date", "day", "plan date", "prod date"):
                    date_col = c
                    break
            if date_col:
                break
        if date_col is None:
            date_col = 1

        cols: list[dict] = []
        for c, sh in sorted(shifts.items()):
            place = places[c] if c < len(places) else ""
            if not place or _is_total(place):
                continue
            g = _GRADE_RE.match(grades.get(c, ""))
            in_ore = "ore" in _norm(band[c] if c < len(band) else "")
            cols.append({
                "col": c, "place": place, "shift": sh,
                # A graded column is ore. Everything else is overburden --
                # decided from the band when the sheet has one, so a column
                # headed 'Nil' under ORE is not silently counted as OB.
                "field": _GRADE_COL[g.group(1).lower()] if g
                         else ("ore_qty" if in_ore else "ob_qty_cum"),
            })
        if len(cols) >= 2:
            return {"shift_row": r, "place_row": r - 1, "grade_row": r + 1,
                    "date_col": date_col, "cols": cols}
    return None


def parse_matrix(ws, year: int, month: int) -> dict[str, Any]:
    """A cross-tab month as excavation_plan rows, keyed by face TEXT.

    The face is left as the sheet's own wording. Turning that wording into a
    face number is mine_face_resolve's job and happens in the router, because
    it can need a person -- and this function, like parse(), writes nothing.
    """
    hdr = find_matrix(ws)
    if hdr is None:
        raise SheetError(["This sheet is not laid out as a shift-wise plan."])

    first = date(year, month, 1)
    last = date(year, month, monthrange(year, month)[1])
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    seen_days: set[date] = set()

    for r in range(hdr["grade_row"] + 1, ws.max_row + 1):
        raw_d = ws.cell(row=r, column=hdr["date_col"]).value
        if isinstance(raw_d, str) and _norm(raw_d).lstrip("▸ ") in _STOP_WORDS:
            break
        if raw_d is None:
            continue
        d = _as_date(raw_d)
        if d is None:
            # A label down the side is not worth a complaint; a cell that was
            # clearly MEANT to be a date is.
            if any(ch.isdigit() for ch in str(raw_d)):
                problems.append(f"Row {r}: {raw_d!r} is not a date.")
            continue
        if not (first <= d <= last):
            problems.append(f"Row {r}: {d:%d-%m-%Y} is not in {first:%B %Y}, "
                            "the month chosen for this upload.")
            continue
        if d in seen_days:
            problems.append(f"Row {r}: {d:%d-%m-%Y} appears more than once.")
            continue
        seen_days.add(d)

        # (shift, place) -> one database row, however many columns feed it.
        bucket: dict[tuple[str, str], dict] = {}
        for spec in hdr["cols"]:
            v = ws.cell(row=r, column=spec["col"]).value
            num, complaint = _as_number(v)
            where = (f"Row {r} ({d:%d-%m-%Y}) {spec['place']} "
                     f"{spec['shift']} shift")
            if complaint:
                problems.append(f"{where}: {complaint}")
                continue
            if num is None:
                continue
            if num < 0:
                problems.append(f"{where}: {num:g} is negative. A plan cannot "
                                "be less than nothing.")
                continue
            key = (spec["shift"], spec["place"])
            rec = bucket.setdefault(key, {"prod_date": d.isoformat(),
                                          "shift": spec["shift"],
                                          "face_text": spec["place"]})
            rec[spec["field"]] = (rec.get(spec["field"]) or 0.0) + num

        for rec in bucket.values():
            # ROUNDED BEFORE ADDED, NOT AFTER. The columns are numeric(13,3),
            # so every figure below is what Postgres will hold. The sheet
            # carries full float precision -- 128.3755722124206 -- and summing
            # those and rounding once gives an Ore that is a thousandth away
            # from the HG+MG+LG the same row stores. Rounding first makes the
            # stored row add up on its own, and makes re-uploading a filed
            # month a no-op: it agreed with all 403 December rows, where
            # sum-then-round disagreed with 56 of them.
            for c in ("ob_qty_cum", "hg_qty", "mg_qty", "lg_qty"):
                if rec.get(c) is not None:
                    rec[c] = round(rec[c], 3)

            # A face that appears only as graded columns gets its Ore from
            # them. The sheet's own 'Total Ore' column is ignored on purpose:
            # it is the sheet's arithmetic over these same cells, and where
            # the two disagree, the figures are what the mine typed.
            parts = [rec.get(c) for c in ("hg_qty", "mg_qty", "lg_qty")]
            if rec.get("ore_qty") is None and any(p is not None for p in parts):
                rec["ore_qty"] = round(sum(p or 0.0 for p in parts), 3)
            elif rec.get("ore_qty") is not None:
                rec["ore_qty"] = round(rec["ore_qty"], 3)

            # Absent is nothing planned, not unknown -- this is a whole month.
            for c in _MATRIX_FIELDS:
                rec.setdefault(c, 0.0)
            rows.append(rec)

    rows.sort(key=lambda x: (x["prod_date"], x["shift"], x["face_text"]))

    headings: list[str] = []
    for spec in hdr["cols"]:
        if spec["place"] not in headings:
            headings.append(spec["place"])

    # What a face new to the master would be. Taken from the columns the
    # sheet gives it rather than guessed from its name: graded columns are
    # ore, ungraded ones are overburden, and a place with both is ORE_OB --
    # which is most of this pit.
    kinds: dict[str, str] = {}
    for place in headings:
        fields = {s["field"] for s in hdr["cols"] if s["place"] == place}
        ore = bool(fields & {"ore_qty", "hg_qty", "mg_qty", "lg_qty"})
        ob = "ob_qty_cum" in fields
        kinds[place] = "ORE_OB" if ore and ob else "ORE" if ore else "OB"

    if not rows and not problems:
        problems.append(
            f"No dates for {first:%B %Y} were found below the headings on "
            f"row {hdr['shift_row']}. Check the file is the right month.")

    return {
        "header_row": hdr["shift_row"],
        "sheet": ws.title,
        "layout": "matrix",
        "face_headings": headings,
        "face_kinds": kinds,
        "columns_found": sorted({c["field"] for c in hdr["cols"]}),
        "columns_missing": [],
        "rows": rows,
        "problems": problems,
    }


def open_sheet(payload: bytes):
    """The workbook's first sheet, or a readable complaint."""
    import openpyxl                                     # heavy; on use
    try:
        wb = openpyxl.load_workbook(io.BytesIO(payload), data_only=True)
    except Exception as e:                              # noqa: BLE001
        raise SheetError([f"That file could not be opened as an Excel "
                          f"workbook ({type(e).__name__})."]) from e
    return wb.worksheets[0]
