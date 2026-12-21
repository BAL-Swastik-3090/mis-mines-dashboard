"""Enter Hourly Production as an Excel workbook, for download and print.

A day entered on the fixed grid comes out as ONE file with one sheet per
material tab, in the tabs' order (ORE, OB, SILT, LG, Re-Handling -- whatever
mines_hourly_grid_material lists). Each sheet is the tab as the screen shows
it, laid out the way the mine's own "Hourly production Report" was:

    row 1   Dt:-dd.mm.yy | Daily Hourly Production Reports - <material> | the sheet's total
    row 2   <material> | the locations | Total | Remarks | KAM
    row 3   mRL under each location (as saved for that material on the day)
    then    one row per hour slot, then the A / B / C / MID DAY / Total rows

Totals are live formulas, so the file still works as a spreadsheet. Remarks
and KAM belong to the hour, so every sheet carries them, as every tab does.
A "Summary" sheet adds up the materials by shift.

The additional locations are included when they carry anything on the day
in any material -- the rule the screen uses to unfold them.

A day filed in the old sheet layout (its trips sit on columns the grid has
no place for -- the workbook backfills, for one) comes out as one sheet with
its own columns, as it opens on screen.

Nothing here names a location, a material or a slot: all are the masters'.
"""
from __future__ import annotations

from datetime import date
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session

from app.services import hourly_production as svc

THIN = Side(style="thin", color="808080")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD = PatternFill("solid", fgColor="9BC2E6")
MRL = PatternFill("solid", fgColor="DDEBF7")
EXTRA = PatternFill("solid", fgColor="C9DCEF")
SLOT = PatternFill("solid", fgColor="F3F3F3")
SUB = PatternFill("solid", fgColor="FFF2CC")
TOT = PatternFill("solid", fgColor="C6E0B4")
B = Font(bold=True, size=10)
N = Font(size=10)
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
GROUP_LABEL = {"A": "A-shift", "B": "B-shift", "C": "C-shift", "MID": "MID DAY"}
SHEET_BAD = str.maketrans({c: "-" for c in '[]:*?/\\'})


def _cell(ws, r: int, c: int, v=None, *, font=N, fill=None, align=CENTER):
    x = ws.cell(row=r, column=c, value=v)
    x.font, x.alignment, x.border = font, align, BOX
    if fill is not None:
        x.fill = fill
    return x


def _sheet_name(label: str, taken: set[str]) -> str:
    base = (label.translate(SHEET_BAD).strip() or "Sheet")[:31]
    name, n = base, 2
    while name.lower() in taken:
        suffix = f" ({n})"
        name, n = base[:31 - len(suffix)] + suffix, n + 1
    taken.add(name.lower())
    return name


def _groups(slots: list[dict]) -> list[tuple[str, list[int]]]:
    """[(shift_group, [slot indexes])] in the slots' own order."""
    out: dict[str, list[int]] = {}
    for i, s in enumerate(slots):
        out.setdefault(s["shift_group"], []).append(i)
    return list(out.items())


def _write_sheet(ws, d: date, title: str, head: str, cols: list[dict], slots: list[dict],
                 value, notes: dict[str, dict]) -> dict[str, str]:
    """One sheet. cols: [{label, mrl, extra}]; value(slot_code, col_index) -> int|None.
    Returns {group: "cell of that group's Total"} for the summary sheet."""
    n = len(cols)
    c_tot, c_rem, c_kam = n + 2, n + 3, n + 4
    first = 4
    last = first + len(slots) - 1

    # row 1: date | title | the sheet's total
    _cell(ws, 1, 1, f"Dt:-{d:%d.%m.%y}", font=B, align=LEFT)
    if n:
        ws.merge_cells(start_row=1, start_column=2, end_row=1, end_column=c_tot - 1)
    _cell(ws, 1, 2, f"Daily Hourly Production Reports - {title}", font=Font(bold=True, size=12))
    for c in range(3, c_tot):
        ws.cell(row=1, column=c).border = BOX

    # rows 2-3: headings and mRL
    _cell(ws, 2, 1, head, font=B, fill=HEAD)
    _cell(ws, 3, 1, "mRL", font=Font(italic=True, size=9), fill=MRL)
    for j, col in enumerate(cols, start=2):
        _cell(ws, 2, j, col["label"], font=B, fill=EXTRA if col.get("extra") else HEAD)
        _cell(ws, 3, j, col.get("mrl") or None, font=Font(bold=True, size=9), fill=MRL)
    for c, lab in ((c_tot, "Total"), (c_rem, "Remarks"), (c_kam, "KAM")):
        _cell(ws, 2, c, lab, font=B, fill=HEAD)
        _cell(ws, 3, c, None, fill=MRL)
        ws.merge_cells(start_row=2, start_column=c, end_row=3, end_column=c)

    # the hours
    for i, s in enumerate(slots):
        r = first + i
        _cell(ws, r, 1, s["label"], font=B, fill=SLOT, align=LEFT)
        for j in range(n):
            _cell(ws, r, j + 2, value(s["slot_code"], j))
        rng = f"{get_column_letter(2)}{r}:{get_column_letter(n + 1)}{r}"
        _cell(ws, r, c_tot, f"=SUM({rng})" if n else 0, font=B, fill=SLOT)
        note = notes.get(s["slot_code"]) or {}
        _cell(ws, r, c_rem, note.get("remarks"), align=LEFT)
        _cell(ws, r, c_kam, note.get("kam"), align=LEFT)

    # the shift rows, then Total
    r = last + 1
    refs: dict[str, str] = {}
    sub_rows: list[int] = []
    for g, idx in _groups(slots):
        _cell(ws, r, 1, GROUP_LABEL.get(g, g), font=B, fill=SUB, align=LEFT)
        for c in range(2, c_tot + 1):
            L = get_column_letter(c)
            _cell(ws, r, c, "=" + "+".join(f"{L}{first + i}" for i in idx), font=B, fill=SUB)
        _cell(ws, r, c_rem, None, fill=SUB)
        _cell(ws, r, c_kam, None, fill=SUB)
        refs[g] = f"{get_column_letter(c_tot)}{r}"
        sub_rows.append(r)
        r += 1
    _cell(ws, r, 1, "Total", font=B, fill=TOT, align=LEFT)
    for c in range(2, c_tot + 1):
        L = get_column_letter(c)
        _cell(ws, r, c, f"=SUM({L}{first}:{L}{last})", font=B, fill=TOT)
    _cell(ws, r, c_rem, None, fill=TOT)
    _cell(ws, r, c_kam, None, fill=TOT)
    refs["TOTAL"] = f"{get_column_letter(c_tot)}{r}"
    _cell(ws, 1, c_tot, f"={refs['TOTAL']}", font=Font(bold=True, size=12))

    ws.column_dimensions["A"].width = 15
    for j in range(2, n + 2):
        ws.column_dimensions[get_column_letter(j)].width = 11
    ws.column_dimensions[get_column_letter(c_tot)].width = 8
    ws.column_dimensions[get_column_letter(c_rem)].width = 60
    ws.column_dimensions[get_column_letter(c_kam)].width = 22
    ws.row_dimensions[2].height = 42
    ws.freeze_panes = ws.cell(row=first, column=2)
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    return refs


def _summary(wb: Workbook, d: date, slots: list[dict], sheets: list[tuple[str, dict[str, str]]]) -> None:
    """Material by shift, every figure a reference into its own sheet."""
    ws = wb.create_sheet("Summary")
    groups = [g for g, _ in _groups(slots)]
    _cell(ws, 1, 1, f"Dt:-{d:%d.%m.%y}", font=B, align=LEFT)
    ws.merge_cells(start_row=1, start_column=2, end_row=1, end_column=len(groups) + 2)
    _cell(ws, 1, 2, "Daily Hourly Production Reports - Summary", font=Font(bold=True, size=12))
    _cell(ws, 2, 1, "Material", font=B, fill=HEAD)
    for j, g in enumerate(groups, start=2):
        _cell(ws, 2, j, GROUP_LABEL.get(g, g), font=B, fill=HEAD)
    _cell(ws, 2, len(groups) + 2, "Total", font=B, fill=HEAD)
    for i, (name, refs) in enumerate(sheets, start=3):
        q = "'" + name.replace("'", "''") + "'"
        _cell(ws, i, 1, name, font=B, fill=SLOT, align=LEFT)
        for j, g in enumerate(groups, start=2):
            _cell(ws, i, j, f"={q}!{refs[g]}")
        _cell(ws, i, len(groups) + 2, f"={q}!{refs['TOTAL']}", font=B)
    r = 3 + len(sheets)
    _cell(ws, r, 1, "Total", font=B, fill=TOT, align=LEFT)
    for c in range(2, len(groups) + 3):
        L = get_column_letter(c)
        _cell(ws, r, c, f"=SUM({L}3:{L}{r - 1})" if sheets else 0, font=B, fill=TOT)
    ws.column_dimensions["A"].width = 18
    for c in range(2, len(groups) + 3):
        ws.column_dimensions[get_column_letter(c)].width = 12


def build(pg: Session, d: date) -> tuple[bytes, str]:
    f = svc.day_form(pg, d)
    slots = f["slots"]
    notes = {n["slot_code"]: n for n in f["notes"]}
    wb = Workbook()
    wb.remove(wb.active)
    taken: set[str] = set()

    if f["layout"] == "grid":
        mats = f["grid_materials"]
        locs = f["grid_locations"]
        cells = {(c["slot_code"], c["location_id"], c["material"]): c["trips"] for c in f["grid_cells"]}
        mrl = {(x["location_id"], x["material"]): x["mrl"] for x in f["grid_mrl"]}
        extra_used = {k[1] for k in cells} | {k[0] for k in mrl}
        shown = [x for x in locs if not x["is_additional"]] + \
                [x for x in locs if x["is_additional"] and x["location_id"] in extra_used]
        sheets = []
        for m in mats:
            cols = [{"label": x["label"], "mrl": mrl.get((x["location_id"], m["code"])), "extra": x["is_additional"]}
                    for x in shown]
            name = _sheet_name(m["label"], taken)
            refs = _write_sheet(wb.create_sheet(name), d, m["label"], m["label"], cols, slots,
                                lambda s, j, m=m: cells.get((s, shown[j]["location_id"], m["code"])), notes)
            sheets.append((name, refs))
        if sheets:
            _summary(wb, d, slots, sheets)
    else:
        closed = set(f.get("closed_points") or [])
        has = {t["point_id"] for t in f["trips"]}
        pts = [p for p in f["points"] if p["point_id"] in has or p["point_id"] not in closed]
        cells = {(t["slot_code"], t["point_id"]): t["trips"] for t in f["trips"]}
        cols = [{"label": p["label"], "mrl": p.get("mrl")} for p in pts]
        _write_sheet(wb.create_sheet(_sheet_name("Hourly Production", taken)), d, "All materials", "Time",
                     cols, slots, lambda s, j: cells.get((s, pts[j]["point_id"])), notes)

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue(), f"Hourly Production Report {d:%d.%m.%Y}.xlsx"
