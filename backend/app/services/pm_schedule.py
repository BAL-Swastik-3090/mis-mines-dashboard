"""Which day a preventive maintenance should land on.

SAP decides WHAT each machine needs and WHEN it falls due. This module decides
WHICH DAY inside the due window the service actually happens, so that the mine
can still work the month. That is the only part SAP has no view of: it knows an
excavator is due at 500 engine hours, and nothing about blasting days, Sundays,
or the fact that two of the three overburden machines are already in the
workshop.

THREE THINGS IT DOES

    learn_from_sap   read the maintenance calls SAP has already raised and
                     work out, per machine per task, how often it comes round
                     and when it was last done
    generate         place next month's services on days, under the mine's
                     own rules, and say in words why each one sits where it does
    calendar / grid  read a placed month back, by day and by machine

WHAT IT DELIBERATELY DOES NOT DO

It does not invent maintenance. Every plan it imports is one SAP already runs;
every plan it does not import is one somebody at the mine typed, because the
hired fleet — SANY, TATA-490, the two TATA-350s, the 210 and all the PRIMA —
is not in SAP PM at all.

It does not write to SAP, and it does not pretend its dates are SAP's. A date
here is the mine's intention. SAP's completion record stays the record.

THE ONE THING WORTH KNOWING ABOUT THE SAP FEED

`sap_odata_api.mm_plant_maint_calibration` is misnamed: it is the maintenance
order / plan-call table, not calibration. And nothing in it is future-dated —
it carries orders already raised, not SAP's forward scheduling overview. So the
cycle can be learned from it, but next month's dates cannot be read out of it.
That is why this module computes them.
"""
from __future__ import annotations

import calendar as _cal
import re
from datetime import date, timedelta

from sqlalchemy import text

SCOPES = ("MINES", "COB")

# Which SAP plant each scope is. The mine is 1200 and the beneficiation plant
# is 1210; both are in the same feed.
PLANT = {"MINES": "1200", "COB": "1210"}

# Plant 1200 also carries the quality lab's sampling rounds — effluent inlet,
# village dust points, bachelors' barracks — on work centre QCLAB. They are
# statutory sampling, not machine maintenance, and putting them on the fleet
# calendar would bury the eight machines that matter under 200 water samples.
WORK_CENTRES = {
    "MINES": ("MINEAUTO", "MINEMECH", "MINEELEC", "MINEINST"),
    "COB":   ("COBMECH", "COBELECT", "COBINSTR"),
}

CLASSES = ("EXCAVATOR", "TIPPER", "PLANT", "OTHER")

# How far a service may be dragged from its ideal date before the schedule
# admits it could not be placed. Half a cycle, never more than a week: a
# fortnightly PM may move three days, a 500-hour one a week.
MAX_SHIFT_DAYS = 7


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def month_bounds(month: date) -> tuple[date, date]:
    """First and last day of the month `month` falls in."""
    first = month.replace(day=1)
    last = first.replace(day=_cal.monthrange(first.year, first.month)[1])
    return first, last


def _dmy(d: date) -> str:
    """A date as "3 Dec". Written out because %-d is POSIX-only and dev is Windows."""
    return f"{d.day} {_cal.month_abbr[d.month]}"


def _norm_scope(scope: str) -> str:
    s = (scope or "").upper()
    if s not in SCOPES:
        raise ValueError(f"scope must be one of {SCOPES}, not {scope!r}")
    return s


# ---------------------------------------------------------------------------
# 1. Learning the plans SAP already runs
# ---------------------------------------------------------------------------
_LEARN_SQL = """
WITH calls AS (
    SELECT nullif(btrim(c.equipment_no), '')    AS equipment_no,
           btrim(c.maint_item_text)             AS plan_text,
           nullif(btrim(c.maintenance_plan), '') AS sap_plan,
           btrim(c.main_work_ctr)               AS work_centre,
           c.basic_start_date                   AS on_date,
           c.completion_date
      FROM sap_odata_api.mm_plant_maint_calibration c
     WHERE c.plant = :plant
       AND btrim(coalesce(c.main_work_ctr, '')) = ANY(:centres)
       AND c.basic_start_date IS NOT NULL
       AND btrim(coalesce(c.maint_item_text, '')) <> ''
       AND c.basic_start_date >= (current_date - make_interval(months => :months))
), gaps AS (
    SELECT equipment_no, plan_text, sap_plan, work_centre, on_date, completion_date,
           on_date - lag(on_date) OVER (PARTITION BY coalesce(equipment_no, plan_text),
                                                     plan_text
                                        ORDER BY on_date) AS gap
      FROM calls
)
SELECT coalesce(equipment_no, '')                  AS equipment_no,
       plan_text,
       min(sap_plan)                               AS sap_plan,
       min(work_centre)                            AS work_centre,
       count(*)                                    AS calls,
       percentile_disc(0.5) WITHIN GROUP (ORDER BY gap)
           FILTER (WHERE gap IS NOT NULL AND gap > 0) AS cycle_days,
       max(on_date)                                AS last_call,
       max(completion_date)                        AS last_done
  FROM gaps
 GROUP BY coalesce(equipment_no, ''), plan_text
HAVING count(*) >= 2
"""

# A MAN tipper's plan is called "MINES MAN49 CLIT TAS" and the feed carries no
# equipment number we hold for it, so the machine is named out of the text.
_MAN = re.compile(r"\bMAN[\s-]*(\d{1,3})\b", re.I)


def _resolve_names(pg, scope: str) -> tuple[dict, dict]:
    """Three lookups, tried in this order, because they are not equally good.

        fleet   oee_equip_master by SAP equipment number — the mine's own name
                for the machine, and the only source that knows an excavator
                from a tipper. Six machines agree by number.
        man     the MAN tipper number read out of the plan's own text. SAP
                carries an equipment number for these, and SAP's description
                for that number is not the fleet's name — so this has to be
                tried BEFORE the description, or thirty-five tippers come back
                as "OTHER" under a name nobody at the mine uses.
        desc    SAP's own equipment description. What names a COB rod mill or
                a dewatering pump, neither of which is in the fleet list.

    A description shared by several equipment numbers gets the tail of its
    number appended. Three ABB motors described identically would otherwise
    collide on pm_plan's one-plan-per-machine index and arrive as one motor.
    """
    fleet: dict[str, tuple[str, str]] = {}
    by_man: dict[str, tuple[str, str]] = {}
    # Active as of TODAY, from the dated decisions in oee_equip_status. The
    # master lost its status column in migration 103; reading it there fails
    # on any database 103 has run on, which includes production.
    from app.services import equipment_settings as eqs
    for r in eqs.resolve(pg, date.today(), active_only=True):
        cls = (r["equipment_class"] or "OTHER").upper()
        if cls not in CLASSES:
            cls = "OTHER"
        if r["sap_equipment_no"]:
            fleet[r["sap_equipment_no"].lstrip("0")] = (r["equipment_name"], cls)
        m = _MAN.search(r["name_shift_log"] or r["equipment_name"] or "")
        if m:
            by_man[m.group(1).lstrip("0") or "0"] = (r["equipment_name"], cls)

    rows = pg.execute(text(
        "SELECT equipmentnumber, btrim(equipmentdescription) AS d "
        "FROM sap_odata_api.zpm_equipment_master "
        "WHERE plant = :p AND coalesce(btrim(equipmentdescription), '') <> ''"
    ), {"p": PLANT[scope]}).mappings().all()

    shared: dict[str, int] = {}
    for r in rows:
        shared[r["d"]] = shared.get(r["d"], 0) + 1

    desc: dict[str, tuple[str, str]] = {}
    for r in rows:
        key = (r["equipmentnumber"] or "").lstrip("0")
        if not key:
            continue
        name = r["d"] if shared[r["d"]] == 1 else f"{r['d']} ({key[-6:]})"
        desc[key] = (name, "PLANT" if scope == "COB" else "OTHER")
    return fleet, by_man, desc


def learn_from_sap(pg, scope: str, months: int = 18) -> list[dict]:
    """What SAP's own calls say each machine's maintenance cycle is.

    Returns one entry per machine per task, never writes anything. `cycle_days`
    is the median gap between that plan's own calls — the median rather than the
    mean because one re-raised order six months late would otherwise double a
    fortnightly cycle.
    """
    scope = _norm_scope(scope)
    fleet, by_man, desc = _resolve_names(pg, scope)

    out: list[dict] = []
    rows = pg.execute(text(_LEARN_SQL), {
        "plant": PLANT[scope],
        "centres": list(WORK_CENTRES[scope]),
        "months": months,
    }).mappings().all()

    for r in rows:
        cycle = r["cycle_days"]
        if not cycle or cycle < 1:
            continue
        # A daily round is not a plan this calendar can place — it happens every
        # day by definition, and drawing it would fill the month with chips.
        if cycle < 3:
            continue
        # Nor is one that comes round less than once a year. MAN20's 500-hour
        # service shows a 512-day gap because SAP raised it exactly twice; a
        # figure from two points is not a cycle, and a monthly calendar is the
        # wrong place to chase it. pm_plan's CHECK refuses it either way.
        if cycle > 366:
            continue

        # Fleet first, then the MAN number in the text, then SAP's description.
        # The order is the point: see _resolve_names.
        name = cls = None
        key = (r["equipment_no"] or "").lstrip("0")
        if key and key in fleet:
            name, cls = fleet[key]
        if name is None:
            m = _MAN.search(r["plan_text"] or "")
            if m and (m.group(1).lstrip("0") or "0") in by_man:
                name, cls = by_man[m.group(1).lstrip("0") or "0"]
        if name is None and key and key in desc:
            name, cls = desc[key]
        if name is None:
            name = (r["plan_text"] or "").strip()
            cls = "PLANT" if scope == "COB" else "OTHER"

        out.append({
            "scope": scope,
            "equipment_name": name,
            "equipment_class": cls,
            "sap_equipment_no": r["equipment_no"] or None,
            "sap_maintenance_plan": r["sap_plan"],
            "plan_text": (r["plan_text"] or "").strip(),
            "work_centre": r["work_centre"],
            "cycle_days": int(cycle),
            "calls_seen": int(r["calls"]),
            # Prefer a real completion. Where SAP never closed the order — which
            # is common — the call's own start date is the best anchor there is.
            "last_done_on": r["last_done"] or r["last_call"],
        })
    # Two SAP rows can land on the same machine and the same task text once the
    # text has been truncated to twenty characters, which is how the feed
    # carries it. pm_plan holds one plan per machine per task, so they have to
    # be merged here rather than silently overwriting one another on insert.
    # The one SAP has raised more often is the one that describes the cycle.
    best: dict[tuple, dict] = {}
    for p in out:
        key = (p["equipment_name"].strip().lower(), p["plan_text"].strip().lower())
        if key not in best or p["calls_seen"] > best[key]["calls_seen"]:
            best[key] = p

    merged = sorted(best.values(),
                    key=lambda p: (p["equipment_name"].lower(),
                                   p["plan_text"].lower()))
    return merged


def import_plans(pg, scope: str, actor: str) -> dict:
    """Write what `learn_from_sap` found into `pm_plan`, updating in place.

    Safe to run again: a plan is keyed on scope + machine + task, so a second
    import refreshes the cycle and the last-done date rather than duplicating.
    A plan somebody typed by hand (source LOCAL) is never overwritten — the
    hired fleet's plans only exist because a person entered them.
    """
    scope = _norm_scope(scope)
    found = learn_from_sap(pg, scope)
    added = updated = skipped = 0

    # What is already here, read once. A SELECT per plan meant 165 queries
    # before a single row was written, and with the writes that was 330 round
    # trips to a database on another machine — over half a minute, which no
    # browser waits for. A plan is identified by its equipment and its text,
    # so that pair is the key on both sides.
    existing = {
        (r["k_equip"], r["k_text"]): (r["pm_plan_id"], r["source"])
        for r in pg.execute(text(
            "SELECT pm_plan_id, source, "
            "       lower(btrim(equipment_name)) AS k_equip, "
            "       lower(btrim(plan_text))      AS k_text "
            "  FROM pm_plan WHERE scope = :s"
        ), {"s": scope}).mappings()
    }

    to_update: list[dict] = []
    to_insert: list[dict] = []
    for p in found:
        row = existing.get(((p["equipment_name"] or "").strip().lower(),
                            (p["plan_text"] or "").strip().lower()))

        # A plan somebody wrote here outranks the feed. SAP does not know
        # about it and would otherwise overwrite it on every import.
        if row and row[1] == "LOCAL":
            skipped += 1
            continue

        if row:
            to_update.append({
                "c": p["cycle_days"], "d": p["last_done_on"],
                "w": p["work_centre"], "mp": p["sap_maintenance_plan"],
                "eq": p["sap_equipment_no"], "cl": p["equipment_class"],
                "by": actor, "id": row[0]})
            updated += 1
        else:
            to_insert.append({
                "s": scope, "e": p["equipment_name"], "cl": p["equipment_class"],
                "eq": p["sap_equipment_no"], "mp": p["sap_maintenance_plan"],
                "t": p["plan_text"], "w": p["work_centre"], "c": p["cycle_days"],
                "d": p["last_done_on"], "po": _default_order(p["equipment_class"]),
                "by": actor})
            added += 1

    if to_update:
        pg.execute(text(
            "UPDATE pm_plan SET cycle_days = :c, last_done_on = :d, "
            "       work_centre = :w, sap_maintenance_plan = :mp, "
            "       sap_equipment_no = :eq, equipment_class = :cl, "
            "       source = 'SAP', updated_by = :by "
            " WHERE pm_plan_id = :id"
        ), to_update)

    if to_insert:
        pg.execute(text(
            "INSERT INTO pm_plan (scope, equipment_name, equipment_class, "
            "  sap_equipment_no, sap_maintenance_plan, plan_text, work_centre, "
            "  cycle_days, last_done_on, source, place_order, created_by, updated_by) "
            "VALUES (:s, :e, :cl, :eq, :mp, :t, :w, :c, :d, 'SAP', :po, :by, :by)"
        ), to_insert)

    pg.commit()
    return {"scope": scope, "found": len(found), "added": added,
            "updated": updated, "kept_local": skipped}


def _default_order(cls: str) -> int:
    """Which machine gives way when two want the same day.

    An excavator stopped stops a face; a tipper stopped is covered by the rest
    of the fleet. So excavators are placed first and take the best days.
    """
    return {"EXCAVATOR": 10, "PLANT": 20, "TIPPER": 30}.get(cls, 50)


# ---------------------------------------------------------------------------
# 2. Placing a month
# ---------------------------------------------------------------------------
def _rules(pg, scope: str) -> dict:
    """Rules by class, with the scope's own catch-all behind each."""
    rows = pg.execute(text(
        "SELECT equipment_class, max_per_day, min_available, allow_sunday, "
        "       allow_holiday FROM pm_rule WHERE scope = :s"
    ), {"s": scope}).mappings().all()
    default = next((dict(r) for r in rows if r["equipment_class"] is None), None) \
        or {"max_per_day": 2, "min_available": None,
            "allow_sunday": True, "allow_holiday": False}
    out = {cls: default for cls in CLASSES}
    for r in rows:
        if r["equipment_class"]:
            out[r["equipment_class"]] = dict(r)
    return out


def _closed_days(pg, scope: str, first: date, last: date) -> tuple[dict, dict]:
    """Days nothing may be taken down, and why.

    Two sources, kept apart because they are answered differently: a blackout is
    the mine's own (a blasting day, a shutdown), and a holiday comes from the
    company's holiday list, which a rule may allow work on.
    """
    black = {
        r["on_date"]: r["reason"]
        for r in pg.execute(text(
            "SELECT on_date, reason FROM pm_blackout "
            " WHERE scope IN (:s, 'ALL') AND on_date BETWEEN :a AND :b"
        ), {"s": scope, "a": first, "b": last}).mappings()
    }
    hol = {
        r["holiday_date"]: r["name"]
        for r in pg.execute(text(
            "SELECT holiday_date, name FROM holiday "
            " WHERE stops_work AND holiday_date BETWEEN :a AND :b"
        ), {"a": first, "b": last}).mappings()
    }
    return black, hol


def _ideal_dates(plan: dict, first: date, last: date) -> list[tuple[date, bool]]:
    """When the cycle says this plan is due inside the month.

    Each entry is a date and whether it is a CATCH-UP — a service that was
    already overdue when the month began, as against one that falls due during
    it. The difference decides how far it may be moved, and that matters more
    than it sounds: on the first real run, 116 of the mine's 165 plans were
    overdue, every one of them landed on the 1st, and the day's limit turned
    291 of them into reported clashes. A backlog is not a clash. It is a
    backlog, and it should be spread across the month.

    A plan with no history at all is treated as overdue — better to show it and
    let somebody move it than to leave a machine off the calendar because
    nobody ever recorded a service on it.
    """
    cycle = max(1, int(plan["cycle_days"]))
    anchor = plan.get("last_done_on")
    if anchor is None:
        return [(first, True)]

    nxt = anchor + timedelta(days=cycle)
    catch_up = nxt < first
    # Overdue before the month even starts: bring it to the first day, once,
    # then carry on by the cycle. Without the clamp an eight-month-old anchor
    # would produce a dozen back-dated services nobody can do.
    if catch_up:
        nxt = first

    out: list[tuple[date, bool]] = []
    cap = (last - first).days // cycle + 2
    while nxt <= last and len(out) < cap:
        # Only the first of a run is the catch-up; anything after it is the
        # cycle running normally again.
        out.append((nxt, catch_up and not out))
        nxt = nxt + timedelta(days=cycle)
    return out


def _day_ok(day: date, cls: str, rule: dict, black: dict, hol: dict,
            load: dict) -> str | None:
    """Empty reason if the day is usable, else why it is not."""
    if day in black:
        return f"{_dmy(day)} is blocked: {black[day]}"
    if day.weekday() == 6 and not rule["allow_sunday"]:
        return f"{_dmy(day)} is a Sunday"
    if day in hol and not rule["allow_holiday"]:
        return f"{_dmy(day)} is {hol[day]}"
    if load.get((day, cls), 0) >= rule["max_per_day"]:
        n = rule["max_per_day"]
        word = "machine" if n == 1 else "machines"
        return (f"{_dmy(day)} already has {n} {cls.lower()} {word} down "
                f"— the limit is {n} a day")
    return None


def generate(pg, month: date, scope: str, actor: str) -> dict:
    """Place every due service in the month, and say why each one sits there.

    Services somebody placed by hand are kept exactly where they are and count
    against the day's limit; only what this engine placed before is replaced.
    A planner who moved a PM should not have it moved back by a regeneration.
    """
    scope = _norm_scope(scope)
    first, last = month_bounds(month)

    plans = [dict(r) for r in pg.execute(text(
        "SELECT pm_plan_id, equipment_name, equipment_class, plan_text, "
        "       cycle_days, last_done_on, place_order, work_centre, source "
        "  FROM pm_plan WHERE scope = :s AND is_active "
        " ORDER BY place_order, lower(equipment_name)"
    ), {"s": scope}).mappings()]
    if not plans:
        return {"scope": scope, "month": first.isoformat(), "placed": 0,
                "kept_by_hand": 0, "clashes": 0,
                "note": "No maintenance plans for this scope yet. "
                        "Import from SAP, or add one by hand."}

    rules = _rules(pg, scope)
    black, hol = _closed_days(pg, scope, first, last)

    # What a person placed stays, and occupies its day.
    kept = [dict(r) for r in pg.execute(text(
        "SELECT s.pm_slot_id, s.pm_plan_id, s.on_date, p.equipment_class "
        "  FROM pm_slot s JOIN pm_plan p USING (pm_plan_id) "
        " WHERE p.scope = :s AND s.plan_month = :m AND s.placed_by = 'HAND'"
    ), {"s": scope, "m": first}).mappings()]

    pg.execute(text(
        "DELETE FROM pm_slot s USING pm_plan p "
        " WHERE s.pm_plan_id = p.pm_plan_id AND p.scope = :s "
        "   AND s.plan_month = :m AND s.placed_by = 'ENGINE'"
    ), {"s": scope, "m": first})

    load: dict[tuple[date, str], int] = {}
    taken: set[tuple[int, date]] = set()
    # Placement is all in memory; only the writing touches the database, and
    # it is held back to a single statement at the end. See the note by the
    # INSERT below for what writing row by row cost.
    new_slots: list[dict] = []
    for k in kept:
        load[(k["on_date"], k["equipment_class"])] = \
            load.get((k["on_date"], k["equipment_class"]), 0) + 1
        taken.add((k["pm_plan_id"], k["on_date"]))

    # Every due service. Services that fall due during the month are placed
    # FIRST and get the days they actually want; the overdue backlog is then
    # spread into whatever is left. The other order would let a service nobody
    # has done since August take the day a fortnightly PM is due on.
    span = (last - first).days
    wanted: list[tuple[int, date, bool, dict]] = []
    for p in plans:
        for d, catch_up in _ideal_dates(p, first, last):
            wanted.append((1 if catch_up else 0, d, catch_up, p))
    wanted.sort(key=lambda w: (w[0], w[1], w[3]["place_order"],
                               w[3]["equipment_name"].lower()))

    placed = clashes = caught_up = 0
    for _, ideal, catch_up, p in wanted:
        cls = p["equipment_class"]
        rule = rules.get(cls, rules["OTHER"])
        # A service due this month may move half a cycle, up to a week. One
        # already overdue may go anywhere in the month — it is late whatever
        # happens, so the only question left is which day the mine can spare.
        shift = span if catch_up \
            else max(1, min(int(p["cycle_days"]) // 2, MAX_SHIFT_DAYS))

        chosen: date | None = None
        why = ""
        blocked_by = _day_ok(ideal, cls, rule, black, hol, load)
        if blocked_by is None and (p["pm_plan_id"], ideal) not in taken:
            chosen = ideal
            why = ("Overdue — put on the first day that had room."
                   if catch_up else "On its due date.")
        else:
            # Overdue work only ever moves forward; there is no earlier left.
            # Otherwise outward from the ideal date, a day early before a day
            # late, because early keeps the next service on its own cycle.
            offsets = range(1, shift + 1) if catch_up else \
                [o for d in range(1, shift + 1) for o in (-d, d)]
            for off in offsets:
                cand = ideal + timedelta(days=off)
                if cand < first or cand > last:
                    continue
                if (p["pm_plan_id"], cand) in taken:
                    continue
                if _day_ok(cand, cls, rule, black, hol, load) is None:
                    chosen = cand
                    if catch_up:
                        why = (f"Overdue — the first day with room was "
                               f"{_dmy(cand)}. {blocked_by}.")
                    else:
                        moved = "earlier" if off < 0 else "later"
                        why = (f"Moved {abs(off)} day"
                               f"{'s' if abs(off) > 1 else ''} {moved}: "
                               f"{blocked_by}.")
                    break

        is_clash = False
        if chosen is None:
            if (p["pm_plan_id"], ideal) in taken:
                continue   # already placed by hand on exactly this day
            chosen = ideal
            is_clash = True
            clashes += 1
            why = (f"No day in the month had room for it. {blocked_by}. "
                   f"The month is over-committed for {cls.lower()}s."
                   if catch_up else
                   f"Left on its due date — no day within {shift} either side "
                   f"was free. {blocked_by}.")
        if catch_up:
            caught_up += 1

        new_slots.append({"p": p["pm_plan_id"], "m": first, "d": chosen,
                          "i": ideal, "r": why, "c": is_clash, "by": actor})
        taken.add((p["pm_plan_id"], chosen))
        load[(chosen, cls)] = load.get((chosen, cls), 0) + 1
        placed += 1

    # ONE statement, not one per service. Written row by row this loop made
    # 352 round trips to a database on another machine and took 35 seconds to
    # place December — long enough that the dev server's proxy hung up and the
    # screen reported a failure while the backend was still working away at a
    # request nobody was listening for any more. Nothing had crashed; the log
    # showed no request at all, because uvicorn logs a request when it answers
    # and this one was never answered.
    if new_slots:
        pg.execute(text(
            "INSERT INTO pm_slot (pm_plan_id, plan_month, on_date, ideal_on, "
            "  status, placed_by, reason, is_clash, created_by, updated_by) "
            "VALUES (:p, :m, :d, :i, 'PLANNED', 'ENGINE', :r, :c, :by, :by) "
            "ON CONFLICT (pm_plan_id, on_date) DO NOTHING"
        ), new_slots)
    pg.commit()
    return {"scope": scope, "month": first.isoformat(), "placed": placed,
            "kept_by_hand": len(kept), "clashes": clashes,
            "caught_up": caught_up, "plans": len(plans)}


# ---------------------------------------------------------------------------
# 3. Reading a month back
# ---------------------------------------------------------------------------
_SLOTS_SQL = """
SELECT s.pm_slot_id, s.pm_plan_id, s.on_date, s.ideal_on, s.status,
       s.placed_by, s.reason, s.is_clash, s.done_on,
       p.equipment_name, p.equipment_class, p.plan_text, p.work_centre,
       p.cycle_days, p.source
  FROM pm_slot s
  JOIN pm_plan p USING (pm_plan_id)
 WHERE p.scope = :s AND s.on_date BETWEEN :a AND :b
 ORDER BY s.on_date, p.place_order, lower(p.equipment_name)
"""


def month_view(pg, month: date, scope: str) -> dict:
    """Everything a month's screen needs, in one read.

    `days` is the calendar — one entry per date, whatever is on it, and why the
    day is what it is. `grid` is the same month seen the other way round: one
    row per machine, one cell per day. Both come off the same query, because
    two queries would eventually disagree.
    """
    scope = _norm_scope(scope)
    first, last = month_bounds(month)
    black, hol = _closed_days(pg, scope, first, last)

    slots = [dict(r) for r in pg.execute(text(_SLOTS_SQL), {
        "s": scope, "a": first, "b": last}).mappings()]
    for s_ in slots:
        s_["on_date"] = s_["on_date"].isoformat()
        s_["ideal_on"] = s_["ideal_on"].isoformat() if s_["ideal_on"] else None
        s_["done_on"] = s_["done_on"].isoformat() if s_["done_on"] else None

    by_day: dict[str, list[dict]] = {}
    for s_ in slots:
        by_day.setdefault(s_["on_date"], []).append(s_)

    days = []
    d = first
    while d <= last:
        key = d.isoformat()
        days.append({
            "date": key,
            "dow": d.weekday(),             # 0 Monday … 6 Sunday
            "is_sunday": d.weekday() == 6,
            "holiday": hol.get(d),
            "blackout": black.get(d),
            "slots": by_day.get(key, []),
        })
        d += timedelta(days=1)

    # One row per machine, in the order the day calendar would meet them.
    order: list[str] = []
    rows: dict[str, dict] = {}
    for s_ in slots:
        name = s_["equipment_name"]
        if name not in rows:
            order.append(name)
            rows[name] = {"equipment_name": name,
                          "equipment_class": s_["equipment_class"],
                          "work_centre": s_["work_centre"],
                          "days": {}}
        rows[name]["days"].setdefault(s_["on_date"], []).append({
            "pm_slot_id": s_["pm_slot_id"],
            "plan_text": s_["plan_text"],
            "status": s_["status"],
            "is_clash": s_["is_clash"],
            "placed_by": s_["placed_by"],
            "reason": s_["reason"],
        })

    return {
        "scope": scope,
        "month": first.isoformat(),
        "first": first.isoformat(),
        "last": last.isoformat(),
        "days": days,
        "grid": [rows[n] for n in order],
        "summary": {
            "planned": sum(1 for s_ in slots if s_["status"] == "PLANNED"),
            "done": sum(1 for s_ in slots if s_["status"] == "DONE"),
            "skipped": sum(1 for s_ in slots if s_["status"] == "SKIPPED"),
            "clashes": sum(1 for s_ in slots if s_["is_clash"]),
            "by_hand": sum(1 for s_ in slots if s_["placed_by"] == "HAND"),
            "machines": len(order),
            "blackouts": len(black),
            "holidays": len(hol),
        },
    }
