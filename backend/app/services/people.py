"""Employee ids, turned into the names people recognise.

The platform stores who did something as the id the intranet authenticates —
"3101" — because that is the only identifier guaranteed to be stable and unique.
An audit trail written in employee numbers is technically complete and
practically unreadable: nobody reviewing a register recognises the person who
changed it, so nobody checks.

Names live in the employee master, a read-only source the platform shares with
every other application. So lookups are batched and cached, and a failure falls
back to the id rather than failing the screen — a trail showing "3101" is worse
than one showing the name, but far better than no trail.

MOVED OFF MySQL ON 7 DECEMBER 2026, onto `balcorpdb.v_employee_master` in
Postgres. The old source was the MySQL copy of `sap_employee_details`; the two
were compared row by row first — 1,340 ids on each side, none missing from
either, not one differing name — so no audit trail reads differently.

THE VIEW, NOT THE SAP TABLE UNDER IT. `v_employee_master` is
`sap_odata_api.sap_employee_details` with `balcorpdb.employee_manual_details`
COALESCEd over the top, so a name HR corrects by hand wins over the one SAP
syncs. Today the two agree on all 1,340 names — a `sap_name_sync` run on
7 December realigned the last six — but that is a fact about today, not a
reason to read the table underneath. Point anything new at the view.

Callers hand in a Postgres session. The columns are lower case there, which is
why the SELECT names them that way; the view is schema-qualified rather than
left to the search_path, so the query cannot quietly resolve somewhere else.
"""
from __future__ import annotations

import logging
import time

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

EMP_TBL = "balcorpdb.v_employee_master"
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
        stmt = text(f"SELECT empid, empname FROM {EMP_TBL} WHERE empid IN :ids").bindparams(
            bindparam("ids", expanding=True))
        for row in db.execute(stmt, {"ids": missing}).mappings():
            name = (row["empname"] or "").strip()
            if name:
                out[row["empid"]] = name
                _cache[row["empid"]] = (name, now)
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
        # The Postgres view names these department / designation; the MySQL
        # EMPDEPT / EMPDESG this was first written against do not exist there.
        stmt = text(f"SELECT empid, department, designation FROM {DETAIL_TBL} "
                    f"WHERE empid IN :ids").bindparams(
            bindparam("ids", expanding=True))
        for row in db.execute(stmt, {"ids": missing}).mappings():
            got = {"department": (row["department"] or "").strip() or None,
                   "designation": (row["designation"] or "").strip() or None}
            out[row["empid"]] = got
            _detail_cache[row["empid"]] = (got, now)
    except Exception:                   # noqa: BLE001 — the name still works
        logger.warning("Could not read employee departments", exc_info=True)

    return out
