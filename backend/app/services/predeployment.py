"""The mine's pre-deployment equipment status sheet, as a screen.

The mine fills one of these in before every shift: every machine, is it Ready,
is it broken, is it in for maintenance, and a line about why. It has been a
spreadsheet typed out from scratch each time, which is why the same ten
breakdowns are retyped every morning and why the one Long B/D hiding among
them is invisible.

WHAT THIS DOES NOT DO IS INVENT A PLACE TO PUT IT. Machine availability
already lives in availability_event: an episode with a state, a reason, who
recorded it and when it ended. HOTO has been writing to it since November.
Giving the sheet its own table would mean two tables that both claim to say
whether a machine can work, drifting apart within a week -- the estate already
carries one of those (capacity against manpower) and it is not a pattern worth
repeating.

So a declaration here opens, updates or closes an episode there, and the fleet
board, the handover and this sheet are three windows onto one fact.

THE EPISODE OUTLIVES THE SHIFT, deliberately. A breakdown does not end because
A shift did: MAN-12's low RPM was on the sheet yesterday and is on it today.
So marking a machine down opens an episode that stays open until somebody says
it is fixed, and tomorrow's sheet arrives with it already filled in. That is
the whole difference between this and the spreadsheet -- you type what CHANGED
rather than everything, and what nobody changed is still true rather than
merely still typed.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

# ── the words the sheet uses, and what they are in the register ─────────────
#
# The left column is what a supervisor writes. The right is what goes in
# availability_event.state, which HOTO and the fleet board already read.
READY = "READY"
RUNNING_BD = "RUNNING_BD"
LONG_BD = "LONG_BD"
MAINTENANCE = "MAINTENANCE"

DECLARATIONS = {
    READY:       ("AVAILABLE",         None),
    RUNNING_BD:  ("BREAKDOWN",         "RUNNING"),
    LONG_BD:     ("BREAKDOWN",         "LONG"),
    MAINTENANCE: ("UNDER_MAINTENANCE", None),
}

# Reading it back the other way, for a sheet that shows what is already true.
def _declaration_of(state: str | None, down_kind: str | None) -> str:
    if state == "BREAKDOWN":
        return LONG_BD if down_kind == "LONG" else RUNNING_BD
    if state == "UNDER_MAINTENANCE":
        return MAINTENANCE
    if state in ("LOCKED",):
        # A handover has the machine. That is not one of the sheet's four
        # words, and pretending it is Ready would be a lie the sheet then
        # carries into the shift. It gets its own row state instead.
        return "LOCKED"
    return READY


# A tipper is haulage; everything else is equipment. That is the split the
# sheet's two columns make and the split its summary counts, and it comes
# from asset_type.category, which the register already fills in for all 97.
TIPPER_CATEGORY = "HAULAGE"

# Machines that are not in service do not appear. The sheet counts 27 owned
# tippers where the register holds 46, and the 19 are off-road, scrapped,
# cannibalised or in long-term maintenance -- a sheet listing them would ask
# the mine to declare a status for a machine that was sold.
IN_SERVICE = ("ACTIVE", "MAINTENANCE")


def sheet(db: Session, *, day: date, shift_code: str | None = None) -> dict:
    """Every machine in service, with what it was last declared to be."""
    rows = db.execute(text("""
        SELECT a.asset_id,
               a.fleet_code,
               a.asset_ref,
               a.ownership,
               a.status           AS register_status,
               t.name             AS type_name,
               t.category,
               (t.category = :tipper) AS is_tipper,
               h.state,
               h.down_kind,
               h.reason,
               h.remarks,
               h.started_at,
               h.declared_for,
               h.recorded_by,
               (CURRENT_DATE - h.started_at::date) AS down_days
          FROM asset a
          JOIN asset_type t ON t.asset_type_id = a.asset_type_id
          -- The one open episode that is not "available". A machine with
          -- nothing open is Ready, which is why this is a LEFT JOIN and why
          -- the sheet does not need a row per machine per day to exist.
          LEFT JOIN LATERAL (
                SELECT e.state, e.down_kind, e.reason, e.remarks,
                       e.started_at, e.declared_for, e.recorded_by
                  FROM availability_event e
                 WHERE e.asset_id = a.asset_id
                   AND e.ended_at IS NULL
                   AND e.state <> 'AVAILABLE'
                 ORDER BY e.started_at DESC
                 LIMIT 1
          ) h ON TRUE
         WHERE a.status = ANY(:live)
         ORDER BY (t.category = :tipper) DESC, a.fleet_code
    """), {"tipper": TIPPER_CATEGORY, "live": list(IN_SERVICE)}).mappings().all()

    machines = []
    for r in rows:
        said = _declaration_of(r["state"], r["down_kind"])
        machines.append({
            "asset_id": r["asset_id"],
            "fleet_code": r["fleet_code"],
            "asset_ref": r["asset_ref"],
            "type_name": r["type_name"],
            "category": r["category"],
            "is_tipper": bool(r["is_tipper"]),
            "hired": r["ownership"] == "HIRED",
            "declaration": said,
            "reason": r["reason"] or r["remarks"] or "",
            "since": r["started_at"].isoformat() if r["started_at"] else None,
            "down_days": int(r["down_days"]) if r["down_days"] is not None else None,
            "declared_for": r["declared_for"].isoformat() if r["declared_for"] else None,
            "recorded_by": r["recorded_by"],
            # True when this machine's status is carried over rather than
            # declared for today -- the sheet marks these so a supervisor can
            # see what nobody has looked at yet this morning.
            "carried_over": bool(r["state"]) and r["declared_for"] != day,
        })

    return {
        "day": day.isoformat(),
        "shift": shift_code,
        "machines": machines,
        "summary": _summary(machines),
    }


def _summary(machines: list[dict]) -> list[dict]:
    """The sheet's four boxes: owned/hired against tipper/equipment."""
    out = []
    for hired in (False, True):
        for tipper in (True, False):
            mine = [m for m in machines
                    if m["hired"] == hired and m["is_tipper"] == tipper]
            if not mine:
                continue
            down = [m for m in mine if m["declaration"] in
                    (RUNNING_BD, LONG_BD, MAINTENANCE)]
            out.append({
                "owner": "Hired" if hired else "Owned",
                "kind": "Tipper" if tipper else "Equipment",
                "total": len(mine),
                "running": len(mine) - len(down),
                "down": len(down),
                # Counted separately because it is the number that changes a
                # plan: a long breakdown is not coming back this week.
                "long_down": len([m for m in mine
                                  if m["declaration"] == LONG_BD]),
            })
    return out


class NotInService(Exception):
    """Asked to declare a status for a machine the sheet does not carry."""


def declare(db: Session, *, asset_id: int, declaration: str, reason: str,
            day: date, who: str, shift_instance_id: int | None = None) -> dict:
    """Record what a machine is, and say plainly what changed."""
    if declaration not in DECLARATIONS:
        raise ValueError(f"not one of the sheet's words: {declaration}")

    state, down_kind = DECLARATIONS[declaration]

    was = db.execute(text("""
        SELECT availability_event_id, state, down_kind, reason
          FROM availability_event
         WHERE asset_id = :a AND ended_at IS NULL AND state <> 'AVAILABLE'
         ORDER BY started_at DESC LIMIT 1
    """), {"a": asset_id}).mappings().first()

    machine = db.execute(text("""
        SELECT fleet_code, status FROM asset WHERE asset_id = :a
    """), {"a": asset_id}).mappings().first()
    if not machine:
        raise LookupError(f"No machine {asset_id} in the register.")
    name = machine["fleet_code"] or f"machine {asset_id}"

    # THE SHEET ONLY SHOWS MACHINES IN SERVICE, so recording against one that
    # is not would save something nobody can ever see again. That happened
    # while building this: BD-65-1 was declared a long breakdown, saved
    # cleanly, and was simply absent from the sheet afterwards -- because the
    # register has it SCRAPPED, while the mine's own paper still lists it as a
    # machine with a transmission failure. The disagreement is worth knowing
    # about; silently swallowing the declaration is not.
    if machine["status"] not in IN_SERVICE:
        raise NotInService(
            f"{name} is {str(machine['status']).lower().replace('_', ' ')} in "
            f"the register, so it is not on this sheet. If it is still a "
            f"machine the mine runs, change its status in the register first.")

    if declaration == READY:
        if not was:
            return {"changed": False, "message": f"{name} was already ready."}
        db.execute(text("""
            UPDATE availability_event
               SET ended_at = now(), released_by = :who
             WHERE availability_event_id = :id
        """), {"id": was["availability_event_id"], "who": who})
        back = _declaration_of(was["state"], was["down_kind"])
        return {"changed": True,
                "message": f"{name} is back in service, off {_plain(back)}."}

    if was and was["state"] == state and was["down_kind"] == down_kind:
        # Same status, possibly a better description of it. Updating beats
        # closing and reopening: the episode's start is how long the machine
        # has been down, and restarting it every morning would reset the one
        # number that tells you a breakdown has been ignored for a fortnight.
        db.execute(text("""
            UPDATE availability_event
               SET reason = :r, declared_for = :d, recorded_by = :who
             WHERE availability_event_id = :id
        """), {"id": was["availability_event_id"], "r": reason or None,
               "d": day, "who": who})
        return {"changed": False,
                "message": f"{name} is still {_plain(declaration)}."}

    if was:
        db.execute(text("""
            UPDATE availability_event SET ended_at = now(), released_by = :who
             WHERE availability_event_id = :id
        """), {"id": was["availability_event_id"], "who": who})

    db.execute(text("""
        INSERT INTO availability_event
               (asset_id, state, down_kind, reason, started_at, declared_for,
                shift_instance_id, source, recorded_by)
        VALUES (:a, :s, :k, :r, now(), :d, :si, 'PRE_DEPLOYMENT', :who)
    """), {"a": asset_id, "s": state, "k": down_kind, "r": reason or None,
           "d": day, "si": shift_instance_id, "who": who})

    if was:
        before = _declaration_of(was["state"], was["down_kind"])
        return {"changed": True,
                "message": f"{name} moved from {_plain(before)} "
                           f"to {_plain(declaration)}."}
    return {"changed": True, "message": f"{name} is now {_plain(declaration)}."}


def _plain(declaration: str) -> str:
    return {READY: "ready",
            RUNNING_BD: "running breakdown",
            LONG_BD: "long breakdown",
            MAINTENANCE: "maintenance",
            "LOCKED": "a handover"}.get(declaration, declaration.lower())


def to_xlsx(data: dict):
    """The sheet as a spreadsheet, in the shape the mine already reads.

    Not a dump of the table on screen. The mine's own sheet puts tippers down
    the left and machines down the right, splits each into availability then
    breakdowns then hire vehicles, and closes with four summary boxes — and
    people have been reading it that way for long enough that handing them a
    different arrangement would make them check it against the old one.

    The one thing it adds is the breakdown's age. A sheet retyped every
    morning cannot show that a machine has been down for five weeks, because
    every copy of it looks a day old.
    """
    import io
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Pre-deployment"

    title = Font(bold=True, size=14)
    head = Font(bold=True)
    band = PatternFill("solid", fgColor="FFC000")      # the sheet's own amber
    hire = PatternFill("solid", fgColor="DDEBF7")
    longbd = PatternFill("solid", fgColor="F8CBAD")
    thin = Side(style="thin", color="BFBFBF")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    mid = Alignment(horizontal="center", vertical="center")

    ws.merge_cells("A1:E1")
    ws["A1"] = "Pre-deployment Equipment status for mining Operation"
    ws["A1"].font = title
    ws["A1"].alignment = mid

    shift = data.get("shift") or "—"
    ws.merge_cells("A2:B2"); ws["A2"] = f"DT-{data['day']}"
    ws.merge_cells("C2:E2"); ws["C2"] = f"Shift-{shift}"
    for c in ("A2", "C2"):
        ws[c].font = head
        ws[c].alignment = mid

    row = 4

    def section(label: str) -> None:
        nonlocal row
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
        cell = ws.cell(row=row, column=1, value=label)
        cell.font = head
        cell.fill = band
        cell.alignment = mid
        row += 1
        for i, h in enumerate(("Machine", "Type", "Status", "Reason",
                               "Down for"), start=1):
            c = ws.cell(row=row, column=i, value=h)
            c.font = head
            c.border = box
        row += 1

    def write(machines: list[dict]) -> None:
        nonlocal row
        for m in machines:
            days = m.get("down_days")
            c = [m["fleet_code"], m.get("type_name") or "",
                 _sheet_word(m["declaration"]), m.get("reason") or "",
                 f"{days} days" if days else ""]
            for i, v in enumerate(c, start=1):
                cell = ws.cell(row=row, column=i, value=v)
                cell.border = box
                if m.get("hired"):
                    cell.fill = hire
                if m["declaration"] == LONG_BD:
                    cell.fill = longbd
            row += 1
        row += 1

    ms = data["machines"]
    ready = [m for m in ms if m["declaration"] == READY and not m["hired"]]
    down = [m for m in ms if m["declaration"] != READY and not m["hired"]]
    hired = [m for m in ms if m["hired"]]

    section("AVAILABILITY DETAILS")
    write(sorted(ready, key=lambda m: (not m["is_tipper"], m["fleet_code"])))
    section("BREAKDOWN DETAILS")
    write(sorted(down, key=lambda m: (not m["is_tipper"], m["fleet_code"])))
    section("HIRE VEHICLE DETAILS")
    write(sorted(hired, key=lambda m: (not m["is_tipper"], m["fleet_code"])))

    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
    c = ws.cell(row=row, column=1, value="SUMMARY")
    c.font = head; c.fill = band; c.alignment = mid
    row += 1
    for i, h in enumerate(("", "Total", "Running", "B/D", "Long B/D"), start=1):
        cell = ws.cell(row=row, column=i, value=h)
        cell.font = head; cell.border = box
    row += 1
    for s in data["summary"]:
        vals = (f"{s['owner']} {s['kind']}", s["total"], s["running"],
                s["down"], s["long_down"])
        for i, v in enumerate(vals, start=1):
            cell = ws.cell(row=row, column=i, value=v)
            cell.border = box
        row += 1

    for col, w in zip("ABCDE", (30, 24, 16, 42, 12)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A4"

    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    return out


def _sheet_word(declaration: str) -> str:
    """The sheet's own vocabulary, not the database's."""
    return {READY: "OK",
            RUNNING_BD: "Running B/D",
            LONG_BD: "Long B/D",
            MAINTENANCE: "Maintenance",
            "LOCKED": "In handover"}.get(declaration, declaration)
