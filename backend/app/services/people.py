"""Employee ids, turned into the names people recognise.

The platform stores who did something as the id the intranet authenticates —
"3101" — because that is the only identifier guaranteed to be stable and unique.
An audit trail written in employee numbers is technically complete and
practically unreadable: nobody reviewing a register recognises the person who
changed it, so nobody checks.

Names live in the MySQL employee master, which is a read-only source shared with
every other application on the box and already close to its connection ceiling.
So lookups are batched and cached, and a failure falls back to the id rather
than failing the screen — a trail showing "3101" is worse than one showing the
name, but far better than no trail.
"""
from __future__ import annotations

import logging
import time

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

EMP_TBL = "sap_employee_details"
_TTL = 300.0                       # names change rarely; five minutes is plenty
_cache: dict[str, tuple[str, float]] = {}


def names_for(db: Session, emp_ids: list[str]) -> dict[str, str]:
    """Map employee ids to names, for the ones that can be found."""
    wanted = {e for e in emp_ids if e and e.strip()}
    if not wanted:
        return {}

    now = time.monotonic()
    out = {e: v for e, (v, at) in _cache.items() if e in wanted and now - at < _TTL}
    missing = sorted(wanted - out.keys())
    if not missing:
        return out

    try:
        stmt = text(f"SELECT EMPID, EMPNAME FROM {EMP_TBL} WHERE EMPID IN :ids").bindparams(
            bindparam("ids", expanding=True))
        for row in db.execute(stmt, {"ids": missing}).mappings():
            name = (row["EMPNAME"] or "").strip()
            if name:
                out[row["EMPID"]] = name
                _cache[row["EMPID"]] = (name, now)
    except Exception:                       # noqa: BLE001 — the id still works
        logger.warning("Could not read employee names; falling back to ids", exc_info=True)

    return out


# ── department and designation ───────────────────────────────────────────────
# THE SAME TABLE names_for READS, deliberately. The workforce and usage routers
# take these two columns from sap_employee_details_new, and the obvious move was
# to follow them — but that table holds 1,306 people against this one's 1,340,
# and a picker that knows somebody's name and not their department because two
# employee views disagree is a picker that looks broken for exactly the people
# who joined most recently.
#
# One source for a person, then. The columns are on both.
#
# They are worth the extra lookup because a name is not an identity here.
# Several Sahoos, several Beheras, several Dases hold platform access, and a
# mention picker that shows four identical rows makes the writer guess —
# which is how a request for the workshop reaches somebody in stores.
DETAIL_TBL = EMP_TBL
_detail_cache: dict[str, tuple[dict, float]] = {}


def details_for(db: Session, emp_ids: list[str]) -> dict[str, dict]:
    """Department and designation for the ones that can be found.

    Never raises: a picker without departments is worse than one with them
    and far better than a screen that will not open. The same reasoning, and
    the same shared-connection pressure, as names_for above.
    """
    wanted = {e for e in emp_ids if e and e.strip()}
    if not wanted:
        return {}

    now = time.monotonic()
    out = {e: v for e, (v, at) in _detail_cache.items()
           if e in wanted and now - at < _TTL}
    missing = sorted(wanted - out.keys())
    if not missing:
        return out

    try:
        stmt = text(f"SELECT EMPID, EMPDEPT, EMPDESG FROM {DETAIL_TBL} "
                    f"WHERE EMPID IN :ids").bindparams(
            bindparam("ids", expanding=True))
        for row in db.execute(stmt, {"ids": missing}).mappings():
            got = {"department": (row["EMPDEPT"] or "").strip() or None,
                   "designation": (row["EMPDESG"] or "").strip() or None}
            out[row["EMPID"]] = got
            _detail_cache[row["EMPID"]] = (got, now)
    except Exception:                   # noqa: BLE001 — the name still works
        logger.warning("Could not read employee departments", exc_info=True)

    return out
