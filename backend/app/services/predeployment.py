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

So a declaration here opens, updates or closes an episode there -- BUT ONLY
ITS OWN. The sheet writes rows with source 'PRE_DEPLOYMENT' and never touches
anybody else's.

THAT SEPARATION IS THE POINT, NOT A COMPROMISE. The sheet and the handover are
two different activities done by two different people at two different moments:
one is a supervisor saying what he expects to run this shift, the other is a
fitter recording what he found. They are allowed to disagree, and the
disagreement is worth more than either reading alone -- a machine declared
available at 7am that the handover has locked is a question somebody needs to
answer before it is a number on a board.

Collapsing them cost something real while this was being built: declaring
MAN-11 ready on the sheet silently closed a HOTO hold that was open on a
critical brake defect. Nobody would have seen it go.

So they are kept apart, shown side by side, and counted when they differ.
Linking them is a decision for after the mine has used both, not a default.

THE EPISODE OUTLIVES THE SHIFT, deliberately. A breakdown does not end because
A shift did: MAN-12's low RPM was on the sheet yesterday and is on it today.
So marking a machine down opens an episode that stays open until somebody says
it is fixed, and tomorrow's sheet arrives with it already filled in. That is
the whole difference between this and the spreadsheet -- you type what CHANGED
rather than everything, and what nobody changed is still true rather than
merely still typed.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import stages

# ── the words the sheet uses, and what they are in the register ─────────────
#
# The left column is what a supervisor writes. The right is what goes in
# availability_event.state, which HOTO and the fleet board already read.
SOURCE = "PRE_DEPLOYMENT"   # the sheet's own rows, and only these

# Who else writes availability, in words a supervisor would use. "hoto still
# has it" reads like a typo; "the handover still has it" reads like a fact.
WHO_SAID = {
    "HOTO": "the handover",
    "TELEMATICS": "the tracker",
    "MANUAL": "a manual hold",
    "HRMS": "the HR record",
}

# The other record's status as a NOUN, so the sentence reads. "_plain" gives
# the adjective form this sheet uses in its own messages, which produced
# "the handover still has it at a handover".
THEIR_WORD = {
    "RUNNING_BD": "breakdown",
    "LONG_BD": "long breakdown",
    "MAINTENANCE": "maintenance job",
    "LOCKED": "hold",
}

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
    if state == "LOCKED":
        # A handover has the machine. That is not one of the sheet's four
        # words, and pretending it is Ready would be a lie the sheet then
        # carries into the shift. It gets its own row state instead.
        return "LOCKED"
    if state == "RESTRICTED":
        # Works, with a limit on it. Not a breakdown and not plain ready —
        # and it USED to fall through to READY here, which made the handover
        # look like it was calling a restricted machine fit.
        return "RESTRICTED"
    return READY


# A tipper is haulage; everything else is equipment. That is the split the
# sheet's two columns make and the split its summary counts, and it comes
# from asset_type.category, which the register already fills in for all 97.
TIPPER_CATEGORY = "HAULAGE"

# Machines that are not in service do not appear. The sheet counts 27 owned
# tippers where the register holds 46, and the 19 are off-road, scrapped,
# cannibalised or in long-term maintenance -- a sheet listing them would ask
# the mine to declare a status for a machine that was sold.
# What the sheet has always listed, and what it falls back to if the setting
# is missing or has been emptied: a sheet showing nothing would be read as
# "no machines today" rather than as a broken setting.
IN_SERVICE = ("ACTIVE", "MAINTENANCE")

ALL_STAGES = ("ACTIVE", "MAINTENANCE", "STANDBY", "IDLE",
              "OFF_ROAD", "CANNIBALISED", "SCRAPPED", "DISPOSED")

IN_SERVICE_SETTING = "predeployment.in_service_stages"


def in_service(db: Session) -> tuple[str, ...]:
    """Which register stages the sheet asks about each morning.

    Migration 205 put this in platform_setting; 206 moved it onto the stage
    itself, so the mine maps one list instead of a list and a setting that
    could disagree. The name stays in_service because every caller here says
    it -- what it returns is asset_stage.on_sheet.
    """
    return stages.on_sheet(db)


# The day-staff shift. It overlaps the operating shifts rather than tiling the
# clock with them -- 09:00 to 17:30 sits inside both A and B -- so when the
# question is "which shift takes the machines now", it is not the answer.
# Named here rather than guessed at, the same way HAULAGE is.
OFFICE_SHIFT = "GENERAL"


def shift_now(db: Session) -> str | None:
    """The shift that is running at this moment, by the mine's own calendar.

    WHY THE SERVER DECIDES. The sheet opened on A every morning and on A every
    evening too, so at 22:30 a supervisor on C was filling in A's sheet unless
    he noticed. The obvious fix -- hard-code 06/14/22 in the browser -- puts a
    second copy of the shift times somewhere nobody will think to change when
    admin moves them, and shift_calendar exists precisely so they can be moved.

    Read from the calendar, so changing a shift's hours changes this with it.
    """
    rows = db.execute(text("""
        SELECT code, start_time, end_time, crosses_midnight
          FROM shift_calendar
         WHERE valid_to IS NULL OR valid_to >= CURRENT_DATE
         ORDER BY start_time
    """)).mappings().all()
    if not rows:
        return None

    now = datetime.now().time()
    running = []
    for r in rows:
        start, end = r["start_time"], r["end_time"]
        # A shift over midnight is two windows in one row: tonight's tail and
        # this morning's head. Comparing start <= now < end would make C shift
        # the only one that is never on.
        inside = (start <= now or now < end) if r["crosses_midnight"]             else (start <= now < end)
        if inside:
            running.append(r["code"])

    if not running:
        return None
    for code in running:
        if code != OFFICE_SHIFT:
            return code
    return running[0]


def sheet(db: Session, *, day: date, shift_code: str | None = None) -> dict:
    """Every machine in service, with what it was last declared to be."""
    rows = db.execute(text("""
        SELECT a.asset_id,
               a.fleet_code,
               a.nickname,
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
               (CURRENT_DATE - h.started_at::date) AS down_days,
               o.state      AS other_state,
               o.down_kind  AS other_kind,
               o.reason     AS other_reason,
               o.source     AS other_source,
               (CURRENT_DATE - o.started_at::date) AS other_days,
               tg.tags,
               a.propulsion,
               -- WHOSE MACHINE IT IS. Only meaningful for a hired one, and
               -- every hired machine in service names a party, so the column
               -- is never the thing that is missing.
               COALESCE(p.display_name, p.legal_name) AS vendor
          FROM asset a
          JOIN asset_type t ON t.asset_type_id = a.asset_type_id
          -- WHAT THIS SHEET ITSELF HAS DECLARED. Scoped to its own source:
          -- a machine with no pre-deployment row open is Ready as far as the
          -- sheet is concerned, whatever anybody else has recorded. That is
          -- why the sheet needs no row per machine per day to exist.
          LEFT JOIN LATERAL (
                SELECT e.state, e.down_kind, e.reason, e.remarks,
                       e.started_at, e.declared_for, e.recorded_by
                  FROM availability_event e
                 WHERE e.asset_id = a.asset_id
                   AND e.ended_at IS NULL
                   AND e.source = :mine
                   AND e.state <> 'AVAILABLE'
                 ORDER BY e.started_at DESC
                 LIMIT 1
          ) h ON TRUE
          -- WHAT ANYBODY ELSE SAYS -- the handover, telematics, whatever
          -- comes later. Read, never written, never allowed to decide what
          -- this sheet shows.
          --
          -- AVAILABLE ROWS ARE INCLUDED HERE ON PURPOSE. Excluding them made
          -- "the handover says this machine is fit" indistinguishable from
          -- "the handover has never mentioned it", and those are different
          -- facts: only the first can disagree with anything. HOTO writes
          -- AVAILABLE explicitly when a machine is handed over clean.
          LEFT JOIN LATERAL (
                SELECT e.state, e.down_kind, e.reason, e.source,
                       e.started_at
                  FROM availability_event e
                 WHERE e.asset_id = a.asset_id
                   AND e.ended_at IS NULL
                   AND e.source <> :mine
                 ORDER BY e.started_at DESC
                 LIMIT 1
          ) o ON TRUE
          -- WHAT THE MINE CALLS THIS MACHINE. The same labels the Equipment
          -- Registry applies (migration 157), read here rather than kept in
          -- step: a label added in Manage labels appears on this sheet the
          -- next time it loads, with no change to this file.
          --
          -- RETIRED LABELS ARE LEFT OUT. is_active FALSE means the mine has
          -- stopped using a label but did not strip it from the machines
          -- carrying it, which is the whole reason it retires rather than
          -- deletes. Counting those would resurrect a vocabulary the mine
          -- deliberately put down.
          LEFT JOIN (
                SELECT l.asset_id,
                       json_agg(json_build_object(
                           'code', g.code, 'label', g.label, 'tone', g.tone)
                           ORDER BY g.label) AS tags
                  FROM asset_tag_link l
                  JOIN asset_tag g ON g.asset_tag_id = l.asset_tag_id
                 WHERE g.is_active
                 GROUP BY l.asset_id
          ) tg ON tg.asset_id = a.asset_id
          LEFT JOIN party p ON p.party_id = a.owner_party_id
         WHERE a.status = ANY(:live)
         ORDER BY (t.category = :tipper) DESC, a.fleet_code
    """), {"tipper": TIPPER_CATEGORY, "live": list(in_service(db)),
           "mine": SOURCE}).mappings().all()

    machines = []
    for r in rows:
        said = _declaration_of(r["state"], r["down_kind"])
        # The sheet says it works; somebody else has a hold open on it, or the
        # reverse. Neither overrules the other -- the disagreement is itself
        # the finding, and it is counted rather than resolved.
        elsewhere = (_declaration_of(r["other_state"], r["other_kind"])
                     if r["other_state"] else None)
        machines.append({
            "asset_id": r["asset_id"],
            "fleet_code": r["fleet_code"],
            # What the mine calls it day to day, e.g. EX-370-5 (EXCAVATOR)
            # for EX-5. Shown beside the code; nothing is counted by it.
            "nickname": r["nickname"],
            "asset_ref": r["asset_ref"],
            "type_name": r["type_name"],
            "category": r["category"],
            "is_tipper": bool(r["is_tipper"]),
            "hired": r["ownership"] == "HIRED",
            # [] not null when a machine wears none. The screen groups these
            # under "Unlabelled" rather than dropping them, which is not a
            # nicety: 23 of the 78 machines in service carry no label at all,
            # and a table that quietly omitted a third of the fleet would not
            # add up to the counts in the boxes above it.
            "labels": list(r["tags"] or []),
            "ev": r["propulsion"] == "EV",
            # Named only when it is somebody else's machine. On an owned one
            # the party is us, and printing our own name in a Vendor column
            # on fifty-five rows is noise.
            "vendor": (r["vendor"] if r["ownership"] == "HIRED" else None),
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
            # What the handover -- or anything else -- says. Kept apart on
            # purpose, shown beside, never merged.
            "elsewhere": elsewhere,
            "elsewhere_reason": r["other_reason"] or "",
            "elsewhere_source": r["other_source"],
            "elsewhere_days": (int(r["other_days"])
                               if r["other_days"] is not None else None),
            # A DISAGREEMENT NEEDS TWO CLAIMS. Silence is not a claim: a
            # machine this sheet calls broken that the handover has never
            # mentioned is not a contradiction, and counting it as one buried
            # the four real ones among a dozen of those.
            #
            # RESTRICTED counts as working, the same way the fleet board
            # treats it: a limit on how a machine may be used is not a reason
            # it cannot run.
            "disagrees": (elsewhere is not None
                          and (said in (READY, "RESTRICTED"))
                              != (elsewhere in (READY, "RESTRICTED"))),
        })

    return {
        "day": day.isoformat(),
        # ASKED FOR NOTHING IN PARTICULAR MEANS "THE SHIFT ON NOW". The screen
        # sends no shift on its first load and takes back whichever one the
        # calendar says is running, so the sheet opens on C at half past ten
        # at night instead of on A, as it did.
        "shift": shift_code or shift_now(db),
        "machines": machines,
        "summary": _summary(machines),
        # The same machines counted by what they ARE rather than by who owns
        # them: 28 of 30 tippers, 8 of 9 excavators. The owned/hired split
        # answers a commercial question; this one answers the morning's.
        "classes": _by_class(machines),
        # The same machines counted by what the mine CALLS them -- new, old,
        # carrying an eddy pump. Availability by label is the one reading this
        # screen could never give: "New 89%, Old 61%" is a replacement case,
        # and until now it needed a spreadsheet to make.
        "labels": _by_label(machines),
        # Labels the mine has defined but put on nobody. Named in a footer
        # rather than shown as rows of zero: a table of empty rows reads as a
        # broken table, and a sentence reads as an invitation.
        "unused_labels": _unused_labels(db, machines),
        # The number worth a look every morning: how many machines the sheet
        # and the handover describe differently.
        "disagreements": sum(1 for m in machines if m["disagrees"]),
        # WHAT IS NOT HERE, AND WHY. 19 of 98 machines are missing from this
        # sheet and the sheet has never said so. A supervisor who knows the
        # mine has 44 tippers and counts 33 has to go and find out where the
        # other eleven went; said here, that is a sentence instead of an
        # afternoon.
        "excluded": _excluded(db),
    }


def _excluded(db: Session) -> dict:
    """The machines the sheet leaves out, grouped by the stage that left them.

    Read from the register rather than inferred from what the sheet query
    dropped, so it stays right if the setting changes under it.
    """
    live = in_service(db)
    words = stages.labels(db)
    rows = db.execute(text("""
        SELECT a.status, a.fleet_code, a.nickname, t.name AS type_name
          FROM asset a
          LEFT JOIN asset_type t ON t.asset_type_id = a.asset_type_id
         WHERE a.status <> ALL(:live)
         ORDER BY a.status, a.fleet_code
    """), {"live": list(live)}).mappings().all()

    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(r["status"], []).append({
            "fleet_code": r["fleet_code"], "nickname": r["nickname"],
            "type_name": r["type_name"]})
    return {
        "total": len(rows),
        "stages": [{"code": code,
                    "label": words.get(code) or STAGE_WORDS.get(code, code.title()),
                    "machines": len(items), "items": items}
                   for code, items in sorted(
                       groups.items(), key=lambda kv: -len(kv[1]))],
    }


# The register's words as the mine says them, so a footer reads as a sentence
# rather than as database constants shouted at somebody.
STAGE_WORDS = {
    "ACTIVE": "working", "MAINTENANCE": "in the workshop",
    "STANDBY": "on standby", "IDLE": "idle", "OFF_ROAD": "off road",
    "CANNIBALISED": "cannibalised", "SCRAPPED": "scrapped",
    "DISPOSED": "disposed of",
}


UNLABELLED = "__none__"


def _by_label(machines: list[dict]) -> list[dict]:
    """One row per label the mine actually uses, plus the machines wearing none.

    THESE ROWS DO NOT ADD UP TO THE FLEET, AND THAT IS CORRECT. A machine may
    carry several labels at once -- an excavator can be New AND fitted with an
    Eddy pump, both true -- so it is counted under each. One machine does this
    today; the moment somebody tags in earnest there will be dozens.

    The screen states the overlap rather than hiding it, and the total row
    counts DISTINCT machines instead of summing the column above it. Summing
    it would print a fleet of 79 out of 78 and cost the table its credibility
    on the first morning somebody checked.

    Ordered by what is broken, the same way _by_class is: a label with nothing
    wrong under it is the one nobody needs to look at.
    """
    seen: dict[str, dict] = {}

    def box(key: str, label: str, tone: str) -> dict:
        return seen.setdefault(key, {
            "code": key, "label": label, "tone": tone,
            "total": 0, "running": 0, "down": 0, "long_down": 0, "hired": 0,
        })

    for m in machines:
        worn = m.get("labels") or []
        boxes = ([box(t["code"], t["label"], t.get("tone") or "slate")
                  for t in worn]
                 if worn else [box(UNLABELLED, "Unlabelled", "slate")])
        for b in boxes:
            b["total"] += 1
            b["hired"] += 1 if m["hired"] else 0
            if m["declaration"] in (RUNNING_BD, LONG_BD, MAINTENANCE):
                b["down"] += 1
                if m["declaration"] == LONG_BD:
                    b["long_down"] += 1
            else:
                b["running"] += 1

    rows = sorted(seen.values(),
                  key=lambda b: (b["code"] == UNLABELLED,      # always last
                                 -b["long_down"], -b["down"], -b["total"],
                                 b["label"]))

    # The total, counted the only way that is true: distinct machines.
    down = [m for m in machines
            if m["declaration"] in (RUNNING_BD, LONG_BD, MAINTENANCE)]
    rows.append({
        "code": "__total__", "label": "Total (distinct machines)",
        "tone": "navy",
        "total": len(machines),
        "running": len(machines) - len(down),
        "down": len(down),
        "long_down": len([m for m in machines
                          if m["declaration"] == LONG_BD]),
        "hired": len([m for m in machines if m["hired"]]),
        # How many machines are counted on more than one row above. Zero
        # most days; when it is not, it is the explanation for why the
        # column does not add up, sitting next to the column.
        "double_counted": len([m for m in machines
                               if len(m.get("labels") or []) > 1]),
    })
    return rows


def _unused_labels(db: Session, machines: list[dict]) -> list[str]:
    """Active labels that no machine ON THIS SHEET is wearing.

    Not "worn by nobody in the database". A label may sit on machines that are
    all retired, and from this screen's point of view that is the same as
    unused -- the sheet only ever shows what is in service.
    """
    worn = {t["code"] for m in machines for t in (m.get("labels") or [])}
    rows = db.execute(text(
        "SELECT code, label FROM asset_tag WHERE is_active ORDER BY label"
    )).mappings().all()
    return [r["label"] for r in rows if r["code"] not in worn]


def _by_class(machines: list[dict]) -> list[dict]:
    """One card per equipment class, worst-affected first.

    "Tippers and machines" is the shape of the mine's paper and the shape of
    the two tables, and it is the right shape for filling the sheet in. It is
    the wrong shape for reading it: thirty-four "machines" covering excavators,
    dozers, drills, graders and a water tanker tells a planner nothing, and one
    excavator down out of nine matters more than one tipper down out of forty.

    Ordered by what is broken rather than alphabetically, because a class with
    nothing wrong with it is the one nobody needs to look at.
    """
    seen: dict[str, dict] = {}
    for m in machines:
        name = m["type_name"] or "Unclassified"
        box = seen.setdefault(name, {
            "name": name, "is_tipper": m["is_tipper"],
            "total": 0, "running": 0, "down": 0, "long_down": 0, "hired": 0,
        })
        box["total"] += 1
        box["hired"] += 1 if m["hired"] else 0
        if m["declaration"] in (RUNNING_BD, LONG_BD, MAINTENANCE):
            box["down"] += 1
            if m["declaration"] == LONG_BD:
                box["long_down"] += 1
        else:
            box["running"] += 1

    return sorted(seen.values(),
                  key=lambda b: (-b["long_down"], -b["down"], -b["total"],
                                 b["name"]))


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


class HeldElsewhere(Exception):
    """Another record already holds this machine's only open window.

    Only possible while migration 161 is outstanding. Until it is applied the
    database allows one open availability row per machine FULL STOP, so the
    sheet cannot open its own beside a handover's -- see the migration for why
    that rule is the one that gives way rather than this feature.

    Caught rather than left to surface as a 500 because the branch carrying
    this code can reach production before the migration does, and a stack
    trace on the Record button tells a supervisor nothing he can act on.
    """


def declare(db: Session, *, asset_id: int, declaration: str, reason: str,
            day: date, who: str, shift_instance_id: int | None = None,
            started_at: datetime | None = None) -> dict:
    """Record what a machine is, and say plainly what changed.

    `started_at` is when the machine actually went down, which is not when
    somebody got to the sheet. A tipper that stopped at 06:30 and is recorded
    at 11:00 was stamped 11:00 until December 2026, so "Down for" lost those
    four and a half hours on every breakdown the mine has ever recorded.
    """
    if declaration not in DECLARATIONS:
        raise ValueError(f"not one of the sheet's words: {declaration}")

    state, down_kind = DECLARATIONS[declaration]

    # ONLY THIS SHEET'S OWN ROWS. Without the source filter, declaring a
    # machine ready here closed whatever hold happened to be open on it --
    # including a handover's, on a machine with a live critical brake defect,
    # with no trace that it had gone. The sheet is not entitled to release
    # somebody else's hold, and a supervisor marking his shift's paper has
    # not asked to.
    was = db.execute(text("""
        SELECT availability_event_id, state, down_kind, reason
          FROM availability_event
         WHERE asset_id = :a AND ended_at IS NULL AND state <> 'AVAILABLE'
           AND source = :mine
         ORDER BY started_at DESC LIMIT 1
    """), {"a": asset_id, "mine": SOURCE}).mappings().first()

    # What anybody ELSE has open on this machine. Not touched, not overruled —
    # but a supervisor who has just declared a machine ready should be told
    # that the workshop still holds it, at the moment he says so rather than
    # when the machine fails to turn up.
    #
    # AVAILABLE ROWS ARE READ HERE TOO, the same way the sheet reads them:
    # "the handover says it is fit" and "the handover has never mentioned it"
    # are different facts, and only the first can contradict a breakdown
    # declared here. Without them, marking a machine broken that the fitter
    # had just handed over clean passed without a word.
    other = db.execute(text("""
        SELECT state, down_kind, source, reason
          FROM availability_event
         WHERE asset_id = :a AND ended_at IS NULL
           AND source <> :mine
         ORDER BY started_at DESC LIMIT 1
    """), {"a": asset_id, "mine": SOURCE}).mappings().first()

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
    if machine["status"] not in in_service(db):
        raise NotInService(
            f"{name} is {str(machine['status']).lower().replace('_', ' ')} in "
            f"the register, so it is not on this sheet. If it is still a "
            f"machine the mine runs, change its status in the register first.")

    # DO THE TWO RECORDS NOW DISAGREE? By the sheet's own rule, which is the
    # one the row warning and the "Differs from handover" filter already use:
    # a disagreement is one record saying the machine can work while the other
    # says it cannot. RESTRICTED counts as working, the way the fleet board
    # treats it.
    #
    # `clash` used to be `bool(other)` and only on the two Ready branches, so
    # declaring a breakdown came back in the same green as a clean save even
    # when the handover had just passed the machine fit — and a supervisor who
    # had typed the opposite of what the fitter found was told nothing.
    theirs = (_declaration_of(other["state"], other["down_kind"])
              if other else None)
    they_work = theirs in (None, READY, "RESTRICTED")
    clash = theirs is not None and they_work != (declaration == READY)

    def with_caveat(said: str) -> str:
        if not clash or not other:
            return said
        who = WHO_SAID.get(other["source"] or "",
                           (other["source"] or "another record").lower())
        if they_work:
            return f"{said} Note that {who} has it as fit."
        word = THEIR_WORD.get(theirs, "hold")
        return (f"{said} Note that {who} still has an open {word} on it"
                + (f" — {other['reason']}." if other["reason"] else "."))

    if declaration == READY:
        if not was:
            return {"changed": False,
                    "clash": clash,
                    "message": with_caveat(
                        f"This sheet already had {name} ready.")}
        db.execute(text("""
            UPDATE availability_event
               SET ended_at = now(), released_by = :who
             WHERE availability_event_id = :id
        """), {"id": was["availability_event_id"], "who": who})
        back = _declaration_of(was["state"], was["down_kind"])
        return {"changed": True,
                "clash": clash,
                "message": with_caveat(
                    f"{name} is back in service, off {_plain(back)}.")}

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
                "clash": clash,
                "message": with_caveat(
                    f"{name} is still {_plain(declaration)}.")}

    if was:
        db.execute(text("""
            UPDATE availability_event SET ended_at = now(), released_by = :who
             WHERE availability_event_id = :id
        """), {"id": was["availability_event_id"], "who": who})

    try:
        db.execute(text("""
            INSERT INTO availability_event
                   (asset_id, state, down_kind, reason, started_at, declared_for,
                    shift_instance_id, source, recorded_by)
            VALUES (:a, :s, :k, :r, coalesce(:at, now()), :d, :si, :mine, :who)
        """), {"a": asset_id, "s": state, "k": down_kind, "r": reason or None,
               "at": started_at, "d": day, "si": shift_instance_id,
               "who": who, "mine": SOURCE})
    except IntegrityError as why:
        # The pre-161 index: one open window per machine, whoever wrote it.
        # Anything else is a real fault and goes on up untouched.
        if "one_open_per_asset" not in str(getattr(why, "orig", why)):
            raise
        holder = (WHO_SAID.get(other["source"] or "",
                               (other["source"] or "another record").lower())
                  if other else "another record")
        raise HeldElsewhere(
            f"{name} could not be recorded: {holder} has an open window on it, "
            f"and this database still allows only one record to hold a machine "
            f"at a time. Whoever runs the deployments needs to apply migration "
            f"161 — until then this machine can only be declared from the "
            f"record that holds it.") from why

    if was:
        before = _declaration_of(was["state"], was["down_kind"])
        return {"changed": True,
                "clash": clash,
                "message": with_caveat(f"{name} moved from {_plain(before)} "
                                       f"to {_plain(declaration)}.")}
    return {"changed": True,
            "clash": clash,
            "message": with_caveat(f"{name} is now {_plain(declaration)}.")}


def declare_many(db: Session, *, asset_ids: list[int], declaration: str,
                 reason: str, day: date, who: str,
                 shift_instance_id: int | None = None,
                 started_at: datetime | None = None) -> dict:
    """Say the same thing about several machines in one go.

    WHY THIS IS NOT A LOOP IN THE BROWSER. Forty machines declared one request
    at a time is forty chances for the fifth to fail while the sheet reloads
    around it, and no way afterwards to say which ones landed. Here the whole
    set is one transaction and one account: what changed, what was already so,
    and what could not be recorded and why.

    A MACHINE THAT CANNOT BE RECORDED IS NAMED, NOT DROPPED. One request for
    one machine can afford to fail with a 409 and let the user read it. A
    request for forty cannot -- if the one the register has scrapped simply
    vanished from the result, nobody would ever learn that their declaration
    went nowhere. That is exactly how BD-65-1 was marked a long breakdown that
    did not appear on any sheet afterwards.

    AND A DISAGREEMENT SURVIVES THE BATCH. Marking thirty machines ready in
    one go is precisely when a hold the workshop still has open gets missed,
    so each one is carried back by name rather than summed into a count.
    """
    done: list[int] = []
    same: list[int] = []
    skipped: list[dict] = []
    clashes: list[str] = []

    for asset_id in asset_ids:
        try:
            # ONE SAVEPOINT PER MACHINE. NotInService and LookupError are
            # raised before anything is written, but HeldElsewhere comes from
            # a constraint the database rejected -- which aborts the whole
            # transaction unless it is bounded. Without the savepoint one
            # machine the handover holds would take the other thirty-nine
            # down with it, after they had all appeared to save.
            with db.begin_nested():
                # One moment for the whole batch: the four machines a
                # failed conveyor stopped all stopped together, and typing
                # the time four times is how they end up four minutes apart.
                out = declare(db, asset_id=asset_id, declaration=declaration,
                              reason=reason, day=day, who=who,
                              shift_instance_id=shift_instance_id,
                              started_at=started_at)
        except (NotInService, LookupError, HeldElsewhere) as why:
            skipped.append({"asset_id": asset_id, "why": str(why)})
            continue
        (done if out["changed"] else same).append(asset_id)
        if out.get("clash"):
            clashes.append(out["message"])

    word = _plain(declaration)
    said = []
    if done:
        said.append(f"{len(done)} machine{'' if len(done) == 1 else 's'} "
                    f"set to {word}")
    if same:
        said.append(f"{len(same)} already {word}")
    message = (", ".join(said) + ".") if said else "Nothing was changed."

    if skipped:
        message += (f" {len(skipped)} could not be recorded — "
                    + " ".join(s["why"] for s in skipped[:3])
                    + (f" (and {len(skipped) - 3} more)" if len(skipped) > 3
                       else ""))
    if clashes:
        message += (f" {len(clashes)} "
                    f"{'is' if len(clashes) == 1 else 'are'} described "
                    f"differently by another record: "
                    + " ".join(clashes[:3])
                    + (f" (and {len(clashes) - 3} more)" if len(clashes) > 3
                       else ""))

    return {"changed": len(done), "unchanged": len(same),
            "done": done, "skipped": skipped,
            # The sheet's Alert turns amber on this, so it has to mean "look
            # at this", not merely "something was saved".
            "clash": bool(clashes or skipped),
            "message": message}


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

    ws.merge_cells("A1:F1")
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
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=6)
        cell = ws.cell(row=row, column=1, value=label)
        cell.font = head
        cell.fill = band
        cell.alignment = mid
        row += 1
        # LABEL GOES LAST, NOT WHERE IT READS BEST. The five columns before
        # it are the mine's own sheet, in the mine's own order, and people
        # have read it that way long enough that moving one would make them
        # check this file against the old one. Appending costs them nothing.
        for i, h in enumerate(("Machine", "Type", "Status", "Reason",
                               "Down for", "Label"), start=1):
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
                 f"{days} days" if days else "",
                 ", ".join(t["label"] for t in (m.get("labels") or []))]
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

    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=6)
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

    # ── BY LABEL ───────────────────────────────────────────────────────
    # Here because somebody who filters the screen to Old and then presses
    # Excel should get a file that answers the question they were asking. A
    # file that cannot be read the same way as the screen it came from is how
    # two versions of a number start circulating.
    rows_l = data.get("labels") or []
    if len(rows_l) > 1:                       # the total row alone is not a table
        row += 1
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=6)
        c = ws.cell(row=row, column=1, value="BY LABEL")
        c.font = head; c.fill = band; c.alignment = mid
        row += 1
        for i, h in enumerate(("Label", "Total", "Running", "B/D",
                               "Long B/D", "Available"), start=1):
            cell = ws.cell(row=row, column=i, value=h)
            cell.font = head; cell.border = box
        row += 1
        for r_ in rows_l:
            pct = (round(100 * r_["running"] / r_["total"]) / 100
                   if r_["total"] else None)
            vals = (r_["label"], r_["total"], r_["running"], r_["down"],
                    r_["long_down"], pct)
            for i, v in enumerate(vals, start=1):
                cell = ws.cell(row=row, column=i, value=v)
                cell.border = box
                if i == 6 and v is not None:
                    cell.number_format = "0%"
                if r_["code"] == "__total__":
                    cell.font = head
            row += 1
        # THE OVERLAP, SAID IN THE FILE TOO. Without this line the column
        # above visibly fails to add up and the reader has no way to learn
        # why -- which is worse in a spreadsheet than on screen, because a
        # spreadsheet invites them to sum it.
        over = next((r_.get("double_counted") or 0 for r_ in rows_l
                     if r_["code"] == "__total__"), 0)
        if over:
            ws.cell(row=row, column=1,
                    value=(f"{over} machine{'s' if over > 1 else ''} "
                           f"{'carry' if over > 1 else 'carries'} more than one "
                           "label and is counted on each row, so the rows above "
                           "total more than the fleet."
                           if over == 1 else
                           f"{over} machines carry more than one label and are "
                           "counted on each row, so the rows above total more "
                           "than the fleet."))
            row += 1
        if data.get("unused_labels"):
            ws.cell(row=row, column=1,
                    value="Defined but on no machine in service: "
                          + ", ".join(data["unused_labels"]))
            row += 1

    for col, w in zip("ABCDEF", (30, 24, 16, 42, 12, 22)):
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
