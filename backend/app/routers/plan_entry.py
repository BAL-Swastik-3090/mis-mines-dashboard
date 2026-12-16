"""Filing the mine's three plans: despatch, the COB plant, and excavation.

The data moved to this platform in migrations 127 and 128 and has been READ
from here since 16 November. Nothing wrote it, because the screens did not
exist -- PPIC and Geology went on filing wherever they filed before, and that
copy stopped reaching the dashboard the moment the reads moved. This closes
that.

── ONE ROUTER, THREE PLANS ────────────────────────────────────────────────
They differ in their columns and in nothing else: a month of days, each day a
row, filed by one person and corrected by another. Three routers would be the
same four endpoints written three times, and the third would drift.

So the shape of each plan is DATA -- see PLANS below -- and the endpoints are
written once. A column that is generated in the database is not listed there
and so cannot be written here; the database would refuse it, but the screen
should never offer it in the first place.

── A MONTH AT A TIME, DELIBERATELY ────────────────────────────────────────
Both the people who file these work a month at a time: a sheet is prepared for
November and pasted in one go. Saving a day at a time would mean thirty
requests and thirty chances to stop half way, and the mine's own sheet has no
notion of a single day being "saved".

So a save is one transaction: either the month lands or none of it does.

── AND NOTHING IS DELETED TO MAKE ROOM ────────────────────────────────────
A save UPSERTS the days it was given and leaves every other day alone. A month
posted with ten days does not erase the other twenty. Removing a day is its
own endpoint, behind its own permission, because "I did not include it" and "I
want it gone" are different intentions and only one of them is reversible by
typing the figure again.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import (APIRouter, Body, Depends, File, Form, HTTPException,
                     Query, Request, UploadFile)
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.minehub_db import get_minehub_db
from app.services import mine_face_resolve, plan_sheet

router = APIRouter(prefix="/api/plan-entry", tags=["Plan Entry"])

VIEW = "plan.view"
DELETE = "plan.delete"


class Plan:
    """What one plan is: its table, its key, and the columns a person types."""

    def __init__(self, kind: str, table: str, date_col: str, edit_perm: str,
                 label: str, columns: list[tuple[str, str, str]],
                 extra_key: list[tuple[str, str]] | None = None,
                 text_columns: tuple[str, ...] = ("remarks",),
                 generated_group: str = "Computed"):
        self.kind = kind
        self.table = table
        self.date_col = date_col
        self.edit_perm = edit_perm
        self.label = label
        self.generated_group = generated_group
        #: (column, heading, group) in the order the screen shows them. The
        #: group is what the mine's own sheet calls that block of columns --
        #: Balasore, Sukinda -- and the grid bands them under it. Twenty-two
        #: columns in one flat run was unreadable; the first version of this
        #: screen proved it.
        #:
        #: GENERATED
        #: columns are absent on purpose -- the database computes them and
        #: would refuse a write, and offering them would invite a figure that
        #: disagrees with its own inputs.
        self.columns = columns
        #: Columns beyond the date that identify a row. Excavation is filed
        #: per shift and face, so a date alone does not name one.
        self.extra_key = extra_key or []
        self.text_columns = text_columns

    @property
    def key_columns(self) -> list[str]:
        return [self.date_col] + [c for c, _ in self.extra_key]


PLANS: dict[str, Plan] = {
    "despatch": Plan(
        kind="despatch", table="despatch_plan", date_col="plan_date",
        edit_perm="plan.despatch.edit", label="Despatch Plan",
        columns=[
            ("bal_crfe_qty", "Cr/Fe", "Balasore"),
            ("bal_hg_qty", "HG", "Balasore"),
            ("bal_mg_qty", "MG", "Balasore"),
            ("bal_lg_qty", "LG", "Balasore"),
            ("bal_cob_qty", "COB", "Balasore"),
            ("bal_lump_qty", "Lump", "Balasore"),
            ("suk_crfe_qty", "Cr/Fe", "Sukinda"),
            ("suk_hg_qty", "HG", "Sukinda"),
            ("suk_mg_qty", "MG", "Sukinda"),
            ("suk_lg_qty", "LG", "Sukinda"),
            ("suk_cob_qty", "COB", "Sukinda"),
            ("suk_lump_qty", "Lump", "Sukinda"),
            ("remarks", "Remarks", "Note"),
        ],
    ),
    # ELEVEN FIGURES, NOT SIXTEEN. Running hours, feed quantity, concentrate,
    # tailings and chrome recovery are generated -- see migration 127, where
    # each was proved against all 244 stored rows before being made so.
    "cobp": Plan(
        kind="cobp", table="cobp_plan", date_col="plan_date",
        edit_perm="plan.despatch.edit", label="COB Plant Plan",
        columns=[
            ("total_avail_hr", "Available", "Hours"),
            ("shutdown_hr", "Shutdown", "Hours"),
            ("throughput_capacity", "Capacity", "Rate MT/hr"),
            ("planned_feed_rate", "Planned feed", "Rate MT/hr"),
            ("feed_grade_cr2o3", "Cr2O3 %", "Feed"),
            ("feed_ratio_crfe", "Cr/Fe", "Feed"),
            ("weight_recovery", "Wt recovery %", "Feed"),
            ("concentrate_grade_cr2o3", "Cr2O3 %", "Concentrate"),
            ("concentrate_ratio_crfe", "Cr/Fe", "Concentrate"),
            ("tailings_grade_cr2o3", "Cr2O3 %", "Tailings"),
            ("remarks", "Remarks", "Note"),
        ],
    ),
    "excavation": Plan(
        kind="excavation", table="excavation_plan", date_col="prod_date",
        edit_perm="plan.excavation.edit", label="Daywise Excavation Plan",
        # face_desc is GONE from the typed columns. It was the only
        # description a face had, and that is exactly why seventeen faces
        # collected a hundred and nine spellings of themselves. The name now
        # comes from mine_face, through the foreign key migration 130 added,
        # and the server fills face_desc from it on write so the stored row
        # still reads on its own.
        columns=[
            ("ob_qty_cum", "OB CuM", "Overburden"),
            ("ore_qty", "Ore MT", "Ore"),
            ("hg_qty", "HG", "Ore"),
            ("mg_qty", "MG", "Ore"),
            ("lg_qty", "LG", "Ore"),
        ],
        extra_key=[("shift", "Shift"), ("loc_id", "Face #")],
        text_columns=(),
    ),
}


def _plan(kind: str) -> Plan:
    p = PLANS.get(kind)
    if p is None:
        raise HTTPException(404, f"There is no plan called '{kind}'.")
    return p


# ── WHAT A ROW HAS TO SATISFY ───────────────────────────────────────────────
# Two levels, and the difference matters.
#
# An ERROR is something the DATABASE will refuse. Every one below mirrors a
# CHECK constraint on the table. Before this existed the screen sent the row,
# Postgres refused it, and the person got a 500 with a constraint name in it —
# "cobp_plan_check" told nobody that they had typed more shutdown hours than
# there are hours in the day.
#
# A WARNING is something that is probably a typo but is sometimes just true.
# HG+MG+LG equals Ore on 4,142 of the 4,151 filed excavation rows; the other
# nine are real. So it is said out loud and not refused — a rule enforced
# against history that disagrees with it is a rule that will be worked around.
#
# Each returns a message or None, and names the column it is about so the
# screen can put the mark on the right cell.

def _num(rec: dict, col: str) -> float | None:
    v = rec.get(col)
    return None if v is None else float(v)


def _rules_cobp(rec: dict) -> list[dict]:
    out: list[dict] = []
    avail, down = _num(rec, "total_avail_hr"), _num(rec, "shutdown_hr")
    if avail is not None and down is not None and down > avail:
        out.append({"level": "error", "column": "shutdown_hr",
                    "message": f"Shutdown {down:g} hr is more than the "
                               f"{avail:g} hr available."})
    wr = _num(rec, "weight_recovery")
    if wr is not None and not (0 <= wr <= 100):
        out.append({"level": "error", "column": "weight_recovery",
                    "message": f"Weight recovery {wr:g} is not a percentage."})
    cap, feed = _num(rec, "throughput_capacity"), _num(rec, "planned_feed_rate")
    if cap is not None and feed is not None and feed > cap:
        # 236 of 238 rows plan BELOW capacity -- migration 127 proved the two
        # columns are not the same thing. Above it is possible, not usual.
        out.append({"level": "warning", "column": "planned_feed_rate",
                    "message": f"Planned feed {feed:g} is above the "
                               f"{cap:g} capacity."})
    fg = _num(rec, "feed_grade_cr2o3")
    cg = _num(rec, "concentrate_grade_cr2o3")
    if fg is not None and cg is not None and cg <= fg:
        out.append({"level": "warning", "column": "concentrate_grade_cr2o3",
                    "message": f"Concentrate {cg:g}% is not above the feed's "
                               f"{fg:g}%. Beneficiation raises the grade."})
    return out


def _rules_excavation(rec: dict) -> list[dict]:
    out: list[dict] = []
    sh = str(rec.get("shift") or "").strip().upper()
    if sh and sh not in ("A", "B", "C"):
        out.append({"level": "error", "column": "shift",
                    "message": f"'{sh}' is not a shift. The mine works A, B "
                               "and C."})
    ore = _num(rec, "ore_qty")
    parts = [_num(rec, c) for c in ("hg_qty", "mg_qty", "lg_qty")]
    if ore is not None and any(p is not None for p in parts):
        total = sum(p or 0.0 for p in parts)
        if abs(total - ore) > 0.01:
            out.append({"level": "warning", "column": "ore_qty",
                        "message": f"HG+MG+LG is {total:g}, but Ore is "
                                   f"{ore:g}."})
    return out


RULES = {"cobp": _rules_cobp, "excavation": _rules_excavation}


def _check_record(p: Plan, rec: dict) -> list[dict]:
    """Every rule for this plan, against one prepared row."""
    fn = RULES.get(p.kind)
    return fn(rec) if fn else []


def _prepare(p: Plan, rows: list[dict], first: date, last: date,
             month: str) -> tuple[list[dict], list[dict]]:
    """Rows from the wire into rows for the table, and everything wrong.

    ONE PREPARE, TWO CALLERS. The save path and the dry-run both come through
    here, so what the screen marks in red before you press File is computed by
    the same code that decides whether File succeeds. The first version had
    the checks only in save, and the screen's own idea of a valid row drifted
    from the server's within a week.

    It COLLECTS rather than raising. The caller decides whether a problem
    stops the write.
    """
    editable = {c for c, _h, _g in p.columns}
    prepared: list[dict] = []
    problems: list[dict] = []
    seen: dict[tuple, int] = {}

    def note(i: int, level: str, column: str | None, message: str) -> None:
        problems.append({"row": i, "level": level, "column": column,
                         "message": message})

    for i, raw in enumerate(rows, start=1):
        rec: dict[str, Any] = {}
        try:
            d = date.fromisoformat(str(raw.get(p.date_col, "")).strip()[:10])
        except ValueError:
            note(i, "error", p.date_col,
                 f"'{raw.get(p.date_col)}' is not a date.")
            continue
        if not (first <= d <= last):
            note(i, "error", p.date_col,
                 f"{d.isoformat()} is not in {month}. A sheet for the wrong "
                 "month is a mistake, not something to be accommodated.")
            continue
        rec[p.date_col] = d

        bad_key = False
        for col, heading in p.extra_key:
            v = raw.get(col)
            if v is None or str(v).strip() == "":
                note(i, "error", col, f"{heading} is needed to name the row.")
                bad_key = True
                continue
            if col.endswith("_id"):
                try:
                    rec[col] = int(v)
                except (TypeError, ValueError):
                    note(i, "error", col, f"{heading} '{v}' is not a number.")
                    bad_key = True
            else:
                rec[col] = str(v).strip().upper()
        if bad_key:
            continue

        # THE SAME ROW TWICE IN ONE PAYLOAD. The upsert would apply both and
        # keep the last, silently, so the person would see one of their two
        # figures and never learn which.
        key = tuple(rec[c] for c in p.key_columns)
        if key in seen:
            note(i, "error", None,
                 f"This is the same row as row {seen[key]}. "
                 + ("A day can have only one plan." if not p.extra_key else
                    "A day, shift and face together can have only one plan."))
            continue
        seen[key] = i

        # ── ABSENT IS NOT BLANK ─────────────────────────────────────────
        # A column the caller did not mention is left as it is stored. A
        # column sent as "" is cleared. The two are different intentions and
        # the first version of this conflated them: a row posted with two
        # figures wiped the other eleven, so pasting one corrected column into
        # a filled month erased the rest of that day. The test caught it on
        # 2 November -- suk_mg_qty 154.04 vanished to nothing.
        for col in editable:
            if col not in raw:
                continue
            v = raw.get(col)
            if v is None or str(v).strip() == "":
                rec[col] = None
                continue
            if col in p.text_columns:
                rec[col] = str(v).strip()[:200]
                continue
            try:
                num = float(str(v).replace(",", "").strip())
            except ValueError:
                note(i, "error", col,
                     f"'{v}' is not a number. A unit typed into a figure is "
                     "how the old MySQL column came to hold '292 cum'.")
                continue
            if num < 0:
                note(i, "error", col, f"{num:g} is negative. A plan cannot "
                                      "be less than nothing.")
                continue
            rec[col] = num

        for problem in _check_record(p, rec):
            note(i, problem["level"], problem["column"], problem["message"])
        prepared.append(rec)

    return prepared, problems


def _actor(request: Request) -> str:
    return getattr(request.state, "emp_id", None) or "unknown"


def _require(request: Request, code: str, doing: str) -> None:
    """Refuse plainly, naming what was being attempted.

    The permissions live per plan, not per module: PPIC files despatch and
    COB, Geology files excavation, and neither should be able to rewrite the
    other's by accident. See migration 129.
    """
    held = getattr(request.state, "permissions", None) or set()
    if code not in held:
        raise HTTPException(403, f"You do not have permission to {doing}.")


def _month_bounds(month: str) -> tuple[date, date]:
    """'YYYY-MM' to its first and last day.

    The month is a string rather than two dates because the screen works in
    months and a caller cannot then send a 'month' that is really six weeks.
    """
    try:
        year, mon = (int(x) for x in month.split("-"))
        first = date(year, mon, 1)
    except (ValueError, TypeError):
        raise HTTPException(400, f"'{month}' is not a month. Use YYYY-MM.")
    last = date(year + (mon == 12), (mon % 12) + 1, 1)
    return first, date.fromordinal(last.toordinal() - 1)


@router.get("/{kind}", summary="A month of one plan, as filed")
def get_month(kind: str, request: Request,
              month: str = Query(..., description="YYYY-MM"),
              db: Session = Depends(get_minehub_db)) -> dict:
    _require(request, VIEW, f"read the {_plan(kind).label.lower()}")
    p = _plan(kind)
    first, last = _month_bounds(month)

    cols = ", ".join(["t." + c for c in p.key_columns]
                     + ["t." + c for c, _, _g in p.columns]
                     + ["t.entry_id", "t.entry_date", "t.updated_by",
                        "t.updated_at", "t.revision"])
    # The excavation plan carries a face number. On its own it means nothing
    # to the person reading it, so the master's name comes along -- and the
    # text that was typed against the row before the master existed, which is
    # kept and shown when the two disagree.
    join, extra = "", ""
    if p.table == "excavation_plan":
        join = " LEFT JOIN minehub.mine_face f ON f.face_no = t.loc_id"
        extra = ", f.name AS face_name, f.face_kind, f.status AS face_status, t.face_desc AS face_typed"
    rows = db.execute(text(f"""
        SELECT {cols}{extra} FROM minehub.{p.table} t{join}
         WHERE t.{p.date_col} BETWEEN :f AND :t
         ORDER BY {', '.join('t.' + c for c in p.key_columns)}
    """), {"f": first, "t": last}).mappings().all()

    # The generated columns come back too, read-only, so the screen can show
    # the totals the mine checks its own sheet against without computing them
    # a second time in the browser and risking a different answer.
    generated = [r[0] for r in db.execute(text("""
        SELECT column_name FROM information_schema.columns
         WHERE table_schema='minehub' AND table_name=:t AND is_generated='ALWAYS'
         ORDER BY ordinal_position"""), {"t": p.table}).all()]
    gen_rows: dict[tuple, dict] = {}
    if generated:
        gcols = ", ".join(p.key_columns + generated)
        for g in db.execute(text(f"""
                SELECT {gcols} FROM minehub.{p.table}
                 WHERE {p.date_col} BETWEEN :f AND :t
            """), {"f": first, "t": last}).mappings().all():
            gen_rows[tuple(g[k] for k in p.key_columns)] = {
                c: g[c] for c in generated}

    out = []
    for r in rows:
        d = dict(r)
        d["computed"] = gen_rows.get(tuple(r[k] for k in p.key_columns), {})
        out.append(d)

    # ── WHAT THE MONTH ADDS UP TO ───────────────────────────────────────────
    # The mine checks a filed month against the total on its own sheet. Until
    # now that meant exporting the grid and summing it in Excel, which is both
    # a round trip and a second place for the figure to come out different.
    # Summed HERE, over the same rows the screen is showing, including the
    # generated columns -- so the Grand Total on screen is the database's own
    # and not the browser's arithmetic.
    def _sum(col: str) -> float | None:
        vals = [r[col] for r in out if r.get(col) is not None]
        if not vals:
            vals = [r["computed"].get(col) for r in out
                    if r.get("computed", {}).get(col) is not None]
        return round(sum(float(v) for v in vals), 3) if vals else None

    totals = {c: _sum(c) for c, _h, _g in p.columns if c not in p.text_columns}
    totals.update({c: _sum(c) for c in generated})

    days_filed = sorted({r[p.date_col] for r in out})
    all_days = [date.fromordinal(o)
                for o in range(first.toordinal(), last.toordinal() + 1)]
    missing = [d.isoformat() for d in all_days if d not in set(days_filed)]

    return {
        "kind": p.kind, "label": p.label, "month": month,
        "from": first.isoformat(), "to": last.isoformat(),
        "key_columns": p.key_columns,
        # The headings for the key columns, which the screen was rendering as
        # the raw column name -- "loc id" meant nothing to anybody.
        "key_headings": [{"name": p.date_col, "heading": "Day"}]
                        + [{"name": c, "heading": h} for c, h in p.extra_key],
        "columns": [{"name": c, "heading": h, "group": g,
                     "kind": "text" if c in p.text_columns else "number"}
                    for c, h, g in p.columns],
        "generated_group": p.generated_group,
        "generated": generated,
        "count": len(out),
        "rows": out,
        "totals": totals,
        "days_in_month": len(all_days),
        "days_filed": len(days_filed),
        "days_missing": missing,
        "may_edit": p.edit_perm in (getattr(request.state, "permissions", None) or set()),
        "may_delete": DELETE in (getattr(request.state, "permissions", None) or set()),
    }


def _filed_but_absent(p: Plan, db: Session, first: date, last: date,
                      rows: list[dict]) -> list[dict]:
    """Filed rows the given set does not contain, ON THE DAYS IT COVERS.

    The comparison is on the key columns and nothing else, as strings, so a
    date object and a date read back from Postgres are the same row.

    This is only ever meaningful for a WHOLE month -- an upload. The screen's
    own Save sends the rows a person edited and nothing else, so asking this
    question of that payload would name every row they did not touch.

    ── WHY ONLY THE DAYS THE SHEET COVERS ──────────────────────────────────
    A sheet dropping a FACE says that place is not being worked. A sheet
    stopping at the 15th says nothing whatever about the 16th -- it is half a
    month, not a month with sixteen days deleted. Sweeping the whole month
    would turn one partial upload into a fortnight of lost plan, and it would
    also make the screen's own promise -- "days not in it are left alone" --
    a lie. So a day with no row in the sheet is not touched at all; within
    the days it does cover, anything absent goes.
    """
    key = p.key_columns
    days = {str(r[p.date_col]) for r in rows if r.get(p.date_col) is not None}
    if not days:
        return []
    have = {tuple(str(r[k]) for k in key) for r in rows}
    return [dict(r) for r in db.execute(text(
        f"SELECT {', '.join(key)}, revision FROM minehub.{p.table} "
        f"WHERE {p.date_col} BETWEEN :a AND :b"),
        {"a": first, "b": last}).mappings().all()
        if str(r[p.date_col]) in days
        and tuple(str(r[k]) for k in key) not in have]


@router.put("/{kind}", summary="File a month of one plan")
def save_month(kind: str, request: Request,
               month: str = Body(..., embed=True),
               rows: list[dict] = Body(..., embed=True),
               faces: list[dict] | None = Body(None, embed=True),
               replace: bool = Body(False, embed=True),
               db: Session = Depends(get_minehub_db)) -> dict:
    p = _plan(kind)
    _require(request, p.edit_perm, f"file the {p.label.lower()}")
    # `is True`, not truthiness. An unsupplied Body default is an object,
    # and an object is truthy -- so a plain `if replace:` clears the month
    # for any caller that does not go through FastAPI's parameter resolution.
    # Nothing may delete a month by omission.
    clearing = replace is True
    # Refused BEFORE anything is written, not half way through the month.
    if clearing:
        _require(request, DELETE, "clear rows a re-upload no longer contains")
    first, last = _month_bounds(month)
    if not rows:
        raise HTTPException(400, "Nothing to file.")

    who = _actor(request)
    editable = {c for c, _, _g in p.columns}

    # ── THE FACES THE UPLOAD INTRODUCED ─────────────────────────────────────
    # Decided on the preview, acted on HERE, inside the same transaction as
    # the rows. A face created while the month that needs it is then refused
    # would leave the master carrying a place nothing references.
    #
    # `use`    point this wording at a face that exists.
    # `create` add it. create_face refuses to make a second row for a name
    #          the master already holds -- a retired one is brought back
    #          instead, which is what stops a typo becoming a duplicate.
    #
    # Either way the wording is REMEMBERED, so the same heading next month
    # resolves without asking.
    face_of: dict[str, int] = {}
    #: Faces created by THIS save, as (normalised name, face_no). A sheet can
    #: introduce one new place under two spellings; neither is in the master,
    #: so create_face's own guard -- which compares against the master -- sees
    #: nothing and makes two. They are compared against each other here.
    made: list[tuple[str, int]] = []
    for d in (faces or []):
        key = mine_face_resolve.normalise(d.get("heading") or d.get("norm"))
        if not key:
            continue
        action = (d.get("action") or "").lower()
        if action == "create":
            name = (d.get("name") or d.get("heading") or "").strip()
            if not name:
                raise HTTPException(400, "A new face needs a name.")
            nkey = mine_face_resolve.normalise(name)
            twin = next((no for nk, no in made
                         if nk == nkey
                         or mine_face_resolve.looks_like_typo(nkey, nk)), None)
            if twin is not None:
                face_no = twin
            else:
                face_no = mine_face_resolve.create_face(
                    db, name, d.get("face_kind") or "ORE_OB", who)
                made.append((nkey, face_no))
        elif action == "use":
            face_no = d.get("face_no")
            if not face_no:
                raise HTTPException(
                    400, f"No face was chosen for “{d.get('heading')}”.")
            if db.execute(text("SELECT 1 FROM minehub.mine_face "
                               "WHERE face_no = :f"), {"f": face_no}).scalar() is None:
                raise HTTPException(400, f"Face {face_no} is not on the list.")
        else:
            continue
        mine_face_resolve.remember(db, key, d.get("heading") or key,
                                   face_no, who)
        face_of[key] = face_no

    # A row that came off a cross-tab carries the sheet's wording rather than
    # a face number. Fill it in from what was just decided, or from an alias
    # settled on an earlier upload.
    if any("face_text" in r and not r.get("loc_id") for r in rows):
        for r in rows:
            if r.get("loc_id") or not r.get("face_text"):
                continue
            key = mine_face_resolve.normalise(r["face_text"])
            loc = face_of.get(key)
            if loc is None:
                hit = mine_face_resolve.resolve(db, [r["face_text"]])
                loc = hit[0]["face_no"] if hit else None
            if loc is None:
                raise HTTPException(
                    400, f"“{r['face_text']}” has no face. Nothing was saved.")
            r["loc_id"] = loc

    # ── VALIDATE EVERYTHING FIRST ───────────────────────────────────────────
    # A month is one action to the person who pasted it. Half a month stored
    # behind a rejected row is worse than nothing stored, because it looks
    # complete.
    prepared, problems = _prepare(p, rows, first, last, month)
    errors = [x for x in problems if x["level"] == "error"]
    if errors:
        # 422, and EVERY problem. The request was well formed; its contents
        # were not. A person correcting a month wants the list, not the first
        # one thirty times over.
        raise HTTPException(422, {
            "message": f"{len(errors)} problem(s) stopped this from being "
                       f"filed. Nothing was saved.",
            "problems": problems})

    # ── ONE TRANSACTION ─────────────────────────────────────────────────────
    key = p.key_columns
    saved = changed_fields = 0

    # WHAT IS ALREADY FILED, READ ONCE. This was a SELECT per row, and the
    # excavation plan runs to 681 rows in a month. On the screen that is
    # harmless -- the grid sends only the rows somebody edited -- but FILING
    # AN UPLOADED WORKBOOK SENDS THE WHOLE MONTH, and at the ~59ms it costs to
    # reach the database that was well over a minute of waiting for a request
    # the browser's proxy abandons at thirty seconds.
    #
    # Every prepared row is inside the month already: a row dated outside it
    # is refused further up, with "A sheet for the wrong month". So the
    # month's rows are exactly the rows this loop can ask about.
    existing = {
        tuple(r[k] for k in key): r
        for r in db.execute(text(
            f"SELECT {', '.join(key + sorted(editable))}, revision "
            f"  FROM minehub.{p.table} "
            f" WHERE {p.date_col} BETWEEN :first AND :last"),
            {"first": first, "last": last}).mappings()
    }

    # The face names a new excavation row needs, also read once rather than
    # one lookup per new row.
    face_names: dict = {}
    if p.table == "excavation_plan":
        face_names = {r[0]: r[1] for r in db.execute(text(
            "SELECT face_no, name FROM minehub.mine_face")).all()}

    upserts: dict[tuple, list[dict]] = {}
    hist: list[dict] = []

    for rec in prepared:
        was = existing.get(tuple(rec[k] for k in key))

        # Only the columns this row carries. Anything absent keeps whatever
        # is stored, on insert as well as on update.
        sent = [c for c in sorted(editable) if c in rec]

        # A NEW EXCAVATION ROW TAKES ITS DESCRIPTION FROM THE MASTER.
        # face_desc is no longer typed, but the column is NOT NULL-able by
        # habit and every historic row carries one -- a new row with it empty
        # would read as a gap rather than as a row whose name lives in
        # mine_face. Written once, at insert, from the face the row is for.
        if p.table == "excavation_plan" and was is None:
            nm = face_names.get(rec["loc_id"])
            if nm is None:
                raise HTTPException(
                    400, f"Row {rec[p.date_col]}: face {rec['loc_id']} is not "
                         "on the list. Add it on the Faces screen first — a "
                         "plan filed against a face nobody has named is how "
                         "the old free-text column collected 109 spellings.")
            rec["face_desc"] = nm
            sent = sent + ["face_desc"]

        # Rows carrying the same columns go out together. A sheet is almost
        # always uniform, so this is one or two statements for the month --
        # but grouping rather than assuming keeps a mixed payload correct,
        # and the parameters are built from `cols` alone so every row in a
        # batch has exactly the same keys.
        cols = key + sent
        batch = {c: rec[c] for c in cols}
        batch["who"] = who
        upserts.setdefault(tuple(cols), []).append(batch)

        # One history row per field that actually moved. A re-paste that
        # changes nothing records nothing; updated_at already carries the fact
        # that somebody pressed the button.
        rev = (int(was["revision"]) + 1) if was else 1
        for col in sent:
            # face_desc rides along in `sent` on an insert and is NOT one of
            # the plan's numeric columns, so formatting it as a figure threw
            # ValueError: could not convert string to float. Anything outside
            # `editable` is written down as the words it is.
            as_text = col in p.text_columns or col not in editable
            before = None if was is None or col not in was else was[col]
            after = rec[col]
            b = None if before is None else (
                str(before) if as_text else f"{float(before):g}")
            a = None if after is None else (
                str(after) if as_text else f"{float(after):g}")
            if b == a:
                continue
            hist.append({
                "kind": p.kind.upper() if p.kind != "cobp" else "COBP",
                "d": rec[p.date_col],
                "act": "ADDED" if was is None else "CHANGED",
                "f": col, "old": b, "new": a, "rev": rev, "who": who})
            changed_fields += 1
        saved += 1

    # The month, written. Order matters: the plan rows first, so a history
    # row never refers to a revision that is not there yet.
    for cols, batch in upserts.items():
        sent_cols = [c for c in cols if c not in key]
        db.execute(text(f"""
            INSERT INTO minehub.{p.table}
                   ({', '.join(cols)}, entry_id, entry_date,
                    updated_by, updated_at, revision)
            VALUES ({', '.join(':' + c for c in cols)}, :who, now(),
                    :who, now(), 1)
            ON CONFLICT ({', '.join(key)}) DO UPDATE SET
                   {', '.join(f'{c} = EXCLUDED.{c}' for c in sent_cols) or 'updated_by = EXCLUDED.updated_by'},
                   updated_by = EXCLUDED.updated_by,
                   updated_at = now(),
                   revision   = minehub.{p.table}.revision + 1
        """), batch)

    if hist:
        db.execute(text("""
            INSERT INTO minehub.plan_entry_hist
                   (plan_kind, plan_date, action, field,
                    old_value, new_value, revision, entry_id)
            VALUES (:kind, :d, :act, :f, :old, :new, :rev, :who)
        """), hist)

    # ── WHAT THE SHEET NO LONGER CONTAINS ───────────────────────────────────
    # Only on `replace`, which only an upload sets. The screen's own Save
    # sends the rows a person edited and nothing else, so clearing on that
    # payload would erase the whole month to correct one cell.
    #
    # Removing a face from the sheet is how the mine says that place is not
    # being worked this month, and leaving its old figures filed made the
    # month read as a plan nobody wrote. Every removal is written down with
    # the same REMOVED/row shape the Remove-a-day button uses, so the month's
    # history reads as one story however the row went.
    removed = 0
    if clearing:
        key = p.key_columns
        gone = list(_filed_but_absent(p, db, first, last, prepared))
        if gone:
            # Two statements for the whole clear-out, not two per row. This
            # runs only on an upload, which is the same payload that brings
            # the whole month with it.
            db.execute(text(
                f"DELETE FROM minehub.{p.table} "
                f"WHERE {' AND '.join(f'{k} = :{k}' for k in key)}"),
                [{k: g[k] for k in key} for g in gone])
            db.execute(text("""
                INSERT INTO minehub.plan_entry_hist
                       (plan_kind, plan_date, action, field,
                        old_value, new_value, revision, entry_id)
                VALUES (:kind, :d, 'REMOVED', 'row', 'filed', NULL, :rev, :who)
            """), [{"kind": p.kind.upper() if p.kind != "cobp" else "COBP",
                    "d": g[p.date_col], "rev": int(g["revision"]) + 1,
                    "who": who} for g in gone])
            removed = len(gone)

    db.commit()
    return {"kind": p.kind, "month": month, "saved": saved,
            "fields_changed": changed_fields, "removed": removed,
            "filed_by": who}


@router.post("/{kind}/check", summary="What is wrong with these rows")
def check_month(kind: str, request: Request,
                month: str = Body(..., embed=True),
                rows: list[dict] = Body(..., embed=True)) -> dict:
    """The save path's own verdict, without saving.

    The screen calls this as the person types so a problem is marked on the
    cell rather than discovered on File. It runs _prepare, which IS the save
    path's preparation, so the two cannot disagree.
    """
    _require(request, VIEW, f"read the {_plan(kind).label.lower()}")
    p = _plan(kind)
    first, last = _month_bounds(month)
    prepared, problems = _prepare(p, rows, first, last, month)
    return {
        "kind": p.kind, "month": month,
        "rows_checked": len(rows),
        "rows_ok": len(prepared),
        "errors": sum(1 for x in problems if x["level"] == "error"),
        "warnings": sum(1 for x in problems if x["level"] == "warning"),
        "problems": problems,
        "may_file": not any(x["level"] == "error" for x in problems),
    }


@router.get("/{kind}/template", summary="An empty month, as a workbook")
def template(kind: str, request: Request,
             month: str = Query(..., description="YYYY-MM"),
             db: Session = Depends(get_minehub_db)):
    """The month, dated and headed, with the figures blank.

    THE EXCAVATION TEMPLATE CARRIES LAST MONTH'S SHAPE. That plan is filed per
    day per shift per face -- fourteen rows a day in November -- and a
    template listing only the days would make somebody rebuild that structure
    by hand every month. The shape comes from the most recent month that has
    any rows, so a template is useful from the first time it is downloaded.
    """
    from fastapi.responses import Response

    _require(request, VIEW, f"read the {_plan(kind).label.lower()}")
    p = _plan(kind)
    first, _last = _month_bounds(month)

    shape = None
    if p.extra_key:
        cols = ", ".join(c for c, _h in p.extra_key)
        prev = db.execute(text(f"""
            SELECT DISTINCT {cols} FROM minehub.{p.table}
             WHERE {p.date_col} = (
                   SELECT max({p.date_col}) FROM minehub.{p.table}
                    WHERE {p.date_col} < :f)
             ORDER BY {cols}"""), {"f": first}).mappings().all()
        shape = [dict(r) for r in prev]

    data = plan_sheet.build_template(p, first.year, first.month, shape)
    name = f"{p.kind}-plan-{month}.xlsx"
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument."
                   "spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/{kind}/upload", summary="Read a workbook, and say what is in it")
async def upload(kind: str, request: Request,
                 month: str = Form(..., description="YYYY-MM"),
                 file: UploadFile = File(...),
                 db: Session = Depends(get_minehub_db)) -> dict:
    """Parse an uploaded month and return it for review. NOTHING IS SAVED.

    The person sees the rows and every problem, then presses File, which goes
    through PUT like any other save. Parsing and writing are deliberately two
    steps: an upload that wrote on arrival would make "let me see what is in
    this file" an irreversible act.
    """
    p = _plan(kind)
    _require(request, p.edit_perm, f"file the {p.label.lower()}")
    first, _last = _month_bounds(month)

    name = (file.filename or "").lower()
    if not name.endswith((".xlsx", ".xlsm")):
        raise HTTPException(400, "Please choose an Excel file (.xlsx).")
    data = await file.read()
    if not data:
        raise HTTPException(400, "That file is empty.")
    if len(data) > plan_sheet.MAX_UPLOAD:
        raise HTTPException(400, "That file is larger than 5 MB — a month's "
                                 "plan should be a few kilobytes.")

    # ── WHICH SHAPE IS THIS? ────────────────────────────────────────────────
    # Two layouts reach this endpoint and neither is the other's fallback.
    # The flat one is what Template produces. The cross-tab is what the mine
    # itself writes -- a three-row header of place, shift and grade, and one
    # row per date. The cross-tab is looked for FIRST because its signature
    # (a row naming two or more shifts) is unambiguous: the flat template has
    # a single 'Shift' column and no 'A Shift' cell anywhere.
    try:
        ws = plan_sheet.open_sheet(data)
        as_matrix = (p.table == "excavation_plan"
                     and plan_sheet.find_matrix(ws) is not None)
        read = (plan_sheet.parse_matrix(ws, first.year, first.month)
                if as_matrix else
                plan_sheet.parse(p, data, first.year, first.month))
    except plan_sheet.SheetError as e:
        raise HTTPException(422, {"message": "That file could not be read as "
                                             f"a {p.label.lower()}.",
                                  "problems": e.problems}) from e

    # ── THE HEADINGS, TURNED INTO FACES ─────────────────────────────────────
    # A cross-tab names its faces in words. Resolving those words is the only
    # part of this upload that can need a person, and it happens here so the
    # preview can show the mapping BEFORE anything is created. Nothing is
    # written: an alias is remembered and a face is added at File, not now.
    faces: list[dict] = []
    if read.get("layout") == "matrix":
        faces = mine_face_resolve.resolve(db, read["face_headings"])
        kinds = read.get("face_kinds") or {}
        for f in faces:
            f["face_kind"] = kinds.get(f["heading"], "ORE_OB")
        known = {f["norm"]: f["face_no"] for f in faces if f["face_no"]}
        for row in read["rows"]:
            loc = known.get(mine_face_resolve.normalise(row.get("face_text")))
            if loc is not None:
                row["loc_id"] = loc

    # The rows the sheet gave, put through the save path's own checks, so the
    # preview says exactly what File would say. Rows whose face is still
    # undecided are held back from that check -- they would every one of them
    # complain that Face # is blank, burying the real figures under a
    # repetition of something the mapping panel already says once.
    undecided = {f["norm"] for f in faces if not f["face_no"]}
    checkable = [r for r in read["rows"]
                 if mine_face_resolve.normalise(r.get("face_text"))
                 not in undecided] if undecided else read["rows"]

    prepared, problems = _prepare(p, checkable, first, _last, month)
    for text_problem in read["problems"]:
        problems.append({"row": None, "level": "error", "column": None,
                         "message": text_problem})
    for f in faces:
        if f["face_no"]:
            continue
        # An error, so the month cannot be filed while a heading is unplaced.
        # It is not a complaint about the file -- it is the one question the
        # upload cannot answer by itself.
        problems.append({
            "row": None, "level": "error", "column": "loc_id",
            "message": f"“{f['heading']}” is not on the face list yet. "
                       + (f["note"] or "Choose a face for it, or add it.")})

    return {
        "kind": p.kind, "month": month, "filename": file.filename,
        "sheet": read["sheet"], "header_row": read["header_row"],
        "layout": read.get("layout", "flat"),
        "columns_missing": read["columns_missing"],
        "rows": read["rows"],
        "rows_read": len(read["rows"]),
        "faces": faces,
        "faces_undecided": len(undecided),
        # How many filed rows this sheet does not contain, and so would be
        # cleared on File. Null while a heading is unanswered: those rows are
        # held back from `prepared`, and counting them would report a place
        # as deleted when it is only undecided.
        "rows_removed": (None if undecided
                         else len(_filed_but_absent(p, db, first, _last,
                                                    prepared))),
        "errors": sum(1 for x in problems if x["level"] == "error"),
        "warnings": sum(1 for x in problems if x["level"] == "warning"),
        "problems": problems,
        "may_file": not any(x["level"] == "error" for x in problems),
    }


@router.delete("/{kind}", summary="Remove one filed day")
def delete_day(kind: str, request: Request,
               on_date: date = Query(..., description="The day to remove"),
               db: Session = Depends(get_minehub_db)) -> dict:
    p = _plan(kind)
    _require(request, p.edit_perm, f"file the {p.label.lower()}")
    # Deleting is its own permission. Correcting a figure and erasing the day
    # are different intentions, and only one of them can be undone by typing
    # the number again.
    _require(request, DELETE, "remove a filed day")

    who = _actor(request)
    gone = db.execute(text(
        f"DELETE FROM minehub.{p.table} WHERE {p.date_col} = :d "
        f"RETURNING {', '.join(p.key_columns)}, revision"),
        {"d": on_date}).mappings().all()
    if gone:
        db.execute(text("""
            INSERT INTO minehub.plan_entry_hist
                   (plan_kind, plan_date, action, field,
                    old_value, new_value, revision, entry_id)
            VALUES (:kind, :d, 'REMOVED', 'row', 'filed', NULL, :rev, :who)
        """), [{"kind": p.kind.upper() if p.kind != "cobp" else "COBP",
                "d": on_date, "rev": int(g["revision"]) + 1, "who": who}
               for g in gone])
    db.commit()
    return {"kind": p.kind, "date": on_date.isoformat(),
            "removed": len(gone), "removed_by": who}


@router.get("/{kind}/history", summary="What changed, and who changed it")
def history(kind: str, request: Request,
            month: str = Query(..., description="YYYY-MM"),
            db: Session = Depends(get_minehub_db)) -> dict:
    p = _plan(kind)
    _require(request, VIEW, f"read the {p.label.lower()}")
    first, last = _month_bounds(month)
    rows = db.execute(text("""
        SELECT plan_date, action, field, old_value, new_value,
               revision, entry_id, entry_date
          FROM minehub.plan_entry_hist
         WHERE plan_kind = :kind AND plan_date BETWEEN :f AND :t
         ORDER BY entry_date DESC, id DESC
         LIMIT 500
    """), {"kind": p.kind.upper() if p.kind != "cobp" else "COBP",
           "f": first, "t": last}).mappings().all()
    return {"kind": p.kind, "month": month, "count": len(rows),
            "entries": [dict(r) for r in rows]}


# ── THE FACES ───────────────────────────────────────────────────────────────
# A list somebody maintains, so the excavation plan can offer a dropdown
# instead of a number and a free-text box. See migration 130 for why it did
# not exist: loc_id pointed at a master that had never held a row, and
# seventeen faces had collected a hundred and nine spellings between them.
#
# It sits on this router rather than its own because it is read by the plan
# screen on every load, and a second router would be a second permission rule
# saying the same thing.

FACE_KINDS = ("ORE", "OB", "ORE_OB", "DUMP", "OTHER")


@router.get("/faces/list", summary="The mining faces")
def list_faces(request: Request,
               include_inactive: bool = Query(True),
               db: Session = Depends(get_minehub_db)) -> dict:
    _require(request, VIEW, "read the faces")
    rows = db.execute(text(f"""
        SELECT f.face_no, f.name, f.face_kind, f.bench_rl, f.status, f.note,
               f.entry_id, f.updated_by, f.updated_at, f.revision,
               (SELECT max(prod_date) FROM minehub.excavation_plan e
                 WHERE e.loc_id = f.face_no) AS last_planned,
               (SELECT count(*) FROM minehub.excavation_plan e
                 WHERE e.loc_id = f.face_no) AS rows_planned
          FROM minehub.mine_face f
         {"" if include_inactive else "WHERE f.status = 'ACTIVE'"}
         ORDER BY f.status, f.name
    """)).mappings().all()
    perms = getattr(request.state, "permissions", None) or set()
    return {"count": len(rows), "faces": [dict(r) for r in rows],
            "kinds": list(FACE_KINDS),
            "may_edit": "plan.excavation.edit" in perms}


@router.put("/faces/save", summary="Add or correct a face")
def save_face(request: Request, body: dict = Body(...),
              db: Session = Depends(get_minehub_db)) -> dict:
    # The excavation plan's own permission: the person who files the plan is
    # the person who knows what the faces are called.
    _require(request, "plan.excavation.edit", "maintain the faces")
    who = _actor(request)

    try:
        face_no = int(body.get("face_no"))
    except (TypeError, ValueError):
        raise HTTPException(400, "A face needs its number.")
    name = str(body.get("name", "")).strip()
    if not name:
        raise HTTPException(400, "A face needs a name.")
    kind = str(body.get("face_kind", "ORE_OB")).strip().upper()
    if kind not in FACE_KINDS:
        raise HTTPException(400, f"'{kind}' is not one of {', '.join(FACE_KINDS)}.")
    status = str(body.get("status", "ACTIVE")).strip().upper()
    if status not in ("ACTIVE", "INACTIVE"):
        raise HTTPException(400, "A face is ACTIVE or INACTIVE.")
    bench = (str(body.get("bench_rl", "")).strip() or None)
    note = (str(body.get("note", "")).strip() or None)

    # The name is unique, and the refusal should say which face holds it
    # rather than showing a constraint violation.
    clash = db.execute(text("""
        SELECT face_no FROM minehub.mine_face
         WHERE lower(name) = lower(:n) AND face_no <> :f
    """), {"n": name, "f": face_no}).scalar()
    if clash:
        raise HTTPException(
            409, f"Face {clash} is already called '{name}'. Two faces with "
                 "one name is what this list exists to stop.")

    was = db.execute(text("""
        SELECT name, face_kind, bench_rl, status, note, revision
          FROM minehub.mine_face WHERE face_no = :f
    """), {"f": face_no}).mappings().first()

    db.execute(text("""
        INSERT INTO minehub.mine_face
               (face_no, name, face_kind, bench_rl, status, note,
                entry_id, entry_date, updated_by, updated_at, revision)
        VALUES (:f, :n, :k, :b, :s, :note, :who, now(), :who, now(), 1)
        ON CONFLICT (face_no) DO UPDATE SET
               name       = EXCLUDED.name,
               face_kind  = EXCLUDED.face_kind,
               bench_rl   = EXCLUDED.bench_rl,
               status     = EXCLUDED.status,
               note       = EXCLUDED.note,
               updated_by = EXCLUDED.updated_by,
               updated_at = now(),
               revision   = minehub.mine_face.revision + 1
    """), {"f": face_no, "n": name, "k": kind, "b": bench, "s": status,
           "note": note, "who": who})

    rev = (int(was["revision"]) + 1) if was else 1
    for field, before, after in (("name", was and was["name"], name),
                                 ("face_kind", was and was["face_kind"], kind),
                                 ("bench_rl", was and was["bench_rl"], bench),
                                 ("status", was and was["status"], status),
                                 ("note", was and was["note"], note)):
        b = None if before in (None, "") else str(before)
        a = None if after in (None, "") else str(after)
        if b == a:
            continue
        db.execute(text("""
            INSERT INTO minehub.mine_face_hist
                   (face_no, action, field, old_value, new_value, revision, entry_id)
            VALUES (:f, :act, :fl, :old, :new, :rev, :who)
        """), {"f": face_no, "act": "ADDED" if was is None else "CHANGED",
               "fl": field, "old": b, "new": a, "rev": rev, "who": who})

    db.commit()
    return {"face_no": face_no, "name": name, "saved_by": who,
            "created": was is None}
