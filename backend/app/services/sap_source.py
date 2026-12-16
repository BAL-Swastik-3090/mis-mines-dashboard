"""Where a SAP read should go: the OData feed if it is usable, balcorpdb if not.

SAP writes this platform's Postgres database directly, through an OData
pipeline, into the schema sap_odata_api. That schema is not a copy of the
MySQL tables -- it is a superset of them: for the mine's own plants it holds
52,938 quality rows balcorpdb never received, and balcorpdb holds none it does
not.

It is also indexable. The MySQL tables are SAP's own, in a database twenty-five
applications share, and four of the five carry no index on a date -- so
get_daily_actuals, ONE query behind the Production screen, read 336,701 rows to
find the mine's 3,381 and took 1,978 ms.

── WHY THIS IS A SESSION AND NOT A SECOND PARAMETER ────────────────────────
The OData tables carry the SAP table names and the SAP column names. The
quality feed is the one exception and migration 089 gives it a view under the
names the code already uses. So a query reading the feed IS the query that read
balcorpdb, and the only thing that changes at a call site is which session it
runs on:

    with sap_session(db) as sap:
        rows = sap.execute(sql, params).fetchall()

Threading a second session through seventeen files and every caller above them
would be a diff across every number-producing screen on the platform, and a
diff that size is one nobody can review honestly.

── IT FALLS BACK, AND THAT IS THE POINT ────────────────────────────────────
If Postgres is unreachable, or the feed has not been populated, this yields the
MySQL session that was passed in and the query runs against balcorpdb exactly
as before -- slower, and correct. A screen must not go blank because a feed is
cold.

── WHAT DOES NOT COME THROUGH HERE ─────────────────────────────────────────
scm_zmm_stock_mb5b. The OData feed holds 299 of the 2,160 fuel rows Fuel
Management reads, so routing it here would empty that screen. It keeps its own
mirror (migration 081) until the feed carries the whole of matgroup 1046.
"""
from __future__ import annotations

import contextlib
import logging
import time
from typing import Iterator

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# The SAP tables the OData feed carries for us, with the history the screens
# need. A query touching anything else must not be wrapped in sap_session.
AVAILABLE: frozenset[str] = frozenset({
    "pp_production",
    "pp_quality_inspection",          # the view from migration 089
    "pp_prod_order_confirmation",
    "zpm_iw29_notifications",
    "mm_plant_maint_calibration",
    "zsd_outbound_despatch",
})

# THIS SET IS A NOTE, NOT A GATE. Nothing reads it -- sap_session routes to
# the feed whenever the feed is up, for whatever table the query happens to
# name. So a query is on Postgres because somebody wrapped it, and on MySQL
# because somebody did not, and this list only records which tables that is
# believed to be safe for. It drifted: zsd_outbound_despatch was absent from
# it while four of its seven call sites had already been wrapped, so the
# Despatch section read the feed and Reality Check read balcorpdb, from one
# page, with no sign that the two came from different databases.

# Whether the feed is usable, re-checked occasionally rather than per query: a
# dashboard page fires a dozen SAP reads, and asking twelve times whether the
# database is alive is a cost this exists to avoid.
_READY: bool | None = None
_CHECKED_AT: float = 0.0
_TTL = 60.0


def invalidate() -> None:
    """Forget the readiness answer."""
    global _CHECKED_AT
    _CHECKED_AT = 0.0


def _ready(pg: Session) -> bool:
    """Is the feed there and populated?

    Both halves are checked, because they fail differently and only one is
    obvious. A missing schema raises; a schema present but empty returns
    quietly, and would turn every production figure into a zero that looks
    exactly like a quiet day at the mine.
    """
    global _READY, _CHECKED_AT
    now = time.monotonic()
    if _READY is not None and (now - _CHECKED_AT) < _TTL:
        return _READY
    try:
        _READY = bool(pg.execute(text(
            "SELECT EXISTS (SELECT 1 FROM sap_odata_api.pp_production)")).scalar())
        if not _READY:
            logger.warning("SAP OData feed is present but empty; "
                           "reads will go to balcorpdb")
    except Exception:                                   # noqa: BLE001
        logger.info("SAP OData feed not reachable; reads will go to balcorpdb")
        _READY = False
    _CHECKED_AT = now
    return _READY


# ── THE FEED MUST WIN FOR SAP NAMES, AND ONLY FOR THEM ──────────────────────
#
# The platform's own search_path puts minehub first on purpose: minehub is our
# data and must never be shadowed by a table SAP happens to name the same way.
# But the SAP names exist in BOTH schemas -- the old balcorpdb mirror put
# pp_production, zpm_iw29_notifications, mm_plant_maint_calibration and
# pp_prod_order_confirmation into minehub -- and an unqualified name resolves
# against the first schema that has it. So with the default path, a read
# wrapped in sap_session reaches the stale mirror rather than the live feed,
# silently, with no error and plausible-looking numbers.
#
# That is not hypothetical: it is what the first comparison actually measured.
# 26 October read 0 MT of ore through the "feed" while balcorpdb read 1,422,
# and TATA-470(2) showed 482 breakdown hours against 62 -- all of it the mirror
# answering, while pp_production itself was identical row for row on both
# sides.
#
# Reversing the path HERE, for the one session a SAP read runs on, fixes it
# without touching how the rest of the platform resolves anything. SET LOCAL
# rather than SET: it lives inside this session's transaction and is undone the
# moment the session returns to the pool, so a pooled connection can never
# carry the reversed path into a minehub query.
#
# This does not make dropping the mirror optional -- migration 090 still does
# that, and until it runs the mirror is dead weight that two schemas have to
# keep telling apart. It makes the code correct while the mirror is still
# standing, and correct afterwards too.
_SAP_FIRST = text("SET LOCAL search_path TO sap_odata_api, minehub, public")

# ── THE INDEXED COPY GOES IN FRONT, WHILE IT IS FRESH ───────────────────────
#
# sap_copy holds pp_quality_inspection and zsd_outbound_despatch, the same
# rows as the feed but indexed (migration 225, kept level by sap_copy.py every
# three minutes). Put first on the path, it answers the unqualified names in
# every existing query; every other SAP name falls through to the feed.
#
# Only while it is fresh: the copy's age is checked on the same one-minute
# cache as the feed's readiness, and a copy more than FRESH_MINUTES behind --
# the job stopped, the schema is missing, anything -- is simply left off the
# path. The reads then go to the feed exactly as they did before 225. A stale
# copy is never preferred to a slow feed.
_COPY_FIRST = text(
    "SET LOCAL search_path TO sap_copy, sap_odata_api, minehub, public")
_COPY_FRESH: bool = False
_COPY_CHECKED_AT: float = 0.0


def _copy_fresh(pg: Session) -> bool:
    global _COPY_FRESH, _COPY_CHECKED_AT
    now = time.monotonic()
    if (now - _COPY_CHECKED_AT) < _TTL:
        return _COPY_FRESH
    try:
        from app.services.sap_copy import FRESH_MINUTES
        _COPY_FRESH = bool(pg.execute(text(
            "SELECT last_ok_at > now() - make_interval(mins => :m)"
            "  FROM sap_copy.sap_copy_sync WHERE sync_id = 1"),
            {"m": FRESH_MINUTES}).scalar())
    except Exception:                                   # noqa: BLE001
        # Missing schema before 225 is applied, or anything else: the copy is
        # not used. The failed statement aborted the transaction; clear it so
        # the SAP read that follows can run on this session.
        try:
            pg.rollback()
        except Exception:                               # noqa: BLE001
            pass
        _COPY_FRESH = False
    _COPY_CHECKED_AT = now
    return _COPY_FRESH


def sap_rows(db: Session, sql, params: dict | None = None) -> list:
    """One SAP read, on the feed if it is there. Returns the rows.

    The same thing as `with sap_session(db) as sap: sap.execute(...)`, in a
    form that replaces a `db.execute(...).fetchall()` without moving the lines
    around it. That matters at the scale this is being applied: forty-odd call
    sites across a dozen services, where re-indenting each one into a `with`
    block is forty chances to put a line in the wrong place.

    ONLY FOR A QUERY THAT TOUCHES SAP TABLES ALONE. The feed holds no
    mines_* table, so a query joining pp_production to, say,
    mines_daily_excavation_plan will fail there rather than fall back -- the
    fallback chooses the session before the query runs, not after it fails.
    That failure is loud and happens in testing, which is the intent: a
    cross-database join should be found by a person, not papered over.
    """
    with sap_session(db) as sap:
        return sap.execute(sql, params or {}).fetchall()


# -- ONE ROW PER TRUCK -------------------------------------------------------
#
# A truck is one gate-in: one (GATEINDATE, GATEINNO, VEHICLENO). The feed can
# nevertheless hold TWO rows for it, because a delivery reversed in SAP and
# posted again arrives as a second row and the first one never leaves.
#
# NOTHING MARKS THE DEAD ONE. goods_mnt_status is 'C' on all 85,090 delivery
# headers, msg is null on every one of them, and ZREMARKS is blank on all
# 85,107 gate rows -- the feed carries no cancellation flag of any kind. The
# gate table is loaded append-only (0 of 65,398 documents have ever received a
# second sync), so a row that lands here stays for good: four documents SAP
# itself deleted are still present, one of them since June 2024. Deleting the
# row in SAP does not help and never will.
#
# Nor is it an accident of loading. The table's primary key is
# (GATEINNO, DELIVERYNO, GATEOUTNO) -- a second delivery number under one
# gate-in is something the schema permits by design. It will happen again.
#
# 24 November 2026 is the worked example. Truck OR04D4955 crossed ONCE, at
# 08:27:30 under GE/2627/00080024, and the feed holds it twice: delivery
# 830057630 at 11.910 MT and, an hour later, 830057670 at 11.900 after a
# re-weigh. Taken as given the day reads 79 trips and 930.05 MT. One row per
# truck gives 78 and 918.14 -- the mine lab's own total for that batch, to the
# kilogram, across 78 inspection lots.
#
# -- VEHICLE IS TESTED INSIDE THE GATE-IN, NEVER ON ITS OWN ------------------
# This is the one way the rule goes catastrophically wrong, and it reads
# perfectly reasonably: "same vehicle twice in a day, keep the last". Trucks
# run several trips a day. Applied per (date, vehicle) it deletes 6,905 trips
# and 112,404.66 MT -- 9% of every tonne this platform has ever reported. On
# 24 November OD05Y6229 crossed at 18:58 and again at 19:01 under two
# DIFFERENT gate-ins: two real loads, same truck, same day. Only the gate-in
# number tells that apart from the duplicate above.
#
# The vehicle test changes nothing today -- all four duplicate groups in the
# feed are a single vehicle at a single time -- and is here so that a gate-in
# number reused for another truck can never cost a real trip.
#
# -- "LAST" IS THE HIGHEST DELIVERY NUMBER, AND HAS TO BE --------------------
# Not the later time: both rows carry the SAME GATEINTIME, 08:27:30. Not the
# newer row either -- Postgres has no ID and no SYNC_TIMESTAMP on this table,
# only MySQL does, and a read lands on whichever of the two sap_session picks.
# The delivery number is the one ordering BOTH engines can express.
#
# Compared AS TEXT deliberately. Every real delivery number is nine characters
# and the degraded ones are '0' or blank, so text order IS numeric order here
# ('830057670' > '830057630', and '830057630' > '0'), while a numeric cast
# would have to be spelled DECIMAL on one engine and numeric on the other.
# Degraded rows must lose: on 7 July 2024 the leftover row carries 0.000 MT
# against a real 12.997, and keeping that one would destroy a genuine
# despatch.
#
# -- WHAT THIS DOES NOT CATCH -----------------------------------------------
# A delivery reversed and NEVER re-posted leaves ONE row with nothing to
# compare against. 15 July 2024, delivery 830007030, 11.940 MT, is still
# counted today. It cannot be found in this table at all -- only by asking the
# delivery header whether the document still exists, which is what the
# despatch integrity check in data_health.py does.
def one_row_per_truck(table: str = "zsd_outbound_despatch") -> str:
    """A WHERE-clause predicate keeping only the live row for each truck.

    `table` names the table the SUBQUERY reads, and nothing else. The outer
    reference is always the exposed name `zsd_outbound_despatch`, which is
    what an unqualified `FROM zsd_outbound_despatch` and a schema-qualified
    `FROM sap_odata_api.zsd_outbound_despatch` both expose -- so a caller
    running outside sap_session, where the search path does not reach the
    feed, qualifies the schema here and changes nothing else.

    Written to be dropped into an existing WHERE with an AND in front of it,
    because the alternative -- rewriting eight queries into window-function
    CTEs -- is eight chances to move a line that was correct.
    """
    return f"""NOT EXISTS (
                SELECT 1 FROM {table} sup
                 WHERE sup.GATEINDATE = zsd_outbound_despatch.GATEINDATE
                   AND sup.GATEINNO   = zsd_outbound_despatch.GATEINNO
                   AND sup.VEHICLENO  = zsd_outbound_despatch.VEHICLENO
                   AND TRIM(COALESCE(sup.DELIVERYNO, '')) >
                       TRIM(COALESCE(zsd_outbound_despatch.DELIVERYNO, '')))"""


# -- WHICH DAY A TRUCK COUNTS ON --------------------------------------------
#
# GATE-OUT. The despatch is the material leaving the gate, not the truck
# arriving to be loaded, and the mine confirmed this on 4 December 2026.
#
# Every despatch query on this table used to key on GATEINDATE, and for all
# but a handful of trucks the two dates are the same day so nothing showed.
# The exception is a truck loaded late and held overnight: OR04E4902 gated in
# at 10:26 on 2 December 2026 and left at 10:03 the next morning. Keyed on
# gate-in its 11.95 MT landed on the 2nd, a day on which it had not yet left
# the mine, while the 3rd -- the day it actually went -- read zero.
#
# 99 trips across the whole history gate out on a later day than they gate in.
# NOT ONE of them crosses a month boundary, so no monthly or MTD total in this
# platform changes; only the day a tonne is attributed to. That was measured
# over all 85,665 rows before the change, not assumed.
#
# -- THE GUARD IS DELIBERATE, THOUGH IT CATCHES NOTHING TODAY ----------------
# A despatch is a truck that has gated IN *and* gated OUT. Both dates are
# NOT NULL on all 85,665 rows today, and GATEOUTDATE is never earlier than
# GATEINDATE, so the predicate below removes nothing at present.
#
# It is still written, because what it guards against is the feed changing its
# mind about when a row appears. Today a row lands only once the truck has
# left -- which is why 4 December was empty while trucks were on site. If the
# feed ever publishes at gate-in instead, a truck still inside the mine would
# arrive with a NULL gate-out, and WITHOUT this guard it would be counted as
# despatched on no day at all, or worse, silently sum into a BETWEEN that
# NULL never satisfies. The failure would be a quiet undercount with nothing
# to notice it by.
#
# Not folded into one_row_per_truck(): that predicate answers "is this the
# live row for this truck", which is a question about the gate record's
# identity and stays keyed on the gate-in. This one answers "has this truck
# been despatched, and when" -- a different question, and the two are needed
# in different places.
DESPATCH_DATE = "GATEOUTDATE"

#: Drop into a WHERE with an AND in front of it, beside the date range.
DESPATCHED = "(GATEINDATE IS NOT NULL AND GATEOUTDATE IS NOT NULL)"


def is_postgres(db: Session) -> bool:
    """Whether a SAP read from this session would land on the feed.

    For the handful of queries that cannot be written once for both engines --
    a regular-expression match, say, where MySQL spells it REGEXP and Postgres
    spells it ~ -- the SQL has to know which it is about to run on. Asking
    sap_session() the same question it is about to answer keeps the two in
    step: if the feed is unreachable this returns False and the MySQL spelling
    is used, which is exactly where the query will then run.
    """
    # The cached answer first, WITHOUT opening a connection. _ready() returns
    # the cache when it is fresh, but only after it has been handed a session
    # -- and this is called once per query, so checking out a Postgres
    # connection merely to read a boolean that is already known is a round
    # trip per call on the pool.
    if _READY is not None and (time.monotonic() - _CHECKED_AT) < _TTL:
        return _READY
    try:
        from app.minehub_db import SessionLocal as PgSession
        if PgSession is None:
            return False
        pg = PgSession()
        try:
            return _ready(pg)
        finally:
            pg.close()
    except Exception:                                   # noqa: BLE001
        return False


def sap_rows_mapped(db: Session, sql, params: dict | None = None) -> list:
    """sap_rows(), but rows come back as mappings rather than tuples.

    Exists because a caller that reads columns by NAME cannot use sap_rows: it
    would have to keep the session open to call .mappings(), which is the one
    thing these helpers are here to avoid. Same rule as sap_rows -- SAP tables
    only, and the session is chosen before the query runs.
    """
    with sap_session(db) as sap:
        return sap.execute(sql, params or {}).mappings().all()


def sap_one(db: Session, sql, params: dict | None = None):
    """The first row of a SAP read, or None. Same rules as sap_rows()."""
    with sap_session(db) as sap:
        return sap.execute(sql, params or {}).fetchone()


@contextlib.contextmanager
def sap_session(db: Session) -> Iterator[Session]:
    """A session to run a SAP read on. Never raises; never yields None."""
    pg = None
    try:
        from app.minehub_db import SessionLocal
        if SessionLocal is not None:
            pg = SessionLocal()
    except Exception:                                   # noqa: BLE001
        pg = None

    if pg is None:
        yield db
        return

    try:
        if _ready(pg):
            pg.execute(_COPY_FIRST if _copy_fresh(pg) else _SAP_FIRST)
            yield pg
        else:
            yield db
    finally:
        try:
            pg.close()
        except Exception:                               # noqa: BLE001
            pass
