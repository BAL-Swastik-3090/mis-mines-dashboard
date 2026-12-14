"""The contribution rate AMIRA values lost chromium at — read, never typed.

AMIRA values lost chromium as the ORE it was, not as the metal it would have
become:

    chromium lost (MT)
      x 152/104                -> tonnes of Cr2O3 lost (stoichiometry, the
                                  inverse of the conversion that made it
                                  chromium in the first place)
      x cr2o3_value_per_t      -> Rs
      / 100,000                -> Rs. Lacs

IT USED TO GO THROUGH FERRO-CHROME -- divide by the FeCr grade, multiply by
(NSR - variable cost). That route priced a loss by assuming the furnace was
waiting on the ore and that every tonne of contained chromium reached the
metal. The mine sells and assays this material as the oxide, so the oxide
price is the one figure that is actually observed. Migration 186 added the
column; the three FeCr columns stay because they are what every figure filed
before it was computed from, and a report re-run over October has to be able
to say what it used.

All three of those lived as constants in services/amira.py, with a comment
saying NSR "will eventually want a source of its own, the way the IBM rate got
one in services/ibm_rates.py". This is that source, and it is deliberately the
same shape as ibm_rates.py — the problem is identical and the solution should
be recognisable.

WHICH PERIOD IS USED. The latest one effective on or before the month the
report ENDS in. A November report uses November's rate the day it is filed and
October's until then; a report run over a past month keeps that month's rate
however long ago it was, so a figure quoted in a meeting can be reproduced
afterwards. That is the whole reason this is a dated table rather than three
editable numbers — one current value would silently rewrite history.

THE MONTH, NOT THE DAY. The period is matched on the first of the month the
report ends in, so a rate filed mid-month applies to the whole of that month
rather than splitting it. A report is a month's accounting; a rate that
changed on the 14th would otherwise give two different values to two halves of
one Contribution figure, and there is no column on the screen to show that in.

WHAT IS NOT HERE. The 104/152 that converts Cr2O3 to Cr stays a constant in
amira.py. It is stoichiometry, not policy, and a form offering to change it
would let somebody move every Net Chromium figure on the screen with nothing
to show it had been touched.

WHEN MINEHUB IS UNREACHABLE. The last successfully read period is served and
marked stale, because these change at most monthly and a fifteen-minute-old
copy is still the right number. If none has ever been read, the rate comes
back unavailable and AMIRA reports no Contribution Loss at all. Nothing is
hard-coded as a fallback: a wrong rupee figure on a costing screen is worse
than a blank one, and the blank says why. This is the same judgement
ibm_rates.py makes, and it is the reason the old constants are NOT kept here
"just in case" — a fallback that silently differs from the table is how the
LCM went a month stale without anybody noticing.
"""
from __future__ import annotations

import logging
import time
from datetime import date
from typing import Any

from sqlalchemy import text

from app import minehub_db

logger = logging.getLogger(__name__)

# Rs -> Rs. Lacs. Here as well as in amira.py because the preview the entry
# screen shows has to be the same arithmetic the table runs, not a copy of it
# that can drift.
LAKH = 100_000.0

# Cr2O3 -> Cr. Stoichiometric: (2 x 52.00) / (2 x 52.00 + 3 x 16.00).
#
# DEFINED HERE, NOT IN amira.py, ONLY BECAUSE OF IMPORT DIRECTION. amira
# imports this module, so this is the one of the two that can hold it without
# a cycle; amira.py binds its own CR2O3_TO_CR to this name so there is exactly
# one definition. Both the report and the entry screen's preview need it, and
# two copies of a ratio is how one of them ends up a digit different from the
# other with nothing on either screen to show it.
CR2O3_TO_CR = 104.0 / 152.0

# A new period appears monthly at most, so re-reading on every request buys
# nothing and costs a round trip to another database on every page load.
CACHE_TTL = 15 * 60.0

# Keyed by the month asked for, because a report over August must not be served
# November's rate out of a cache warmed by the live page.
_cache: dict[date, tuple[dict, float]] = {}

MONTHS = ("January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December")

_PICK_SQL = text("""
    SELECT rate_id, effective_from, nsr_per_mt, variable_cost_per_mt,
           fecr_cr_content, cr2o3_value_per_t, note
      FROM minehub.mines_fecr_contribution_rate
     WHERE effective_from <= :upto
     ORDER BY effective_from DESC
     LIMIT 1
""")

_LIST_SQL = text("""
    SELECT rate_id, effective_from, nsr_per_mt, variable_cost_per_mt,
           fecr_cr_content, cr2o3_value_per_t, note, entered_by, entered_at,
           updated_by, updated_at
      FROM minehub.mines_fecr_contribution_rate
     ORDER BY effective_from DESC
""")


def _month_start(d: date) -> date:
    return d.replace(day=1)


def _describe(eff: date | None) -> str:
    if eff is None:
        return "Contribution rate unavailable — none filed, or minehub could not be read"
    return f"Contribution rate effective {MONTHS[eff.month - 1]} {eff.year}"


def _empty() -> dict:
    return {
        "nsr_per_mt": None,
        "variable_cost_per_mt": None,
        "contribution_per_mt": None,
        "fecr_cr_content": None,
        "cr2o3_value_per_t": None,
        "effective_from": None,
        "note": None,
        "source": _describe(None),
        "available": False,
        "stale": False,
    }


def _shape(row: Any) -> dict:
    nsr = float(row.nsr_per_mt)
    var = float(row.variable_cost_per_mt)
    return {
        "nsr_per_mt": nsr,
        "variable_cost_per_mt": var,
        # Derived, never stored. A stored contribution would be a third number
        # that can disagree with the two it comes from, and the disagreement
        # would be invisible.
        "contribution_per_mt": nsr - var,
        "fecr_cr_content": float(row.fecr_cr_content),
        # THE ONE TERM AMIRA NOW PRICES WITH. The three above are kept so an
        # older figure can still say what produced it.
        "cr2o3_value_per_t": float(row.cr2o3_value_per_t),
        "effective_from": row.effective_from.isoformat(),
        "note": row.note,
        "source": _describe(row.effective_from),
        "available": True,
        "stale": False,
    }


def _load(upto: date) -> dict:
    """Read the period in force at `upto`. Raises if minehub is down."""
    factory = minehub_db.SessionLocal
    if factory is None:
        raise RuntimeError("MineHub platform database is not configured.")
    with factory() as pg:
        row = pg.execute(_PICK_SQL, {"upto": upto}).first()
    return _shape(row) if row else _empty()


def rate_for(as_of: date) -> dict:
    """The contribution rate to value a report ending on `as_of`.

    Never raises. A minehub outage yields the last known period marked stale,
    or an unavailable rate if none was ever read.
    """
    key = _month_start(as_of)
    now = time.monotonic()

    hit = _cache.get(key)
    if hit and (now - hit[1]) < CACHE_TTL:
        return hit[0]

    try:
        payload = _load(key)
        _cache[key] = (payload, now)
        return payload
    except Exception as exc:
        if hit:
            logger.warning("Contribution rate refresh failed, serving %s: %s",
                           hit[0].get("effective_from"), exc)
            stale = {**hit[0], "stale": True,
                     "source": hit[0]["source"]
                               + " (last known — minehub unreachable)"}
            # Retry sooner than a full TTL rather than sitting on a stale copy.
            _cache[key] = (hit[0], now - (CACHE_TTL / 2))
            return stale
        logger.error("Contribution rate unavailable and nothing cached: %s", exc)
        return _empty()


def forget() -> None:
    """Drop the cache, because a rate was just filed or corrected.

    WITHOUT THIS THE ENTRY SCREEN LIES FOR FIFTEEN MINUTES. Somebody files
    November's rate, opens AMIRA, and sees October's — with no error, nothing
    in the log, and the form behind them showing the figure they just saved.
    They would file it again. Every write path calls this.
    """
    _cache.clear()


# ── the entry screen ────────────────────────────────────────────────────────
# Reads and writes through the SAME connection factory as above, so a period
# saved here is a period the next report reads. There is no second store.

def list_periods() -> list[dict]:
    """Every period, newest first, with who filed it and when."""
    factory = minehub_db.SessionLocal
    if factory is None:
        raise RuntimeError("MineHub platform database is not configured.")
    with factory() as pg:
        rows = pg.execute(_LIST_SQL).fetchall()
    out: list[dict] = []
    for r in rows:
        nsr = float(r.nsr_per_mt)
        var = float(r.variable_cost_per_mt)
        cr = float(r.fecr_cr_content)
        oxide = float(r.cr2o3_value_per_t)
        out.append({
            "rate_id": r.rate_id,
            "effective_from": r.effective_from.isoformat(),
            "nsr_per_mt": nsr,
            "variable_cost_per_mt": var,
            "contribution_per_mt": nsr - var,
            "fecr_cr_content": cr,
            "cr2o3_value_per_t": oxide,
            # What a tonne of lost chromium is worth in Rs. Lacs under this
            # period. Shown on the list because it is the only figure on the
            # screen a reader can check against AMIRA directly.
            #
            # PRICED THE WAY AMIRA PRICES IT, which since migration 186 is the
            # oxide route, not the ferro-chrome one. If this line and
            # _monetary_chromium_loss in amira.py ever stop agreeing, the
            # entry screen will promise a figure the report does not produce.
            "lacs_per_mt_chromium": (oxide / CR2O3_TO_CR) / LAKH,
            "note": r.note,
            "entered_by": r.entered_by,
            "entered_at": r.entered_at.isoformat() if r.entered_at else None,
            "updated_by": r.updated_by,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        })
    return out


def save_period(effective_from: date,
                nsr: float,
                variable_cost: float,
                cr_content: float,
                cr2o3_value: float,
                note: str | None,
                actor: str) -> dict:
    """Add a period, or correct the one already effective that day.

    ADD AND CORRECT ARE ONE OPERATION ON PURPOSE. effective_from is the key —
    a period IS its start date — so "file November" and "fix the November I
    filed yesterday" are the same statement about the same month. Two
    endpoints would mean the form had to know which it was doing, and the
    answer it guessed would be wrong exactly when somebody retyped a date.

    Correcting keeps entered_by/entered_at and stamps updated_by/updated_at,
    so a figure that changed says who changed it.
    """
    factory = minehub_db.SessionLocal
    if factory is None:
        raise RuntimeError("MineHub platform database is not configured.")
    with factory() as pg:
        row = pg.execute(text("""
            INSERT INTO minehub.mines_fecr_contribution_rate
                   (effective_from, nsr_per_mt, variable_cost_per_mt,
                    fecr_cr_content, cr2o3_value_per_t, note, entered_by)
            VALUES (:eff, :nsr, :var, :cr, :oxide, :note, :actor)
            ON CONFLICT (effective_from) DO UPDATE
               SET nsr_per_mt           = EXCLUDED.nsr_per_mt,
                   variable_cost_per_mt = EXCLUDED.variable_cost_per_mt,
                   fecr_cr_content      = EXCLUDED.fecr_cr_content,
                   cr2o3_value_per_t    = EXCLUDED.cr2o3_value_per_t,
                   note                 = EXCLUDED.note,
                   updated_by           = EXCLUDED.entered_by,
                   updated_at           = now()
            RETURNING rate_id, effective_from, nsr_per_mt,
                      variable_cost_per_mt, fecr_cr_content,
                      cr2o3_value_per_t, note,
                      (xmax <> 0) AS replaced
        """), {"eff": effective_from, "nsr": nsr, "var": variable_cost,
               "cr": cr_content, "oxide": cr2o3_value,
               "note": note, "actor": actor}).first()
        pg.commit()

    forget()
    out = _shape(row)
    # xmax is non-zero on a row this statement UPDATED rather than inserted —
    # the only way to tell which branch of the upsert ran, and the screen says
    # "added" or "corrected" from it rather than guessing.
    out["replaced"] = bool(row.replaced)
    return out


def delete_period(effective_from: date) -> bool:
    """Remove a period. Returns False if there was none that day.

    Here because a period filed against the wrong month cannot be fixed by
    editing — the date IS the key, so correcting it means removing the wrong
    one. Deleting shifts every report in the months it covered back onto the
    period before it, which is why the screen asks first and names the months.
    """
    factory = minehub_db.SessionLocal
    if factory is None:
        raise RuntimeError("MineHub platform database is not configured.")
    with factory() as pg:
        n = pg.execute(text("DELETE FROM minehub.mines_fecr_contribution_rate "
                            "WHERE effective_from = :eff"),
                       {"eff": effective_from}).rowcount
        pg.commit()
    forget()
    return bool(n)
