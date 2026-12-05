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
