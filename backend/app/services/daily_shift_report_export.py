"""The Daily Shift Report as the mine's own workbook, for download and print.

The same blocks and headings as "Daily Shift Report Format.xlsx", with live
formulas, so the file still works as a spreadsheet once opened:

    R/H              = CMR - OMR
    Total (material) = SUM of the material cells
    Deviation hours  = shift hours - R/H         (the shift's own length, not 8)
    Total (loss)     = SUM of the loss heads
    Dumper total     = SUM of the row's material cells, and a TOTAL row under
                       every column. (The workbook's dumper TOTAL row summed
                       only SILT..TOTAL -- it missed ORE, LG and OB and added
                       the TOTAL column into itself. Not copied.)

Columns come from the masters, so a new material or loss head appears here
too without a code change.
"""
from __future__ import annotations

from datetime import date
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from sqlalchemy.orm import Session

from app.services import daily_shift_report as svc

THIN = Side(style="thin", color="808080")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD = PatternFill("solid", fgColor="9BC2E6")
MAT = PatternFill("solid", fgColor="FCE4D6")
LOSS = PatternFill("solid", fgColor="FFF2CC")
CALC = PatternFill("solid", fgColor="E2EFDA")
GREEN = PatternFill("solid", fgColor="92D050")
TITLE = PatternFill("solid", fgColor="D9D9D9")
B = Font(bold=True, size=10)
N = Font(size=10)
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
LEFT = Alignment(horizontal="left", vertical="center", wrap_text=False)


def _cell(ws, r: int, c: int, v=None, *, font=N, fill=None, align=CENTER, fmt=None):
    x = ws.cell(row=r, column=c, value=v)
    x.font, x.alignment, x.border = font, align, BOX
    if fill is not None:
        x.fill = fill
    if fmt:
        x.number_format = fmt
    return x


def build(pg: Session, d: date, shift: str) -> tuple[bytes, str]:
    f = svc.form(pg, d, shift)
    hours = f["shift_hours"]
    eq_units = [u for u in f["units"] if u["section"] == "EQUIPMENT"]
    dm_units = [u for u in f["units"] if u["section"] == "DUMPER"]
    mcols_eq = [c for c in f["material_columns"] if c["for_equipment"]]
    mcols_dm = [c for c in f["material_columns"] if c["for_dumper"]]
    lcols = f["loss_columns"]
    rows = {r["unit_id"]: r for r in f["rows"]}
    mat = {(m["unit_id"], m["code"]): m["qty"] for m in f["materials"]}
    loss = {(x["unit_id"], x["code"]): x["hours"] for x in f["losses"]}

    wb = Workbook()
    ws = wb.active
    ws.title = f"{d.strftime('%d-%m-%Y')} {shift}"

    # Column map of the equipment block.
    C_SL, C_PARTY, C_EQ, C_OMR, C_CMR, C_RH, C_LOC, C_WORK = range(1, 9)
    c_mat0 = 9
    c_mat_tot = c_mat0 + len(mcols_eq)
    c_dev = c_mat_tot + 1
    c_loss0 = c_dev + 1
    c_loss_tot = c_loss0 + len(lcols)
    c_rem = c_loss_tot + 1
    last_col = c_rem

    # ── title and header rows ──
    ws.merge_cells(start_row=1, start_column=1, end_row=3, end_column=c_mat_tot)
    _cell(ws, 1, 1, "KALIAPANI CHROMITE MINES\nM/S BALASORE ALLOYS LIMITED\nDAILY SHIFT REPORT",
          font=Font(bold=True, size=12), fill=TITLE)
    ws.row_dimensions[3].height = 24
    ws.merge_cells(start_row=4, start_column=1, end_row=4, end_column=3)
    _cell(ws, 4, 1, f"Date-{d.strftime('%d.%m.%Y')}", font=B, align=LEFT)
    ws.merge_cells(start_row=5, start_column=1, end_row=5, end_column=3)
    sh = next((s for s in f["shifts"] if s["code"] == shift), None)
    _cell(ws, 5, 1, f"SHIFT:- {shift}" + (f"  ({sh['start']}–{sh['end']}, {hours:g} h)" if sh else ""), font=B, align=LEFT)
    ws.merge_cells(start_row=4, start_column=C_LOC, end_row=4, end_column=C_WORK)
    _cell(ws, 4, C_LOC, "SHIFT INCHARGE", font=B, fill=HEAD)
    ws.merge_cells(start_row=5, start_column=C_LOC, end_row=5, end_column=C_WORK)
    _cell(ws, 5, C_LOC, f["report"]["shift_incharge"] or "", font=B)
    ws.merge_cells(start_row=4, start_column=c_mat0, end_row=4, end_column=c_mat_tot)
    _cell(ws, 4, c_mat0, "")
    ws.merge_cells(start_row=5, start_column=c_mat0, end_row=5, end_column=c_mat_tot)
    _cell(ws, 5, c_mat0, "MATERIAL HANDLING DETAILS", font=B, fill=MAT)
    ws.merge_cells(start_row=5, start_column=c_dev, end_row=5, end_column=c_loss_tot)
    _cell(ws, 5, c_dev, "DEVIATION HOURS", font=B, fill=LOSS)

    hdr = 6
    heads = {C_SL: "SL.NO", C_PARTY: "PARTY NAMES", C_EQ: "EQUIPMENT", C_OMR: "OMR", C_CMR: "CMR",
             C_RH: "R/ H", C_LOC: "LOCATION", C_WORK: "TYPE OF WORK", c_mat_tot: "TOTAL",
             c_dev: "DEVIATION HOUR", c_loss_tot: "TOTAL", c_rem: "REMARK"}
    for i, c in enumerate(mcols_eq):
        heads[c_mat0 + i] = c["label"]
    for i, c in enumerate(lcols):
        heads[c_loss0 + i] = c["label"]
    for c, v in heads.items():
        vertical = c >= c_dev and c != c_rem
        _cell(ws, hdr, c, v, font=B, fill=LOSS if c_dev <= c <= c_loss_tot else MAT if c_mat0 <= c <= c_mat_tot else HEAD,
              align=Alignment(horizontal="center", vertical="center", wrap_text=True, text_rotation=90 if vertical else 0))
    ws.row_dimensions[hdr].height = 122

    # ── equipment rows ──
    r0 = hdr + 1
    L = get_column_letter
    for i, u in enumerate(eq_units):
        r = r0 + i
        row = rows.get(u["unit_id"]) or {}
        _cell(ws, r, C_SL, i + 1)
        _cell(ws, r, C_PARTY, row.get("party") or u["party"] or "")
        _cell(ws, r, C_EQ, u["name"], font=B, align=LEFT)
        _cell(ws, r, C_OMR, row.get("omr"), fmt="0.0")
        _cell(ws, r, C_CMR, row.get("cmr"), fmt="0.0")
        _cell(ws, r, C_RH, f"=IF(AND(ISNUMBER({L(C_OMR)}{r}),ISNUMBER({L(C_CMR)}{r})),{L(C_CMR)}{r}-{L(C_OMR)}{r},\"\")",
              font=B, fill=CALC, fmt="0.0")
        _cell(ws, r, C_LOC, row.get("location") or "", align=LEFT)
        _cell(ws, r, C_WORK, row.get("work_type") or "", align=LEFT)
        for j, c in enumerate(mcols_eq):
            _cell(ws, r, c_mat0 + j, mat.get((u["unit_id"], c["code"])))
        _cell(ws, r, c_mat_tot, f"=SUM({L(c_mat0)}{r}:{L(c_mat_tot - 1)}{r})", font=B, fill=CALC)
        _cell(ws, r, c_dev, f"=IF(ISNUMBER({L(C_RH)}{r}),{hours:g}-{L(C_RH)}{r},\"\")", fill=CALC, fmt="0.0")
        for j, c in enumerate(lcols):
            _cell(ws, r, c_loss0 + j, loss.get((u["unit_id"], c["code"])))
        _cell(ws, r, c_loss_tot, f"=SUM({L(c_loss0)}{r}:{L(c_loss_tot - 1)}{r})", font=B, fill=CALC)
        _cell(ws, r, c_rem, row.get("remark") or "", align=LEFT)
    # Party names merged down a run of the same party, as the sheet does.
    i = 0
    while i < len(eq_units):
        p = (rows.get(eq_units[i]["unit_id"]) or {}).get("party") or eq_units[i]["party"] or ""
        j = i
        while j + 1 < len(eq_units) and ((rows.get(eq_units[j + 1]["unit_id"]) or {}).get("party") or eq_units[j + 1]["party"] or "") == p:
            j += 1
        if j > i and p:
            ws.merge_cells(start_row=r0 + i, start_column=C_PARTY, end_row=r0 + j, end_column=C_PARTY)
        i = j + 1
    r_end = r0 + len(eq_units) - 1
    rt = r_end + 1
    _cell(ws, rt, C_WORK, "TOTAL", font=B, fill=CALC)
    for c in [C_RH, *range(c_mat0, c_loss_tot + 1)]:
        _cell(ws, rt, c, f"=SUM({L(c)}{r0}:{L(c)}{r_end})", font=B, fill=CALC, fmt="0.0" if c in (C_RH, c_dev) else None)

    # ── dumpers ──
    rd = rt + 2
    ws.merge_cells(start_row=rd, start_column=1, end_row=rd, end_column=3)
    _cell(ws, rd, 1, "DUMPER DETAILS", font=B, fill=GREEN)
    hd = rd + 1
    D_OMR, D_CMR, d_mat0 = 4, 5, 6
    d_tot = d_mat0 + len(mcols_dm)
    _cell(ws, hd, 1, "SL.NO", font=B, fill=HEAD)
    ws.merge_cells(start_row=hd, start_column=2, end_row=hd, end_column=3)
    _cell(ws, hd, 2, "VEHICLE", font=B, fill=HEAD)
    _cell(ws, hd, D_OMR, "OMR", font=B, fill=HEAD)
    _cell(ws, hd, D_CMR, "CMR", font=B, fill=HEAD)
    for j, c in enumerate(mcols_dm):
        _cell(ws, hd, d_mat0 + j, c["label"], font=B, fill=MAT)
    _cell(ws, hd, d_tot, "TOTAL", font=B, fill=CALC)
    d0 = hd + 1
    for i, u in enumerate(dm_units):
        r = d0 + i
        row = rows.get(u["unit_id"]) or {}
        _cell(ws, r, 1, i + 1, font=B)
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=3)
        _cell(ws, r, 2, u["name"], font=B, align=LEFT)
        _cell(ws, r, D_OMR, row.get("omr"), fmt="0.0")
        _cell(ws, r, D_CMR, row.get("cmr"), fmt="0.0")
        for j, c in enumerate(mcols_dm):
            _cell(ws, r, d_mat0 + j, mat.get((u["unit_id"], c["code"])))
        _cell(ws, r, d_tot, f"=SUM({L(d_mat0)}{r}:{L(d_tot - 1)}{r})", font=B, fill=CALC)
    d_end = d0 + len(dm_units) - 1
    dt = d_end + 1
    _cell(ws, dt, D_CMR, "TOTAL", font=B, fill=CALC)
    for c in range(d_mat0, d_tot + 1):
        _cell(ws, dt, c, f"=SUM({L(c)}{d0}:{L(c)}{d_end})", font=B, fill=CALC)

    # ── remarks ──
    rr = dt + 3
    ws.merge_cells(start_row=rr, start_column=1, end_row=rr + 5, end_column=c_mat_tot)
    # The shift's own remark when one was saved (the box on the sheet is
    # editable per shift); otherwise the fixed line every shift starts from.
    _cell(ws, rr, 1, "REMARKS:-\n" + (f["report"]["remarks"] or f.get("fixed_remark") or ""), font=B,
          align=Alignment(horizontal="left", vertical="top", wrap_text=True))

    widths = {C_SL: 6, C_PARTY: 13, C_EQ: 18, C_OMR: 9, C_CMR: 9, C_RH: 6, C_LOC: 18, C_WORK: 28, c_rem: 30}
    for c in range(1, last_col + 1):
        ws.column_dimensions[L(c)].width = widths.get(c, 9 if c_mat0 <= c <= c_mat_tot else 5.5)
    ws.freeze_panes = ws.cell(row=hdr + 1, column=C_OMR)
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue(), f"Daily Shift Report {d.strftime('%d-%m-%Y')} Shift {shift}.xlsx"
