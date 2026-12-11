"""The Equipment Availability board.

The same machines the pre-deployment sheet declares, read as a management
question instead of a filling-in question: how much of the fleet can work this
shift, what is stopping the rest, and which of it is not coming back soon.

IT COUNTS NOTHING OF ITS OWN. Every figure comes from predeployment.sheet(),
because the mine already has two numbers for availability -- the sheet and the
Excel typed from it -- and a third produced by a different query would be the
one nobody could reconcile. This module arranges and ranks; it does not count.

WHAT IT DELIBERATELY DOES DIFFERENTLY FROM THE REFERENCE DASHBOARD:

  * A hired machine can be broken. The reference totals availability as
    "owned ready + every hired machine", with the hired ones hard-coded as
    running. On the day it was written that happened to be true; today two of
    the ten hired machines are down, so that formula would publish a fleet
    availability several points too high and never say so.

  * A long breakdown is its own number, not part of a breakdown count. One is
    a machine that may run tomorrow, the other is a hole in next week's plan.

  * A declaration carried over from a previous day is not the same as one made
    this morning. The board says how much of what it is showing nobody has
    looked at yet, because an availability figure resting on yesterday's
    answers should be read with that in mind.
"""

from __future__ import annotations

import re
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services import predeployment
from app.services.predeployment import LONG_BD, MAINTENANCE, READY, RUNNING_BD

DOWN = (RUNNING_BD, LONG_BD, MAINTENANCE)


def board(db: Session, *, day: date, shift_code: str | None = None) -> dict:
    """Everything the screen draws, counted once."""
    s = predeployment.sheet(db, day=day, shift_code=shift_code)
    ms = s["machines"]
    return {
        **s,
        "kpis": _kpis(ms),
        "groups": _groups(ms),
        "causes": _causes(ms),
        "systems": _systems(ms),
        "history": _history(db),
    }


def _pct(part: int, whole: int) -> float | None:
    """A percentage, or nothing at all when there is nothing to divide by.

    Returning 0 for an empty group would read as "none of them are working",
    which is the opposite of the truth that there are none.
    """
    return round(100 * part / whole, 1) if whole else None


def _kpis(ms: list[dict]) -> dict:
    owned = [m for m in ms if not m["hired"]]
    hired = [m for m in ms if m["hired"]]
    ready = [m for m in ms if m["declaration"] not in DOWN]
    down = [m for m in ms if m["declaration"] in DOWN]
    return {
        "total": len(ms),
        "owned": len(owned),
        "hired": len(hired),

        "ready": len(ready),
        # The headline. Counted over the WHOLE fleet with hired breakdowns
        # included -- see the module docstring for why that is not a detail.
        "availability": _pct(len(ready), len(ms)),

        "down": len(down),
        "down_share": _pct(len(down), len(ms)),
        # Split because they are different problems with different owners:
        # ours to fix, or theirs to replace.
        "owned_down": len([m for m in owned if m["declaration"] in DOWN]),
        "owned_availability": _pct(
            len([m for m in owned if m["declaration"] not in DOWN]), len(owned)),
        "hired_down": len([m for m in hired if m["declaration"] in DOWN]),
        "hired_availability": _pct(
            len([m for m in hired if m["declaration"] not in DOWN]), len(hired)),

        # The planning number. Not folded into `down`: a machine out for a
        # month is not the same problem as one waiting on a fitter.
        "long_down": len([m for m in ms if m["declaration"] == LONG_BD]),
        "maintenance": len([m for m in ms if m["declaration"] == MAINTENANCE]),

        # How much of the above is yesterday's answer. An availability figure
        # standing on unconfirmed declarations is worth knowing about.
        "carried_over": len([m for m in ms if m["carried_over"]]),
        "confirmed_today": len([m for m in ms if not m["carried_over"]]),

        "ev": len([m for m in ms if m.get("ev")]),
        # Counted here only so the screen never has to decide what a
        # disagreement is; the sheet already decided.
        "disagreements": len([m for m in ms if m["disagrees"]]),
    }


# Excavators are pulled out of "Equipment" and shown on their own, owned
# beside hired. They are the second fleet this mine plans around -- fifteen
# machines, the largest group after the tippers -- and folded into Equipment
# they were a third of a box whose availability moved for reasons nobody could
# see. Matched on the type's own name rather than a category, because
# `asset_type.category` does not distinguish them; a prefix, so a later
# "Excavator (Long Boom)" joins its own band instead of silently becoming
# Equipment again.
#
# This split is THIS SCREEN'S, not the mine's. The Pre-deployment sheet and
# the Excel it prints still close with the four boxes the mine's paper has
# always had, so nothing anybody signs changes shape. That is why the counting
# happens here, from the machines, instead of in predeployment.sheet().
_EXCAVATOR = "excavator"


def _band(m: dict) -> str:
    """Which of the three fleets a machine belongs to. One each, no overlap."""
    if m["is_tipper"]:
        return "Tipper"
    if (m.get("type_name") or "").strip().lower().startswith(_EXCAVATOR):
        return "Excavator"
    return "Equipment"


# Tipper, then excavator, then everything else; owned beside hired within each,
# so the question the pairing exists to answer -- is our own fleet doing worse
# than the one we are paying for? -- is read across, not hunted for.
_ORDER = [("Owned", "Tipper"), ("Hired", "Tipper"),
          ("Owned", "Excavator"), ("Hired", "Excavator"),
          ("Owned", "Equipment"), ("Hired", "Equipment")]


def _groups(ms: list[dict]) -> list[dict]:
    """The six boxes this screen closes with, each as a ratio.

    Counted from the machines, so the bands always partition the fleet exactly
    -- a band that is somebody's leftover cannot drift out of step with the
    headline the way two independent counts can.
    """
    out = []
    for owner, kind in _ORDER:
        hired = owner == "Hired"
        band = [m for m in ms if m["hired"] == hired and _band(m) == kind]
        # A band with nothing in it is left out rather than drawn as 0 of 0.
        # An empty ring reads as a fault, and this mine hires no graders.
        if not band:
            continue
        running = [m for m in band if m["declaration"] not in DOWN]
        out.append({
            "key": f"{owner} {kind}",
            "owner": owner, "kind": kind,
            "total": len(band), "running": len(running),
            "down": len(band) - len(running),
            "long_down": len([m for m in band if m["declaration"] == LONG_BD]),
            "availability": _pct(len(running), len(band)),
        })
    return out


# A reason is often several faults in one sentence -- "Low RPM, PTM, AC system
# spares, steering pump" is four things wrong with one tipper. Counting the
# sentence would make every compound reason unique and the ranking useless, so
# it is split first. Commas, slashes, semicolons and ampersands all separate.
_SPLIT = re.compile(r"\s*[,;/&]+\s*|\s+and\s+", re.I)
# Noise that is not a fault: leading articles and the word "problem" on its
# own carry no information and would otherwise rank first.
_STRIP = re.compile(r"^(the|a|an)\s+|\s+(problem|issue|defect|fault)s?$", re.I)


def _causes(ms: list[dict], top: int = 10) -> list[dict]:
    """What is actually stopping the fleet, commonest first.

    The mine's sheet has carried a free-text reason against every breakdown
    for as long as it has existed, and nothing has ever read them back. Six
    tippers down on Low RPM is one fault repeated six times, not six
    breakdowns -- and that is a maintenance decision rather than a morning's
    bad luck.

    Free text, so this groups by what people wrote, lower-cased and with
    separators split. It will not catch "low rpm" against "RPM low"; it does
    not pretend to. It surfaces the obvious repeats, which is the whole of
    what nobody currently sees.
    """
    seen: dict[str, dict] = {}
    for m in ms:
        if m["declaration"] not in DOWN:
            continue
        for raw in _SPLIT.split(m["reason"] or ""):
            fault = _STRIP.sub("", raw.strip()).strip().lower()
            if len(fault) < 3:
                continue
            box = seen.setdefault(fault, {
                "fault": fault, "count": 0, "machines": [], "long_down": 0,
            })
            box["count"] += 1
            box["machines"].append(m["fleet_code"])
            if m["declaration"] == LONG_BD:
                box["long_down"] += 1

    rows = sorted(seen.values(),
                  key=lambda b: (-b["count"], -b["long_down"], b["fault"]))
    return rows[:top]


# WHICH SYSTEM IS AT FAULT, above the words people happened to use. The raw
# reasons fragment: one tipper's "AC problem" and another's "AC blower, AC
# compressor" are three rows in the ranking and one conversation with the
# workshop. Matched on keywords in the order below -- first hit wins, so the
# more specific terms are listed before the general ones.
#
# THE LIST IS THE MINE'S VOCABULARY, READ OFF ITS OWN SHEETS. It is not a
# taxonomy anybody should maintain by hand forever; when a fault stops
# landing in "Other" by accident it is time to add it, and when "Other" grows
# past the named ones this list has fallen behind the fleet.
_SYSTEMS: list[tuple[str, tuple[str, ...]]] = [
    ("Engine / power",     ("low rpm", "rpm", "engine", "turbo", "injector",
                            "fuel pump", "compress")),
    ("Transmission",       ("transmission", "gear", "clutch", "torque",
                            "release bearing", "propeller")),
    ("Hydraulics",         ("hydraulic", "hyd ", "hyd,", "boom", "bucket",
                            "cylinder", "ram")),
    ("Air conditioning",   ("ac ", "a/c", "air cond", "blower", "compressor reqd")),
    ("Electrical",         ("wiring", "electric", "alternator", "battery",
                            "starter", "starting", "self")),
    ("Undercarriage / tyres", ("under carriage", "undercarriage", "tyre",
                               "tire", "track", "idler", "sprocket")),
    ("Brakes / steering",  ("brake", "steering")),
    ("Air system",         ("air pressure", "air leak", "air line")),
    ("Body / structure",   ("bracket", "bolt", "chassis", "body", "cabin",
                            "broken")),
    ("Oil / leakage",      ("oil leak", "leakage", "seal")),
]


def _system_of(fault: str) -> str:
    low = f" {fault.lower()} "
    for name, keys in _SYSTEMS:
        if any(k in low for k in keys):
            return name
    return "Other"


def _systems(ms: list[dict]) -> list[dict]:
    """The same breakdowns grouped by the system at fault.

    Counted per MACHINE, not per phrase: a tipper with four things wrong with
    its air conditioning is one air-conditioning problem, and counting it four
    times would make the chart argue for a decision nobody should take.
    """
    seen: dict[str, dict] = {}
    for m in ms:
        if m["declaration"] not in DOWN:
            continue
        hit = {_system_of(f) for f in _SPLIT.split(m["reason"] or "")
               if len(f.strip()) >= 3} or {"Other"}
        for name in hit:
            box = seen.setdefault(name, {
                "system": name, "machines": [], "count": 0, "long_down": 0,
            })
            box["count"] += 1
            box["machines"].append(m["fleet_code"])
            if m["declaration"] == LONG_BD:
                box["long_down"] += 1
    return sorted(seen.values(),
                  key=lambda b: (-b["count"], -b["long_down"], b["system"]))


def _history(db: Session) -> dict:
    """How far back this board can honestly be read.

    THE SCREEN NEEDS THIS, NOT JUST THE DEVELOPER. The declarations began on
    10 December 2026; a trend drawn over one day is a dot, and a dot presented
    as a trend is worse than no chart. The screen says how many days it has
    rather than drawing a line through one of them.
    """
    r = db.execute(text("""
        SELECT count(DISTINCT declared_for) AS days,
               min(declared_for) AS first,
               max(declared_for) AS last
          FROM availability_event
         WHERE source = :src AND declared_for IS NOT NULL
    """), {"src": predeployment.SOURCE}).mappings().first()
    return {
        "days": int(r["days"] or 0),
        "first": r["first"].isoformat() if r["first"] else None,
        "last": r["last"].isoformat() if r["last"] else None,
    }
