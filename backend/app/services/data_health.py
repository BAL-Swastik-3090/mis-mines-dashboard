"""Data health — how current is the data behind each screen.

A dashboard that shows a figure says nothing about whether that figure is
today's. Every section here reads a table somebody has to fill in, or a sync
that has to run, and when one stops the screen does not go blank: it goes on
showing the last day that did arrive, which reads exactly like a quiet day at
the mine. `mines_ev_equipment_tracking` last received a row on 8 July 2026 and
the Electric Vehicles screen never said so.

So each feed is asked one question — what is the latest date you hold — and the
answer is compared against the date it ought to hold.

── ONE REGISTRY, NOT A CHECK PER PAGE ───────────────────────────────────────
Every feed is declared once in FEEDS below, with the sections it serves. The
page banner, the sidebar dot and the Data Health page all read the same probe,
so they cannot disagree about whether something is late, and adding a feed is
one entry here rather than an edit in three places.

A SECTION IS NOT A TABLE. MIS Dashboard draws on a dozen feeds and they fall
behind independently; "MIS Dashboard is stale" tells nobody what to do. The
unit of the alert is therefore the feed, and a section's status is the worst of
the feeds it serves.

── TWO KINDS OF FEED, BECAUSE THEY FAIL IN OPPOSITE DIRECTIONS ──────────────
A DAILY feed is filled in arrears: yesterday's figures arrive this morning, so
it is late when its latest date is older than yesterday.

A PLAN feed is filled in advance and runs into the future, so "latest = today"
is not healthy, it means the plan runs out tonight. It is judged on how far
ahead it still reaches. Treating the two alike would flag every plan table as
three weeks late, every day, and the alerting would be ignored inside a week.

── WHAT IS DELIBERATELY NOT WATCHED ─────────────────────────────────────────
Weather is a live API with nothing to enter. Equipment 360, Organisation,
Capacity and Access Control hold master data with no daily cadence — a register
that did not change yesterday is not stale, it is simply unchanged. The
weighbridge, gate and shift tables hold a handful of pilot rows and are not in
daily use yet; registering them would produce an alert that is permanently red
and therefore permanently ignored. A section with no feed shows no banner,
which is the honest answer rather than a reassuring green tick.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

MYSQL = "mysql"
MINEHUB = "minehub"
# The SAP OData feed, in Postgres under sap_odata_api.
#
# IT IS A SOURCE OF ITS OWN BECAUSE THE APPLICATION TREATS IT AS ONE. These
# five tables exist in BOTH databases, and sap_source decides per request
# which one a read lands on: the feed when it is up, balcorpdb when it is
# not. Probing balcorpdb while the screens read the feed is the dewatering
# failure described below, waiting to happen -- the report would stay green
# off a copy nobody is reading while every figure on the page went stale.
#
# So this probe asks sap_source the SAME question the readers ask, and
# reports whichever side actually answered.
SAPFEED = "sapfeed"

DAILY = "daily"
PLAN = "plan"

OK, WARN, STALE, UNKNOWN = "ok", "warn", "stale", "unknown"

# Worst-first, so a section's status is max() over its feeds by this order.
SEVERITY = {OK: 0, UNKNOWN: 1, WARN: 2, STALE: 3}

# -- WHAT DATE A FEED IS EXPECTED TO HOLD ------------------------------------
# Almost every screen reports the last day that has ENDED, so its feeds are
# expected to hold yesterday. That is reportDay() in frontend/src/lib/prevDay.ts
# and it is the default here.
#
# STOCK IS THE EXCEPTION, and not by oversight. A stock snapshot is filed at the
# START of a day and dated that day: the position left by yesterday's work is
# THIS MORNING's snapshot, which is why the Executive Summary asks for
# stock_as_on = report_day + 1. Judged against yesterday it would read healthy
# on a morning when nobody had filed -- the screen would be showing a day-old
# position while this said it was fine.
#
# Feeds that WRITE THEMSELVES as things happen are held to today for the same
# reason: yesterday's row is no evidence they are still running. A feed somebody
# fills in afterwards is not, because filling in yesterday's figures today is
# exactly what is supposed to happen.
YESTERDAY = "yesterday"
TODAY = "today"

# -- WHERE THE DATA COMES FROM -----------------------------------------------
# Asked for by name, and it changes who gets chased. A SAP feed that stops is an
# interface for IT to restart; a form that stops is a person at the mine who has
# not filled it in. The two share nothing but the symptom.
SAP = "sap"
ENTRY = "entry"
TELEMATICS = "telematics"
PLATFORM = "platform"

ORIGIN_LABEL = {
    SAP: "SAP (interfaced)",
    ENTRY: "Entered at the mine",
    TELEMATICS: "Telematics (automatic)",
    PLATFORM: "Platform (automatic)",
}


@dataclass(frozen=True)
class Feed:
    """One table whose freshness is worth reporting.

    `sections` are AppPage ids from the frontend's sidebar, so a feed serving
    four screens is declared once and appears on all four.

    EVERY FEED HERE MUST BE READ BY A LIVE QUERY. Three were not in the first
    version of this file: `mines_stock`, superseded by `mines_stock_entry`;
    `mines_cob_production_despatch`, retired when COB production moved to SAP;
    and `mines_daywise_rom_entry`, which survives only in a comment about a
    future AMIRA phase. Each was reported weeks behind -- true, and meaningless,
    because nothing on any screen reads them. An alert for a retired table
    teaches people to ignore the alerts.
    """
    key: str
    label: str
    sections: tuple[str, ...]
    source: str
    table: str
    date_col: str
    origin: str
    #: What this feed is, in one line, for whoever has to chase it.
    note: str
    kind: str = DAILY
    #: Which date this feed should hold -- see the block above.
    expects: str = YESTERDAY
    #: Days a feed may legitimately lag before it counts as late. Left at 0
    #: everywhere: a grace period granted in advance hides exactly the drift
    #: this exists to surface. Raise one only when the mine confirms that feed
    #: genuinely arrives later.
    grace_days: int = 0
    #: PLAN feeds only -- how far ahead the plan should still reach before it is
    #: worth warning that it is about to run out.
    horizon_days: int = 3


FEEDS: tuple[Feed, ...] = (
    # -- SAP, interfaced -----------------------------------------------------
    Feed("sap_production", "SAP production postings",
         ("executive-summary", "mis", "amira", "oee", "lcm", "intelligence"),
         SAPFEED, "pp_production", "POSTING_DATE", SAP,
         "Goods receipts for ore, OB and concentrate. Every production tonnage "
         "on the dashboard is this table, netted of its reversals."),
    Feed("sap_quality", "SAP quality inspection (assays)",
         ("executive-summary", "mis", "amira", "lcm", "intelligence"),
         SAPFEED, "pp_quality_inspection", "QLT_START_DATE", SAP,
         "Cr2O3, Cr/Fe, FeO and moisture, one row per characteristic. The lab "
         "files after the material moves, so a tonnage can be present a day or "
         "two before its grade is."),
    Feed("sap_despatch", "Despatch gate records",
         ("executive-summary", "mis", "amira", "intelligence"),
         SAPFEED, "zsd_outbound_despatch", "GATEOUTDATE", SAP,
         "Outbound trips to Balasore and Jabamoyee, one row per truck. Dated "
         "by GATE-OUT, which is the despatch: freshness has to be measured on "
         "the same column the tonnage is counted on, or the panel would call "
         "the feed current on a day no despatch had been reported."),
    Feed("sap_plant_output", "Ferrochrome plant output",
         ("executive-summary", "mis"),
         SAPFEED, "pp_prod_order_confirmation", "POSTING_DATE", SAP,
         "Furnace order confirmations at Balasore and Jabamoyee."),
    Feed("sap_maintenance", "Maintenance and breakdown orders",
         ("oee", "lcm"),
         SAPFEED, "mm_plant_maint_calibration", "BASIC_START_DATE", SAP,
         "Breakdown hours for the five owned excavators. The hired machines are "
         "not in SAP -- their downtime comes from the tipper log."),

    # -- Entered at the mine -------------------------------------------------
    Feed("stock_entry", "Mine stock position",
         ("executive-summary", "mis"),
         MINEHUB, "mines_stock_entry", "stock_date", ENTRY,
         "Filed each morning on the dashboard. A Stock_Date is the START of "
         "that day, so today's entry is what yesterday's work left behind -- "
         "which is why this one is expected to hold TODAY, not yesterday.",
         expects=TODAY),
    # The id stays "tipper_details" so anything keyed on it keeps working; the
    # table is the Daily Shift Report's since the shift log moved there
    # (services/shift_log.py). The old MySQL table is no longer written.
    Feed("tipper_details", "Daily Shift Report (shift log)",
         ("oee", "lcm", "mis"),
         MINEHUB, "dsr_unit_shift", "report_date", ENTRY,
         "Running hours, trips, idle reasons and breakdown per machine per "
         "shift, entered in the Daily Shift Report. Carries the downtime for "
         "the hired excavators."),
    Feed("excavation_actual", "Day-wise excavation - contractors",
         ("mis",),
         MINEHUB, "day_wise_excavation", "prod_date", ENTRY,
         "The CONTRACTOR half of overburden. BAL's own OB comes from SAP and is "
         "not affected when this stops, so the OB section keeps showing a "
         "figure -- just a smaller one than the mine actually moved."),
    # MOVED OFF MySQL on 18 December 2026, exactly as dewatering was below.
    # The lab files into minehub.cobp_sample_analysis now (migration 235) and
    # the year's history was seeded there. Left pointed at the MySQL table,
    # this probe would have gone on reading a copy that stops advancing --
    # reporting the feed healthy from rows nobody writes any more.
    Feed("cob_samples", "COB plant sample analysis",
         ("mis",),
         MINEHUB, "cobp_sample_analysis", "prod_date", ENTRY,
         "Feed, concentrate and tailings grades from the COB plant's own lab "
         "sheet."),
    # MOVED OFF MySQL. `mines_dewatering_daily_data` stopped receiving rows on
    # 15 October 2026; the Enter Daily Dewatering Data form now writes
    # minehub.dewatering_daily_data, and the Dewatering section reads it. Left
    # pointed at the old table this probe reported the feed weeks late while
    # the screen beside it showed the current day -- the precise failure the
    # docstring above warns about.
    Feed("dewatering", "Dewatering",
         ("mis", "intelligence"),
         MINEHUB, "dewatering_daily_data", "data_date", ENTRY,
         "One row per day from the dewatering entry form."),

    # -- Telematics, automatic -----------------------------------------------
    # These three watched the shared MySQL until 3 December 2026. The Technoton
    # feed moved to minehub on 17 November 2026 and the MySQL copy froze at
    # that date -- so this screen, whose entire job is to say when a feed has
    # stopped, went on reporting a frozen table as the live one for a
    # fortnight. The EV feed had moved too and was frozen at 8 July 2026.
    #
    # Watched on the MINUTE tables, deliberately, not the settled daily ones.
    # "Has the feed stopped" is a question about arrival, and the minute rows
    # are what arrives; the daily row is written once the day is over.
    #
    # Probed on report_date rather than trip_date, which is the finer of the
    # two and the obvious choice. Both are stamped on the same day, so they
    # answer this question identically -- but report_date leads the primary key
    # and MAX() on it is an index-only scan taking one row, where MAX(trip_date)
    # is a parallel scan of all 3 million. Measured on 3 December 2026: 0.08s
    # against 2.11s, in a probe that runs on every uncached page load.
    Feed("telematics_man", "Telematics - MAN tippers",
         ("oee", "mis"),
         MINEHUB, "technoton_man_utilization", "report_date", TELEMATICS,
         "Minute-level fuel and utilisation from the on-board units. It writes "
         "as the machines run, so a missing today means the sync has stopped.",
         expects=TODAY),
    Feed("telematics_rest", "Telematics - other equipment",
         ("oee", "intelligence"),
         MINEHUB, "technoton_rest_equipment_utilization", "report_date",
         TELEMATICS,
         "The same feed for excavators, dozers and the rest of the fleet.",
         expects=TODAY),
    Feed("ev_tracking", "EV tracking",
         ("ev-tracking",),
         MINEHUB, "ev_vehicle_tracking", "report_date", TELEMATICS,
         "One daily report per electric vehicle."),

    # -- Plans: filled forward, judged on how far ahead they reach -----------
    Feed("plan_excavation", "Daily excavation plan",
         ("mis", "lcm", "intelligence"), MINEHUB,
         "excavation_plan", "prod_date", ENTRY,
         "Planned ore and OB per shift, location and face. Loaded ahead, so it "
         "is judged on how far forward it still reaches.",
         kind=PLAN),
    Feed("plan_cob", "COB plant plan",
         ("mis", "lcm"), MINEHUB, "cobp_plan", "plan_date", ENTRY,
         "Planned feed, concentrate and tailings for the COB plant.",
         kind=PLAN),
    Feed("plan_despatch", "Despatch plan",
         ("mis",), MINEHUB, "despatch_plan", "plan_date", ENTRY,
         "Planned despatch to each plant, by grade.",
         kind=PLAN),

    # -- MineHub platform (PostgreSQL) ---------------------------------------
    Feed("fuel_stock", "Fuel stock snapshot",
         ("fuel-management",), MINEHUB, "fuel_stock_snapshot", "report_date",
         PLATFORM,
         "Plant-level diesel stock, synced from SAP MB5B each day."),
    Feed("market_news", "Market news feed",
         ("market",), MINEHUB, "market_news", "published_at", PLATFORM,
         "Headlines gathered from the configured sources.",
         expects=TODAY),
    Feed("usage", "Application usage",
         ("usage",), MINEHUB, "usage_session", "login_at", PLATFORM,
         "Sign-ins to this dashboard. The application writes these itself, so a "
         "gap means the recorder has stopped rather than that nobody logged in.",
         expects=TODAY),
    Feed("roster", "Roster coverage",
         ("workforce",), MINEHUB, "roster_day", "on_date", ENTRY,
         "Who is rostered on which day. Judged a week ahead: a roster that runs "
         "out tomorrow is already a problem, not a surprise.",
         kind=PLAN, horizon_days=7),
)

#: Sections deliberately not monitored, with the reason. Returned to the
#: frontend so a screen can say "not monitored" rather than implying a clean
#: bill of health it has not earned.
UNMONITORED: dict[str, str] = {
    "weather": "Live forecast API - nothing is entered or stored.",
    "minehub": "Equipment register - master data, no daily cadence.",
    "organisation": "Master data, no daily cadence.",
    "capacity": "Derived from the registers; has no feed of its own.",
    "access-control": "Administration screen.",
    "manpower": "Master data, no daily cadence.",
    "operations": "Shift board is not yet in daily use.",
    "weighbridge": "Not yet in daily use.",
    "gate": "Not yet in daily use.",
}


def _quote(source: str, ident: str) -> str:
    # THE FEED LOWER-CASES EVERYTHING. The registry carries SAP's own spelling
    # -- GATEINDATE, POSTING_DATE -- because that is what balcorpdb uses and
    # what every query in this codebase is written in. Postgres folded them on
    # the way in, so "GATEINDATE" quoted as declared finds no column and the
    # probe returns unknown for all five SAP feeds at once. Quoted lower, it
    # matches; and it must stay quoted, because an unquoted identifier would
    # break the minehub feeds if one were ever mixed-case.
    if source == MYSQL:
        return f"`{ident}`"
    if source == SAPFEED:
        return f'"{ident.lower()}"'
    return f'"{ident}"'


def _probe(db: Session, source: str, feeds: list[Feed]) -> dict[str, date | None]:
    """Latest date held by each distinct (table, column), in ONE round trip.

    MAX() on these columns is a full table scan — none of them is indexed, and
    pp_production alone is 390,000 rows and 2.3 seconds on its own. Issued one
    statement at a time the whole probe cost three and a half seconds, which is
    far too much to hang off every page load, so the probes are folded into a
    single statement of scalar sub-selects and the result is cached.

    Deduplicated by (table, column) as well: four sections read pp_production,
    and asking it four times would cost four scans to learn one fact.
    """
    pairs: list[tuple[str, str]] = []
    for f in feeds:
        if (f.table, f.date_col) not in pairs:
            pairs.append((f.table, f.date_col))
    if not pairs:
        return {}

    selects = ", ".join(
        f"(SELECT MAX({_quote(source, c)}) FROM {_quote(source, t)}) AS c{i}"
        for i, (t, c) in enumerate(pairs)
    )
    try:
        row = db.execute(text(f"SELECT {selects}")).fetchone()
    except Exception:
        # ONE BAD TABLE MUST NOT BLANK THE WHOLE REPORT. A renamed or dropped
        # table takes the combined statement down with it, so fall back to
        # probing individually and let that feed alone come back unknown.
        logger.warning("combined freshness probe failed on %s; probing singly",
                       source, exc_info=True)
        # ROLL BACK BEFORE RETRYING. PostgreSQL aborts the whole transaction on
        # a failed statement and refuses every later one in it with "current
        # transaction is aborted" — so without this the fallback would report
        # every feed unknown instead of the one table that is actually missing,
        # and a single renamed column would blank the whole MineHub side.
        db.rollback()
        out: dict[str, date | None] = {}
        for t, c in pairs:
            try:
                out[f"{t}.{c}"] = db.execute(
                    text(f"SELECT MAX({_quote(source, c)}) FROM {_quote(source, t)}")
                ).scalar()
            except Exception:
                logger.warning("freshness probe failed for %s.%s", t, c)
                out[f"{t}.{c}"] = None
                db.rollback()
        return out

    return {f"{t}.{c}": row[i] for i, (t, c) in enumerate(pairs)}


def _as_date(v: Any) -> date | None:
    """Narrow a timestamp to its calendar date.

    isinstance(v, date) is NOT the test: datetime SUBCLASSES date, so it passes
    that check and falls through untouched, and `date - datetime` then raises.
    The timestamp columns are all on the MineHub side.
    """
    if v is None:
        return None
    return v.date() if isinstance(v, datetime) else v


def _assess(feed: Feed, last: date | None, today: date) -> dict[str, Any]:
    """One feed's verdict, and the sentence the screen shows for it."""
    # PER FEED, NOT ONE RULE FOR ALL. Most screens report the day that has
    # ended; a stock snapshot and the self-writing feeds are about today. See
    # the YESTERDAY/TODAY block above for why that is not an inconsistency.
    expected = today if feed.expects == TODAY else today - timedelta(days=1)

    if last is None:
        return {
            "status": UNKNOWN, "last_date": None, "expected_date": None,
            "days_behind": None,
            "message": f"{feed.label}: no data found, and no date to report.",
        }

    if feed.kind == PLAN:
        # Forward-looking: the question is how far ahead it still reaches.
        ahead = (last - today).days
        if ahead < 0:
            status = STALE
            msg = (f"{feed.label} has run out — it is loaded only to "
                   f"{_d(last)}, which is already past.")
        elif ahead <= feed.horizon_days:
            status = WARN
            msg = (f"{feed.label} runs out on {_d(last)} — "
                   f"{'today' if ahead == 0 else f'in {ahead} day(s)'}.")
        else:
            status = OK
            msg = f"{feed.label} is loaded to {_d(last)}."
        return {"status": status, "last_date": last.isoformat(),
                "expected_date": today.isoformat(), "days_behind": -ahead,
                "message": msg}

    behind = (expected - last).days
    if behind <= feed.grace_days:
        return {"status": OK, "last_date": last.isoformat(),
                "expected_date": expected.isoformat(),
                "days_behind": max(behind, 0),
                "message": f"{feed.label} is current to {_d(last)}."}

    # THE SENTENCE THE MINE ASKED FOR, kept to their wording: it names the day
    # that is missing AND the last day that is present, because "no data for
    # yesterday" does not say whether the gap is one day or three months.
    #
    # THE VERB FOLLOWS THE ORIGIN. "Data was not entered" is exactly right for
    # a form somebody fills in and simply false for SAP — nobody enters
    # pp_production, it arrives on an interface — and a message that misnames
    # what happened sends the reader to the wrong person. Same facts, same
    # shape, accurate verb.
    verb = {
        ENTRY: f"Data was not entered for {_d(expected)}",
        SAP: f"No data has arrived from SAP for {_d(expected)}",
        TELEMATICS: f"No telematics data has arrived for {_d(expected)}",
        PLATFORM: f"Nothing has been synced for {_d(expected)}",
    }[feed.origin]

    status = STALE if behind > 1 else WARN
    return {
        "status": status,
        "last_date": last.isoformat(),
        "expected_date": expected.isoformat(),
        "days_behind": behind,
        "message": f"{verb} and the last data present is for {_d(last)}.",
    }


def _d(d: date) -> str:
    """'14 Oct 2026' — the form the rest of the dashboard uses."""
    return f"{d.day} {d.strftime('%b')} {d.year}"


def _worst(statuses: list[str]) -> str:
    return max(statuses, key=lambda s: SEVERITY[s]) if statuses else OK


# -- INTEGRITY: the despatch feed can hold a truck that never existed -------
#
# Freshness is not the only way a feed lies. The gate table is loaded
# append-only -- 0 of 65,398 documents have ever received a second sync -- so
# a delivery REVERSED in SAP leaves its row here for good, and nothing on the
# row says so: goods_mnt_status is 'C' on all 85,090 delivery headers, msg is
# null on every one, and ZREMARKS is blank on all 85,107 gate rows.
#
# There are two shapes of this, and only one of them the code can fix.
#
# REVERSED AND RE-POSTED leaves two rows under one gate-in. The reads handle
# that themselves -- see sap_source.one_row_per_truck -- so it is reported
# here only as evidence the correction is doing something, never as an alert.
#
# REVERSED AND NEVER RE-POSTED leaves ONE row, with nothing to compare it
# against, and no query against this table alone can tell it from a real
# truck. It is found by asking the delivery header whether the document still
# exists, which is the only place a deletion ever shows up. 15 July 2024,
# delivery 830007030, 11.940 MT, is the one case in the whole history, and it
# is still being counted today.
#
# WHY THIS REPORTS RATHER THAN FILTERS. Three reasons, each of which has
# already produced a wrong answer in testing:
#   * the header LAGS. The 24 November 2026 reversal was still sitting in it
#     three days later, so a recent row's absence proves nothing;
#   * the header's history STARTS LATER than the gate table's. Seven rows
#     dated 2024-03-31, worth 121.99 MT of real despatch, have no header
#     simply because nothing that old is in it. The `covered` test below --
#     only judge a delivery number above the lowest one the header holds for
#     its number range -- is what keeps those seven out;
#   * 145 rows carry no delivery number at all and can never match. All are
#     0.00 MT, and all are excluded on the weight test.
#
# And it is held to a ROLLING WINDOW on purpose. A finding nobody can act on
# -- the row cannot be deleted from the feed, and deleting it in SAP does not
# reach us -- would otherwise sit red forever, which is the failure this file
# already warns about for the pilot tables. Older cases are counted and named
# in the detail, not raised as an alert.
_PHANTOM_WINDOW_DAYS = 180

#: Days a reversal is given to show up in the delivery header before its
#: absence is believed. Three was not enough on 24 November 2026.
_HEADER_LAG_DAYS = 30

_PHANTOM_SQL = """
WITH hdr AS (
    SELECT DISTINCT LTRIM(TRIM(delivery_no), '0') AS dn
      FROM sap_odata_api.sd_outbound_delivery
), covered AS (
    SELECT LEFT(dn, 3) AS pfx, MIN(dn) AS first_dn FROM hdr GROUP BY 1
), gate AS (
    -- IDENTITY STAYS ON THE GATE-IN, THE DATE SHOWN IS THE GATE-OUT.
    -- (gateindate, gateinno, vehicleno) is what makes two rows one truck, so
    -- the window below must keep it. But the date this panel prints is read
    -- against the despatch figures, which are dated by gate-out since
    -- 4 December 2026 -- so printing the gate-in would send somebody looking
    -- for a trip on a day the Despatch section does not show it.
    SELECT d.gateindate, d.gateoutdate, d.gateinno, d.vehicleno, d.batch,
           LTRIM(TRIM(d.deliveryno), '0')                 AS dn,
           CAST(NULLIF(TRIM(d.netweight), '') AS numeric) AS mt,
           COUNT(*) OVER (PARTITION BY d.gateindate, d.gateinno,
                                       d.vehicleno)        AS siblings
      FROM sap_odata_api.zsd_outbound_despatch d
     WHERE COALESCE(TRIM(d.deliveryno), '') NOT IN ('', '0')
       AND d.gateindate < CURRENT_DATE - CAST(:lag AS integer)
)
SELECT g.gateindate, g.gateoutdate, g.gateinno, g.vehicleno, g.dn, g.mt, g.batch
  FROM gate g
  JOIN covered c ON c.pfx = LEFT(g.dn, 3) AND g.dn > c.first_dn
 WHERE g.siblings = 1 AND g.mt > 0
   AND NOT EXISTS (SELECT 1 FROM hdr h WHERE h.dn = g.dn)
 ORDER BY g.gateoutdate DESC
"""

# -- A LOAD THE LAB ASSAYED AND THE GATE TABLE NEVER RECEIVED ---------------
#
# The mirror of the phantom check above, and it catches the opposite fault:
# there the gate holds a truck SAP has deleted, here SAP never got a truck the
# mine really sent.
#
# The lab is the independent witness. pp_quality_inspection carries ONE LOT
# PER TRUCK-LOAD, filed at the mine's own plant before the material moves, and
# it is written by a different system from the gate register. So a batch whose
# lab lots outnumber its gate trips is a load that was weighed, assayed and
# despatched with no gate row behind it -- and nothing else in this platform
# would ever notice, because a missing row is not a wrong row.
#
# 4 December 2026 is why this exists. The mine's own MTD read 1,123.600 MT
# over 95 lorries; the dashboard read 1,111.770 over 94. Stack K263004484 had
# 62 lab lots for 734.160 MT and 61 gate trips for 722.330 -- one truck,
# 11.830 MT, gate-in GE/2627/00080720, absent from the feed entirely while the
# numbers either side of it were present. The figure was not wrong by a rule;
# it was short by a row.
#
# -- WHY ONLY lab > gate IS A FINDING ---------------------------------------
# The other direction is normal and must not be raised. A truck that left
# yesterday has not been assayed yet, so gate legitimately runs ahead: on
# 3 December one SUKINDA load (11.950 MT) sat in the gate with no lot. And a
# duplicate delivery makes the raw gate exceed the lab by one -- which is why
# this counts trips AFTER the one-row-per-truck rule, exactly as the tonnage
# does. Measured over 69 batches since 1 September 2026: 66 agree to the lot,
# one is the gap above, and the two others are those two explained cases.
#
# The settle lag is for the same reason in reverse. A gate row can arrive
# late, so a batch still being despatched would flag and then un-flag itself.
# Nothing is judged until its last truck is a couple of days old.
_LAB_PLANT = "1200"

#: Days a batch's last truck must be in the past before a shortfall is
#: believed. Guards against a gate row that is merely late.
_LOT_GAP_SETTLE_DAYS = 2

_LOT_GAP_SQL = """
WITH lab AS (
    SELECT batch, COUNT(*) AS lots, SUM(actual_lot_quantity) AS lab_mt
      FROM (SELECT DISTINCT batch, lot_number, actual_lot_quantity
              FROM sap_odata_api.pp_quality_inspection
             WHERE plant = :plant
               AND batch IS NOT NULL AND TRIM(batch) <> ''
               AND actual_lot_quantity IS NOT NULL) x
     GROUP BY batch
), horizon AS (
    -- THE GATE TABLE'S HISTORY STARTS LATER THAN THE LAB'S. Its first mines
    -- trip is 1 April 2024; the lab goes back to 21 February. Two stacks were
    -- already being despatched when the feed began -- C243004850 and
    -- C243004934 -- and they read as 26 and 84 "missing" loads, 1,295 MT, for
    -- the plain reason that their earlier trucks were never loaded here at
    -- all. Judging only batches that started AFTER the table did removes
    -- both, and does it without a date written into the file that would rot
    -- if the feed were ever reloaded further back.
    SELECT MIN(gateoutdate) AS first_day
      FROM sap_odata_api.zsd_outbound_despatch
     WHERE customerno IN ('BAL', 'JABAMOYEE')
), gate AS (
    SELECT batch,
           COUNT(*)                                                  AS trips,
           SUM(CAST(NULLIF(TRIM(netweight), '') AS numeric(16,3)))   AS gate_mt,
           MAX(gateoutdate)                                          AS last_out,
           MIN(gateoutdate)                                          AS first_out
      FROM sap_odata_api.zsd_outbound_despatch
     WHERE customerno IN ('BAL', 'JABAMOYEE')
       AND batch IS NOT NULL AND TRIM(batch) <> ''
       AND {despatched}
       AND (COALESCE(weighbridge, '') = :wb
            OR COALESCE(transporter, '') LIKE :hauler)
       AND {one_truck}
     GROUP BY batch
)
SELECT g.batch, g.last_out, l.lots, g.trips,
       l.lots   - g.trips   AS lot_gap,
       l.lab_mt - g.gate_mt AS mt_gap
  FROM gate g
  JOIN lab  l ON l.batch = g.batch
 CROSS JOIN horizon h
 WHERE l.lots > g.trips
   AND g.first_out > h.first_day
   AND g.last_out <= CURRENT_DATE - CAST(:settle AS integer)
 ORDER BY g.last_out DESC
"""


_DUPLICATE_SQL = """
SELECT COUNT(*) AS groups, MAX(d) AS last_seen
  FROM (SELECT gateindate AS d
          FROM sap_odata_api.zsd_outbound_despatch
         GROUP BY gateindate, gateinno, vehicleno
        HAVING COUNT(*) > 1) x
"""

#: The screens whose tonnage and trip counts come off this feed.
_DESPATCH_SECTIONS = ("executive-summary", "mis", "amira", "intelligence")


def _despatch_integrity(pg: Session | None, today: date) -> list[dict[str, Any]]:
    """Reversed SAP documents still being counted as trucks.

    Postgres only: the delivery header lives in the feed and has no balcorpdb
    equivalent, so with the feed unreachable this answers "unknown" rather
    than guessing from the half of the evidence that is left.
    """
    if pg is None:
        return [{
            "key": "despatch_phantom_trips",
            "label": "Despatch: reversed SAP documents",
            "sections": list(_DESPATCH_SECTIONS),
            "status": UNKNOWN, "count": None, "tonnage": None,
            "detail": "The SAP feed is not reachable, so the delivery header "
                      "could not be read.",
            "note": "Needs the OData feed; balcorpdb holds no delivery header.",
            "items": [],
        }]

    out: list[dict[str, Any]] = []

    # -- reversed and never re-posted: the one that needs a person -----------
    try:
        rows = pg.execute(text(_PHANTOM_SQL),
                          {"lag": _HEADER_LAG_DAYS}).fetchall()
        cutoff = today - timedelta(days=_PHANTOM_WINDOW_DAYS)
        recent = [r for r in rows if _as_date(r.gateoutdate)
                  and _as_date(r.gateoutdate) >= cutoff]
        older = len(rows) - len(recent)
        tonnage = round(sum(float(r.mt or 0) for r in recent), 2)
        if recent:
            detail = (f"{len(recent)} gate record"
                      f"{'s' if len(recent) != 1 else ''} "
                      f"({tonnage:,.2f} MT) whose SAP delivery no longer "
                      f"exists and was never re-posted. Each is still counted "
                      f"as a trip.")
        elif older:
            detail = (f"None in the last {_PHANTOM_WINDOW_DAYS} days. "
                      f"{older} older case{'s' if older != 1 else ''} remain"
                      f"{'' if older != 1 else 's'} in the history and cannot "
                      f"be removed -- the feed never deletes a row.")
        else:
            detail = "No reversed deliveries are being counted as trips."
        out.append({
            "key": "despatch_phantom_trips",
            "label": "Despatch: reversed SAP documents",
            "sections": list(_DESPATCH_SECTIONS),
            "status": WARN if recent else OK,
            "count": len(recent), "older_count": older,
            "tonnage": tonnage,
            "detail": detail,
            "note": "A delivery reversed in SAP and never entered again leaves "
                    "its gate record behind for good. Nothing on the row marks "
                    "it, and deleting it in SAP does not reach us, so it has "
                    "to be found by asking whether the delivery still exists.",
            "items": [{
                "date": _d(_as_date(r.gateoutdate)) if _as_date(r.gateoutdate) else None,
                "gate_in": r.gateinno, "vehicle": r.vehicleno,
                "delivery_no": r.dn, "tonnage": float(r.mt or 0),
                "batch": (r.batch or "").strip() or None,
            } for r in recent[:20]],
        })
    except Exception:
        logger.warning("despatch phantom-trip check failed", exc_info=True)
        try:
            pg.rollback()
        except Exception:                                   # noqa: BLE001
            pass

    # -- reversed and re-posted: corrected in the reads, reported as evidence -
    try:
        row = pg.execute(text(_DUPLICATE_SQL)).fetchone()
        groups = int(row.groups or 0) if row else 0
        last = _as_date(row.last_seen) if row else None
        out.append({
            "key": "despatch_duplicate_trips",
            "label": "Despatch: reversed and re-posted deliveries",
            "sections": list(_DESPATCH_SECTIONS),
            "status": OK,
            "count": groups, "tonnage": None,
            "detail": (f"{groups} truck{'s' if groups != 1 else ''} held twice "
                       f"by the feed"
                       + (f", most recently {_d(last)}" if last else "")
                       + ". Corrected automatically wherever the figures are "
                         "read -- no action needed."),
            "note": "One gate-in is one truck. A delivery reversed and posted "
                    "again arrives as a second row under the same gate-in, and "
                    "the first never leaves; the reads keep the later one.",
            "items": [],
        })
    except Exception:
        logger.warning("despatch duplicate check failed", exc_info=True)
        try:
            pg.rollback()
        except Exception:                                   # noqa: BLE001
            pass

    # -- assayed, despatched, and never given a gate row ---------------------
    try:
        from app.services.despatch import MINES_HAULIER_PARAMS
        from app.services.sap_source import DESPATCHED, one_row_per_truck

        sql = _LOT_GAP_SQL.format(
            despatched=DESPATCHED.lower(),
            one_truck=one_row_per_truck("sap_odata_api.zsd_outbound_despatch"),
        )
        rows = pg.execute(text(sql),
                          {"plant": _LAB_PLANT,
                           "settle": _LOT_GAP_SETTLE_DAYS,
                           **MINES_HAULIER_PARAMS}).fetchall()
        cutoff = today - timedelta(days=_PHANTOM_WINDOW_DAYS)
        recent = [r for r in rows
                  if _as_date(r.last_out) and _as_date(r.last_out) >= cutoff]
        older = len(rows) - len(recent)
        loads = sum(int(r.lot_gap or 0) for r in recent)
        tonnage = round(sum(float(r.mt_gap or 0) for r in recent), 2)
        if recent:
            detail = (f"{loads} assayed load{'s' if loads != 1 else ''} "
                      f"({tonnage:,.2f} MT) across "
                      f"{len(recent)} stack{'s' if len(recent) != 1 else ''} "
                      f"{'has' if loads == 1 else 'have'} a lab lot but NO "
                      f"gate record, so the despatch figures are short by "
                      f"that much. The mine's own register will have "
                      f"{'it' if loads == 1 else 'them'}; SAP does not.")
        elif older:
            detail = (f"None in the last {_PHANTOM_WINDOW_DAYS} days. "
                      f"{older} older stack{'s' if older != 1 else ''} "
                      f"still short in the history.")
        else:
            detail = ("Every assayed load has a gate record. Lab lots and "
                      "gate trips agree on every stack.")
        out.append({
            "key": "despatch_missing_gate_rows",
            "label": "Despatch: assayed loads with no gate record",
            "sections": list(_DESPATCH_SECTIONS),
            "status": WARN if recent else OK,
            "count": loads, "older_count": older,
            "tonnage": tonnage,
            "detail": detail,
            "note": "The lab files one inspection lot per truck-load, from a "
                    "different system to the gate register. More lots than "
                    "trips on a stack means a load was weighed, assayed and "
                    "sent with no gate row behind it -- which no check on the "
                    "gate table alone could ever see, because a missing row "
                    "is not a wrong row. Give it to the SAP team with the "
                    "stack number; the gate-in it should sit on is the one "
                    "absent from the day's sequence.",
            "items": [{
                "date": _d(_as_date(r.last_out)) if _as_date(r.last_out) else None,
                "batch": (r.batch or "").strip() or None,
                "lab_lots": int(r.lots or 0),
                "gate_trips": int(r.trips or 0),
                "missing_loads": int(r.lot_gap or 0),
                "tonnage": round(float(r.mt_gap or 0), 3),
            } for r in recent[:20]],
        })
    except Exception:
        logger.warning("despatch missing-gate-row check failed", exc_info=True)
        try:
            pg.rollback()
        except Exception:                                   # noqa: BLE001
            pass

    return out


# ── What the breakdown register actually records ───────────────────────────
# MOVED HERE FROM THE WHY-WHY SECTION on 25 December 2026. It was never an
# analysis finding -- it is a statement about how completely a register is
# filled in, which is this page's subject and not Intelligence's.
#
# THE FIGURES CHANGE WITH THE MOVE, AND THAT IS THE POINT. On Why-Why the
# panel obeyed the dashboard's global date filter, so the same register read
# 20.5% "Operator named" over one month and 64.5% over its whole life. Data
# Health has no date picker and should not grow one: a column that is 100%
# filled this month and 30% filled overall is not a healthy column, and only
# the whole-register figure says so. So this reads the register END TO END.
#
# WHY IT CALLS INTO services/whywhy RATHER THAN WRITING ITS OWN SQL. Each
# percentage is a definition -- "filled" means not null, not blank and not a
# bare dash; "Duration" means greater than zero, not merely present. Restating
# those in a second place is how two screens come to disagree about one
# register. There is one definition and both screens use it.
def _register_completeness(mysql: Session) -> dict[str, Any] | None:
    """How completely the Why-Why breakdown register is filled in, end to end.

    Returns None rather than raising. The register lives in balmpicc on the
    shared MySQL server; it being unreachable must leave this panel absent,
    not take the freshness report down with it.
    """
    try:
        from app.services import whywhy as ww

        lo, hi = ww.data_extent(mysql)
        if lo is None or hi is None:
            return None
        recs = ww._records(mysql, lo, hi)
        if not recs:
            return None
        out = ww._completeness(recs)
        # The span is carried so the reader knows these percentages describe
        # the whole register and not the month they happen to be looking at.
        out["extent_from"] = lo.isoformat()
        out["extent_to"] = hi.isoformat()
        return out
    except Exception:                                   # noqa: BLE001
        logger.warning("breakdown-register completeness unavailable",
                       exc_info=True)
        return None


def get_data_health(mysql: Session, minehub: Session | None,
                    today: date | None = None) -> dict[str, Any]:
    """Every feed's freshness, plus a per-section roll-up.

    `minehub` may be None — the platform database is optional on a server and
    its absence must degrade to "unknown" for those four feeds rather than
    failing the whole report, or a VPN blip would take the health of the SAP
    feeds down with it.
    """
    today = today or date.today()

    by_source: dict[str, list[Feed]] = {}
    for f in FEEDS:
        by_source.setdefault(f.source, []).append(f)

    latest: dict[str, date | None] = {}
    #: Where each feed was ACTUALLY read, which for the SAP five is decided
    #: per request and so cannot be taken from the registry.
    read_from: dict[str, str] = {}
    for source, feeds in by_source.items():
        if source == SAPFEED:
            # Ask sap_source the same question its readers ask, so the report
            # describes the copy the screens are using rather than the copy
            # this file happens to name.
            from app.services.sap_source import _ready
            use_feed = minehub is not None
            if use_feed:
                try:
                    use_feed = _ready(minehub)
                except Exception:               # noqa: BLE001
                    use_feed = False
            if use_feed:
                db, probe_as = minehub, SAPFEED
                try:
                    minehub.execute(text(
                        "SET LOCAL search_path TO sap_odata_api, minehub, public"))
                except Exception:               # noqa: BLE001
                    logger.warning("could not set the feed search path; "
                                   "probing balcorpdb instead")
                    db, probe_as = mysql, MYSQL
            else:
                # The readers will fall back to balcorpdb, so the freshness
                # that matters is balcorpdb's.
                db, probe_as = mysql, MYSQL
        else:
            db = mysql if source == MYSQL else minehub
            probe_as = source
        if db is None:
            continue
        try:
            latest.update(_probe(db, probe_as, feeds))
            for f in feeds:
                read_from[f.key] = probe_as
        except Exception:
            logger.warning("freshness probe unavailable for %s", source,
                           exc_info=True)

    rows: list[dict[str, Any]] = []
    for f in FEEDS:
        last = _as_date(latest.get(f"{f.table}.{f.date_col}"))
        rows.append({
            "key": f.key, "label": f.label, "sections": list(f.sections),
            # The source actually probed. For the SAP five that is the feed
            # when it is up and balcorpdb when it is not -- the same choice
            # the readers made -- so the report never claims a freshness it
            # read somewhere else.
            "source": read_from.get(f.key, f.source),
            "table": f.table, "kind": f.kind,
            "note": f.note,
            # Who to chase, and what date this feed is held to. Both are
            # carried rather than inferred on the client: the rule lives here,
            # beside the registry that sets it.
            "origin": f.origin,
            "origin_label": ORIGIN_LABEL[f.origin],
            # A plan is judged on how far FORWARD it reaches, so neither
            # "yesterday" nor "today" describes it. Reporting the field's
            # default there would put a word on the screen that the rule does
            # not use.
            "expects": "ahead" if f.kind == PLAN else f.expects,
            **_assess(f, last, today),
        })

    by_key = {r["key"]: r for r in rows}
    sections: dict[str, Any] = {}
    for f in FEEDS:
        for s in f.sections:
            sections.setdefault(s, {"status": OK, "feeds": [], "stale_count": 0})
            sections[s]["feeds"].append(f.key)
    for s, v in sections.items():
        rs = [by_key[k] for k in v["feeds"]]
        v["status"] = _worst([r["status"] for r in rs])
        v["stale_count"] = sum(1 for r in rs
                               if r["status"] in (STALE, WARN, UNKNOWN))
        # Worst first, so a banner that shows only the top line shows the
        # thing most worth acting on.
        v["feeds"] = [r["key"] for r in
                      sorted(rs, key=lambda r: (-SEVERITY[r["status"]],
                                                -(r["days_behind"] or 0)))]

    # Integrity is reported ALONGSIDE freshness, not folded into it. A feed
    # can be perfectly up to date and still be counting a truck that was
    # reversed two years ago, and a section's freshness status must not go
    # amber because of it -- the two say different things to different people.
    integrity = _despatch_integrity(minehub, today)
    register = _register_completeness(mysql)

    return {
        "as_of": today.isoformat(),
        "expected_date": (today - timedelta(days=1)).isoformat(),
        "feeds": rows,
        "integrity": integrity,
        "register": register,
        "sections": sections,
        "unmonitored": UNMONITORED,
        "summary": {
            "total": len(rows),
            "ok": sum(1 for r in rows if r["status"] == OK),
            "warn": sum(1 for r in rows if r["status"] == WARN),
            "stale": sum(1 for r in rows if r["status"] == STALE),
            "unknown": sum(1 for r in rows if r["status"] == UNKNOWN),
            "integrity_warn": sum(1 for r in integrity
                                  if r["status"] in (WARN, STALE)),
        },
    }
