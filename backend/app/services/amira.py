"""AMIRA accounting — chromium followed along the chain, stage by stage.

WHAT THIS ANSWERS. Ore is weighed four or five times between the block model
and the furnace, and every weighing disagrees slightly with the one before it.
A tonne is not the unit that matters, though: what the business sells is the
chromium inside the tonne, so the reconciliation is done on CONTAINED CHROMIUM
and the gap between two stages is read as metal lost rather than tonnes lost.

    Net Chromium (MT) = Ore Qty x (1 - Moisture%) x Cr2O3% x 104/152

The 104/152 converts Cr2O3 to Cr: two chromium atoms at 52 against the whole
molecule at 2x52 + 3x16. It is chemistry, not a tuning factor, and must not be
"calibrated". Moisture comes off first because every assay in this chain is
reported on a dry basis while every weighbridge figure is wet.

    Chromium Loss  = Net Chromium at the previous stage - at this one
    Contribution   = Chromium Loss x CONTRIBUTION_RATE

Reproduces the mine's own workbook to the decimal. On its April 2026 sheet:
Block Model 4,353 / ROM 3,566 / ROM Stack 3,639 / Despatch 3,604 / Plant 3,572,
and this formula returns 4,353.1 / 3,566.1 / 3,639.5 / 3,604.1 / 3,572.1.

── PHASE 1: FOUR STAGES OF SEVEN ──────────────────────────────────────────────
Block Model, ROM, Mines Despatch and Plant Receipt are built. The other three
are declared
here, in chain order, and returned UNAVAILABLE rather than left out, because
the shape of the table is the point — a reader has to see that the chain starts
at the block model even while those cells are empty.

They are empty for reasons, not oversight:

  ROM Stack        the stack tonnage is not held anywhere as a period figure,
                   and the sheet's own ROM row is this stack figure copied
                   across -- see the note above _ROM_SQL.
  Closing Stock    mines_stock_entry now runs to date, but it holds TONNAGE
                   ONLY -- no Cr2O3 and no moisture -- so a stock column could
                   carry a weight and never a Net Chromium, and the chain
                   would step over it anyway. Blocked on an assay, not a date.
  Production + CS  derived from the two above.

Block Model and ROM are the exceptions and read minehub.mines_rom_entry, the
mine's own day-wise analysis -- the two halves of one row, geology's and
production's. BLOCK MODEL CARRIES A GRADE AND NO TONNAGE OF ITS OWN: the model
is Surpac output and has never been loaded here, so the tonnage and moisture
printed in that column are ROM's, which is what its grade was weighted by in
the first place. See _block_model().

ROM's own figures are tonnage, grade and the lab's daily composite moisture.
A characteristic is reported only if EVERY sample in the period carries it, so
one day the lab is silent on keeps the column blank rather than quietly
averaging the days it did reach.

── WHY IT READS get_quality_e2e RATHER THAN THE TABLES ───────────────────────
The despatch and plant figures already exist, assayed and consignment-matched,
behind the End-to-End Quality section. Going back to zsd_outbound_despatch and
qm_quality_control here would mean a second implementation of the same four
filters, and the first time one of them was changed the two screens would quote
different tonnages for the same month with nothing to say which was right.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.cob import get_cob_summary
from app.services import fecr_rates
from app.services.quality_e2e import get_quality_e2e, totals_by_stream

logger = logging.getLogger(__name__)

# Cr2O3 -> Cr. Stoichiometric: (2 x 52.00) / (2 x 52.00 + 3 x 16.00).
CR2O3_TO_CR = 104.0 / 152.0

# ── CONTRIBUTION, AS THE WORKBOOK COMPUTES IT ────────────────────────────────
# Summary!D10 is  =(D9/0.6) * Contribution!$E$3 / 10^5 , and Contribution!E3 is
# =E1-E2, NSR minus variable cost. So the chain is NOT a rate per MT of
# chromium; it goes through the ferrochrome that chromium would have become:
#
#     chromium lost (MT)
#       / 0.60                 -> MT of ferrochrome not produced (HC FeCr is
#                                 60% Cr, so a tonne of metal needs 0.6 t of Cr)
#       x 45,000 Rs/MT         -> contribution forgone on that metal
#       / 100,000              -> expressed in Rs. Lacs
#
# It happens to reduce to "chromium loss x 0.75", and an earlier version of this
# file was written that way. That number is right and tells you nothing: the
# moment NSR moves it is wrong, and nobody reading 0.75 could see which of the
# three inputs had changed. Kept as the workbook's own three terms.
#
# HARD-CODED FOR NOW, AT THE MINE'S INSTRUCTION, and named so the day they move
# is a one-line change here rather than a hunt for a magic number. NSR is a
# market price and will eventually want a source of its own, the way the IBM
# rate got one in services/ibm_rates.py.
# THESE THREE ARE NO LONGER CONSTANTS. They come from
# minehub.mines_fecr_contribution_rate, effective-dated, through
# services/fecr_rates.py -- the source the paragraph above said NSR would
# eventually want. A report uses the period in force in the month it ends in,
# so a past month reproduces instead of being silently repriced.
#
# NOTHING IS KEPT HERE AS A FALLBACK, deliberately. The values that used to
# sit here are the seed row in migration 143, so the day it is applied every
# figure on the screen is unchanged to the paisa. A second copy here would be
# a number that can disagree with the table while looking authoritative --
# which is precisely how the IBM rates in lcm.py went a month stale without
# anybody noticing. If no period can be read, Contribution Loss is blank and
# the screen says why.

# Rs -> Rs. Lacs, the 10^5 in the formula.
LAKH = 100_000.0

# -- ROM, OFF THE MINE'S OWN DAY-WISE ANALYSIS -------------------------------
# minehub.mines_rom_entry -- one row per sample, filed shift by shift from the
# "ENTRY DAYWISE ROM" screen (migration 132). The period's tonnage is the sum
# of its rows and the grade is the tonnage-weighted mean of them; neither is
# stored, here or anywhere, so no total can disagree with its parts.
#
# -- WHY IT NO LONGER READS SAP ----------------------------------------------
# It used to read PLANT 1200 / STORAGE_LOCATION 'ROM1' in pp_quality_inspection
# -- one inspection lot per day, LOT_QUANTITY as the tonnage and the CR2O3
# characteristic as the grade. That is the LAB's record of what it tested. This
# is the MINE's record of what it dug, shift by shift and face by face, and the
# mine asked for its own.
#
# The two were never the same number, and neither is the workbook's. Summary!D5
# is 'APRIL-26 Details'!F113 and F5 is =AC5 -- the ROM STACK's FSQ -- so the
# sheet's ROM tonnage is the stack tonnage copied across and its Cr2O3 is
# weighted by shift quantity rather than by lot. April 2026 reads 13,265.54 @
# 43.7693 in the sheet against ROM1's 13,976.00 @ 44.0113. Which of the three a
# reader wants is a question for the business; this one answers "what the mine
# filed", and that is a figure somebody owns and can correct on screen.
#
# MOISTURE WILL READ BLANK, AND THAT IS NOT A FAULT. The entry form carries a
# %MOISTURE box and nobody fills it. Null means nobody measured it, which is
# not the same as dry -- so Net Chromium stays blank with it rather than being
# computed off an assumed figure. The day the mine starts entering moisture,
# both fill in on their own and nothing here has to change.
_ROM_SQL = text("""
    SELECT
        COUNT(*)    AS samples,
        SUM(qty_mt) AS ore_qty,
        SUM(CASE WHEN cr2o3_pct    IS NOT NULL THEN 1 ELSE 0 END) AS n_cr2o3,
        SUM(CASE WHEN moisture_pct IS NOT NULL THEN 1 ELSE 0 END) AS n_moisture,
        SUM(CASE WHEN cr2o3_pct IS NOT NULL THEN qty_mt * cr2o3_pct END)
          / NULLIF(SUM(CASE WHEN cr2o3_pct IS NOT NULL THEN qty_mt END), 0)
            AS cr2o3,
        SUM(CASE WHEN moisture_pct IS NOT NULL THEN qty_mt * moisture_pct END)
          / NULLIF(SUM(CASE WHEN moisture_pct IS NOT NULL THEN qty_mt END), 0)
            AS moisture,
        -- THE BLOCK HALF, WEIGHTED BY THE SAME TONNAGE. See _block_model().
        SUM(CASE WHEN block_cr2o3_pct IS NOT NULL THEN 1 ELSE 0 END) AS n_block,
        SUM(CASE WHEN block_cr2o3_pct IS NOT NULL THEN qty_mt * block_cr2o3_pct END)
          / NULLIF(SUM(CASE WHEN block_cr2o3_pct IS NOT NULL THEN qty_mt END), 0)
            AS block_cr2o3
      FROM minehub.mines_rom_entry
     WHERE on_date BETWEEN :frm AND :to
""")


def _mine_entry(frm: date, to: date) -> dict[str, dict[str, float | None]]:
    """The two stages the mine files itself: {"block_model": .., "rom": ..}.

    ONE QUERY FOR BOTH. They are two halves of one row -- production files the
    left, geology the right -- so reading them separately would mean two
    sessions and two scans of the same rows to produce figures that must agree
    about which rows exist. A stage with nothing to show is an empty dict.

    Below, for the ROM half:

    A CHARACTERISTIC IS REPORTED ONLY IF EVERY SAMPLE CARRIES IT. Weighting
    across whichever rows happen to have been measured, and presenting that as
    the period's figure, is how a grade quietly becomes a sample of itself.
    Moisture is the live case and reads blank for exactly that reason.

    IT OPENS ITS OWN SESSION rather than using the one it was handed. That one
    is MySQL, and this table exists only in minehub with no MySQL counterpart
    to fall back to -- so there is nothing for sap_source to route. An
    unreachable minehub means the ROM stage is unsourced, which is what the
    empty dict says, and the table keeps the shape of the chain regardless.
    """
    try:
        from app.minehub_db import SessionLocal
        if SessionLocal is None:
            return {}
        pg = SessionLocal()
    except Exception:                                       # noqa: BLE001
        logger.warning("minehub unavailable for the mine's own stages",
                       exc_info=True)
        return {}
    try:
        r = pg.execute(_ROM_SQL, {"frm": frm, "to": to}).first()
    except Exception:                                       # noqa: BLE001
        logger.warning("the mine's own stages could not be read", exc_info=True)
        return {}
    finally:
        pg.close()

    if not r or not r.samples:
        return {}
    full = lambda n: n is not None and int(n) == int(r.samples)  # noqa: E731
    rom = {
        "ore_qty": float(r.ore_qty) if r.ore_qty is not None else None,
        "cr2o3": float(r.cr2o3) if full(r.n_cr2o3) and r.cr2o3 is not None else None,
        "moisture": (float(r.moisture)
                     if full(r.n_moisture) and r.moisture is not None else None),
    }
    return {"block_model": _block_model(r, full, rom), "rom": rom}


def _block_model(r, full, rom: dict) -> dict[str, float | None]:
    """The block model's grade for the period, on ROM's tonnage and moisture.

    ── THE TONNAGE AND MOISTURE SHOWN HERE ARE ROM'S, AND SAY SO ────────────
    The block model is Surpac output and carries no tonnage into this platform
    -- mines_geology_block_sample_analysis holds grade and nothing else, and
    the model itself has never been loaded. What the mine files against a ROM
    sample is the block's GRADE for the ground that sample came out of, not a
    reserve figure.

    So the tonnage in this column is not the model's. It is the ROM tonnage
    the grade was already weighted by, four paragraphs down, and the moisture
    is the ROM moisture that tonnage was measured with. They are PRINTED, at
    the mine's instruction (24 Nov 2026), because the Net Chromium below them
    is computed from them and a reader cannot check a figure against cells
    that are blank. The footnote carries the warning the blank cells used to:
    this is not a reserve, and the model has not been reconciled against
    production.

    MOISTURE IS ROM'S, AND MUST BE. The (1 - moisture) term converts a WET
    weighbridge tonnage to a dry one, because every assay in this chain is
    dry-basis. The tonnage here IS ROM's wet tonnage, so it needs ROM's
    moisture taken off it. Treating the model as dry and passing 0 does not
    describe an in-situ reserve -- it leaves November's 11.35% of water in the
    tonnage and prints 416 MT of it as chromium, which then shows up as a
    369 MT "loss" that is entirely water. The model having no moisture of its
    own is not a reason to apply none.

    ── WHAT THE RESULTING LOSS MEANS, AND WHAT IT DOES NOT ──────────────────
    Both sides carry the same tonnage and the same moisture, so everything
    cancels but the grade: this is a GRADE variance, the thing the entry
    screen already prints as "Block model 42.74 vs ROM 33.55". It is NOT the
    mine workbook's Block Model loss, which also carries whatever tonnage the
    model promised and the mine did not dig. Back-solving the April sheet
    (Block Model 4,353.1 against ROM 3,566.1 on 13,265.54 MT @ 43.7693) needs
    either a block grade of 47.96% or a block tonnage near 16,193 MT, and
    nothing here can say which. So this figure is the grade half only, and it
    will move -- probably a long way -- the day Surpac tonnage is loaded.

    ── WHY THE ROM TONNAGE IS STILL THE WEIGHT ──────────────────────────────
    A grade on its own cannot be averaged across a period: 51.80% won off 120
    MT and 43.39% won off 710 MT are not two equal opinions about November. The
    only tonnage that exists for the ground each block figure describes is the
    ROM that came out of it, so that is the weight -- the same weight, row for
    row, that produces the ROM column's own Cr2O3. The two columns are then
    comparable by construction, and the difference between them is the thing a
    reader is here to see: what the model said the ground held against what
    came off it.

    ── AND IT IS REPORTED ONLY IF EVERY SAMPLE CARRIES IT ───────────────────
    The block half is filled by geology, after the fact and separately, so a
    period part-filled is the normal state rather than an error. Weighting
    across whichever rows geology has reached, and printing that as the
    month's block grade, would move the figure every time somebody filed one
    more row -- and move it most while the sample is smallest. The same rule
    that keeps a half-measured moisture out of the ROM column keeps a
    half-filled block model out of this one.
    """
    if not full(r.n_block) or r.block_cr2o3 is None:
        return {}
    grade = float(r.block_cr2o3)
    return {
        # ROM's, both of them -- see above. Shown rather than blank so that the
        # Net Chromium under them can be checked against the cells that made
        # it, which is the rule every other stage in this table already keeps.
        "ore_qty": rom.get("ore_qty"),
        "cr2o3": grade,
        "moisture": rom.get("moisture"),
    }


# The chain, in the order ore physically moves through it. Order is load-bearing
# twice over: the loss at each stage is measured against the one before it, and
# the table is read left to right as a journey.
STAGES: tuple[tuple[str, str], ...] = (
    ("block_model",   "Block Model"),
    ("rom",           "ROM"),
    ("rom_stack",     "ROM Stack"),
    ("mine_despatch", "Mines Despatch"),
    ("plant_receipt", "Plant Receipt"),
)

# MINES CLOSING STOCK AND PRODUCTION + CLOSING STOCK ARE NOT HERE, at the
# mine's instruction (28 Nov 2026). They are in the mine's own workbook and
# they belong in this chain; they are left out because mines_stock_entry holds
# a tonnage and nothing else -- no Cr2O3, no moisture -- so the columns could
# only ever have shown a weight and never a contained chromium. They go back
# the day stock carries an assay, and the loss rule needs no change when they
# do: every stage already measures against the last column that has a figure.
BUILT = ("block_model", "rom", "rom_stack", "mine_despatch", "plant_receipt")

#: The grade bands the mine's own royalty classes use, from the Contribution
#: sheet of its accounting workbook. Kept because the stack table is banded on
#: them by migration 140 and anything reading a stack's material_type should be
#: able to see where the letters come from. NOT used to decide what is COB:
#: concentrate is a product, and is recorded.
HG_FLOOR_CR2O3 = 52.0
MG_FLOOR_CR2O3 = 40.0

# ── THE SECOND CHAIN: COB ───────────────────────────────────────────────────
# The mine keeps two balances side by side, not one. Ore (HG and MG together)
# runs the chain above. Low-grade ore leaves it at the stack, feeds the COB
# plant, and comes back as concentrate -- a different product with its own
# tonnage, assay and losses.
#
# Until 27 Nov 2026 the concentrate was inside the ore chain: the quality
# service reads inspection plants 1200 AND 1210 and AMIRA took the combined
# total, so on April 2026 Mines Despatch read 3,928.40 MT of contained
# chromium where the mine's sheet says 3,604.46 -- the 323.94 difference being
# that month's COB despatch.
#
# TAILINGS IS NOT A STAGE HERE. It was built and then removed at the mine's
# instruction (28 Nov 2026). The data exists -- pp_production at plant 1210
# for the tonnage, the mine lab's C.tailing samples for the grade -- but
# tailings carries no moisture reading anywhere, and it is a branch off the
# chain rather than a link in it, so its loss could not be measured against
# the column to its left.
COB_STAGES: tuple[tuple[str, str], ...] = (
    # SHARED WITH THE ORE CHAIN, and the same figures to the decimal. The block
    # model covers the whole deposit and ROM is everything the mine excavated,
    # all grades together -- the two products do not exist separately yet.
    ("block_model",    "Block Model"),
    ("rom",            "ROM"),
    # WHERE THE TWO PART COMPANY. Every column from here on is COB's own.
    ("rom_stack",      "ROM Stack"),
    ("cob_feed",       "COB Feed"),
    ("cob_production", "COB Production"),
    ("mine_despatch",  "Mines Despatch"),
    ("plant_receipt",  "Plant Receipt"),
)

COB_BUILT = ("block_model", "rom", "rom_stack", "cob_feed",
             "cob_production", "mine_despatch", "plant_receipt")

# THE COB BALANCE STARTS AT THE STACK, NOT AT THE BLOCK MODEL. Block Model and
# ROM are shown for context and take no part in this chain's losses: the step
# out of ROM is a SPLIT, not a loss -- the ore that did not go to the plant
# went to despatch, and counting it as metal lost here would both be wrong and
# double-count the ore chain, which already measures it.
#
# Without this the arithmetic is not slightly off, it is absurd: with the
# middle of the chain unsourced the baseline would carry from ROM straight to
# COB Feed and report the whole mine's production as this chain's loss.
# WHERE THE COB CHAIN STARTS COUNTING. None means "at the first stage", so
# every column is differenced from the one before it, Block Model and ROM
# included.
#
# IT WAS "rom_stack" UNTIL 2 DEC 2026, and the reason it was is still true:
# the step out of ROM into the COB stream is a SPLIT, not a loss. November's
# ROM held 5,597 Mt of contained chromium, of which 368 Mt was stacked for the
# COB plant and the rest went to the ore chain -- where it is already counted,
# despatched and sold. Differencing ROM against ROM Stack here books that
# ~5,229 Mt as chromium the COB plant lost: Rs 39.2 crore in one cell, and the
# same tonnage then appears as sold in the Ore table and as lost in this one.
# The mine's own AMIRA workbook carries the COB Stack figures and leaves that
# row's loss cells blank for exactly this reason.
#
# The mine was shown those figures and asked for the cells filled anyway, so
# they are filled. READ THE COB TOTAL WITH THAT IN MIND: it is dominated by
# the split, not by plant performance. The losses from COB Feed rightward are
# the ones that measure the plant.
#
# To put it back, set this to "rom_stack" -- nothing else needs changing.
COB_CHAIN_FROM = None

# Shown as "shared with Ore" because they are -- the two products do not exist
# separately until after ROM. This is now a LABEL ONLY and no longer decides
# whether a stage counts; see _build_chain.
COB_SHARED = ("block_model", "rom")

# A NOTE FOR WHOEVER SOURCES THE REST. The ore chain measures every loss against
# the last stage that carries a figure, and the COB chain in the workbook does
# NOT do that uniformly: COB Stack and COB Closing Stock are left blank, Mines
# Despatch is measured against COB Stack rather than against the column to its
# left, and Tailings reports 178.48 MT on April where "previous stage minus this
# one" gives something else entirely. With only the two despatch stages built,
# the rule here and the rule in the sheet agree -- April's Plant Receipt loss
# comes out at 5.36 MT either way. They stop agreeing the moment a middle stage
# arrives, so ask the mine for the intended baseline BEFORE building one.


def _net_chromium(ore_qty: float | None,
                  cr2o3: float | None,
                  moisture: float | None) -> float | None:
    """Contained chromium, MT. None if any term is missing.

    All three terms are required and none is defaulted. A missing moisture
    silently treated as zero would overstate the metal by a tenth and the error
    would then propagate into the loss at the NEXT stage as well, where it would
    look like a real loss rather than a missing input.
    """
    if ore_qty is None or cr2o3 is None or moisture is None:
        return None
    return ore_qty * (1.0 - moisture / 100.0) * (cr2o3 / 100.0) * CR2O3_TO_CR


def _contribution(cr_loss: float | None,
                  rate: dict[str, Any]) -> float | None:
    """Rs. Lacs of contribution forgone on `cr_loss` MT of chromium.

    Summary!D10 verbatim: (loss / 0.6) x 45,000 / 10^5 — except that the 0.6
    and the 45,000 are now the period's, not the file's. Sign is carried
    through, so a stage that GAINED chromium shows a negative contribution
    loss rather than being clamped at zero — the workbook prints that as
    (55.07) and the Total column depends on it being signed.

    NO RATE MEANS NO FIGURE. If no period could be read the cell is blank, the
    same as a missing moisture leaves Net Chromium blank: an unpriced loss
    priced at the last number somebody happened to hard-code is worse than one
    the screen admits it cannot price.
    """
    if cr_loss is None or not rate.get("available"):
        return None
    content = rate["fecr_cr_content"]
    if not content:
        return None
    return (cr_loss / content) * rate["contribution_per_mt"] / LAKH


def _round(v: float | None, places: int = 2) -> float | None:
    return None if v is None else round(v, places)


def _weighted(rows: list[dict], value_key: str, qty_key: str) -> float | None:
    """A tonnage-weighted average, over the days that carry both terms.

    NOT the plain mean the COB screen prints. That screen answers "what was the
    grade like this month"; this one multiplies the grade by a tonnage, and a
    day that treated 12 MT must not pull the month as hard as one that treated
    300. On November 2026 the two differ by about a tenth of a per cent on the
    feed -- small, and it compounds through three stages into the contained
    chromium that the money is computed from.
    """
    pairs = [(r[value_key], r[qty_key]) for r in rows
             if r.get(value_key) is not None and r.get(qty_key)]
    total = sum(q for _, q in pairs)
    if not total:
        return None
    return sum(v * q for v, q in pairs) / total


def _cob_plant(db: Session, frm: date, to: date,
               ) -> dict[str, dict[str, float | None]]:
    """The two stages inside the COB plant: the feed, and the concentrate.

    READ THROUGH services/cob.py, NOT BY QUERYING SAP AGAIN. The COB Plant
    section already resolves these -- consumption and production movements at
    plant 1210, the plant's own Cr2O3 and moisture, and the mine lab's feed
    moisture. Two readings of the same thing would eventually disagree, and
    the screen that disagreed would be this one.

    EACH TERM COMES FROM THE SOURCE THAT HAS IT, which is not always the same
    source, and the screen says so rather than implying one lab:

        quantity   SAP, pp_production at plant 1210. Both movements, so the
                   tonnage in equals the tonnage out by construction.
        Cr2O3      SAP, pp_quality_inspection. The two labs agree on grade to
                   about a tenth; SAP is the system of record and is the one
                   that can be weighted by the day's tonnage.
        moisture   SAP for the concentrate -- 2,109 lots across the year and
                   the only source that has it at all, the mine lab recording
                   a literal zero on 826 of its 862 concentrate samples.
                   THE MINE LAB for the feed, because SAP's does not survive
                   the plant's mass balance: see _get_lab_feed_moisture.
    """
    cob = get_cob_summary(db, frm, to)
    rows = cob.get("rows") or []

    return {
        "cob_feed": {
            "ore_qty":  cob.get("mtd_feed_actual") or None,
            "cr2o3":    _weighted(rows, "input_cr2o3", "feed_actual"),
            "moisture": _weighted(rows, "feed_moisture_lab", "feed_actual"),
        },
        "cob_production": {
            "ore_qty":  cob.get("mtd_cob_actual") or None,
            "cr2o3":    _weighted(rows, "output_cr2o3", "cob_actual"),
            "moisture": _weighted(rows, "output_moisture", "cob_actual"),
        },
    }


_STACK_SQL = text("""
    -- ORE: an assembly of parcels, so its figures are built from its lines.
    SELECT 'ore' AS stream,
           SUM(l.qty_mt)                                          AS ore_qty,
           SUM(l.cr2o3_pct * l.qty_mt) / NULLIF(SUM(l.qty_mt), 0) AS cr2o3,
           SUM(l.moisture_pct * l.qty_mt)
             FILTER (WHERE l.moisture_pct IS NOT NULL)
             / NULLIF(SUM(l.qty_mt) FILTER (WHERE l.moisture_pct IS NOT NULL), 0)
                                                                  AS moisture,
           count(*)                                               AS lines,
           count(*) FILTER (WHERE l.moisture_pct IS NULL)         AS no_moisture,
           -- Never imputed on the ore side: a line either inherits its
           -- parcel's moisture or has no parcel, and one that has none is
           -- shifting material, which is not ROM and must not borrow ROM's.
           0                                                      AS imputed
      FROM minehub.mines_rom_stack_line l
      JOIN minehub.mines_rom_stack s ON s.stack_id = l.stack_id
     WHERE s.created_on BETWEEN :frm AND :to
       AND s.material_type IN ('HG', 'MG', 'LG')
    UNION ALL
    -- COB: stacked ROM awaiting the plant. It has no lines -- no production
    -- date, no shift, no parcel -- so the stack itself carries the figures,
    -- and they are summed and weighted across the stacks of the window.
    --
    -- MOISTURE FALLS BACK TO THE DAY'S ROM SAMPLING, at the mine's
    -- instruction (2 Dec 2026), and for the reason an ore stack never needs
    -- to: an ore line INHERITS moisture from the ROM parcel behind it, and
    -- does so on all 46 lines that have one, while all 19 without a parcel
    -- have no moisture either. A COB stack has no parcel by rule, so there is
    -- nothing to inherit from and the box is left empty at the stockpile.
    -- Since a COB stack is itself stacked ROM, the ROM sampled the day it was
    -- built is the same material, and that is the figure used.
    --
    -- IT IS AN IMPUTATION AND IT IS NOT STORED. The stack's own column stays
    -- null until somebody measures it, exactly as the ratio is never stored;
    -- a derived number written into the table is free to disagree with what
    -- it came from, and worse, reads as a measurement. `imputed` counts the
    -- stacks standing on it so the screen can say so.
    --
    -- THE SECOND FALLBACK IS NOT COSMETIC. Stack 4441 was built on 19 Nov,
    -- which has no ROM parcels at all -- the confirmed no-production gap --
    -- so the day gives nothing and the window's own ROM moisture stands in.
    -- Without it a quarter of November's stacked tonnage would carry none.
    SELECT 'cob' AS stream,
           SUM(s.qty_mt)                                          AS ore_qty,
           SUM(s.cr2o3_pct * s.qty_mt) / NULLIF(SUM(s.qty_mt), 0) AS cr2o3,
           SUM(COALESCE(s.moisture_pct, d.day_m, w.win_m) * s.qty_mt)
             FILTER (WHERE COALESCE(s.moisture_pct, d.day_m, w.win_m) IS NOT NULL)
             / NULLIF(SUM(s.qty_mt)
                 FILTER (WHERE COALESCE(s.moisture_pct, d.day_m, w.win_m)
                               IS NOT NULL), 0)                   AS moisture,
           count(*)                                               AS lines,
           count(*) FILTER (WHERE COALESCE(s.moisture_pct, d.day_m, w.win_m)
                                  IS NULL)                        AS no_moisture,
           count(*) FILTER (WHERE s.moisture_pct IS NULL
                              AND COALESCE(d.day_m, w.win_m) IS NOT NULL)
                                                                  AS imputed
      FROM minehub.mines_rom_stack s
      -- The day the stack was built, weighted by parcel tonnage, which is how
      -- every other weighted assay on this screen is taken.
      LEFT JOIN LATERAL (
          SELECT SUM(e.moisture_pct * e.qty_mt)
                 / NULLIF(SUM(e.qty_mt), 0) AS day_m
            FROM minehub.mines_rom_entry e
           WHERE e.on_date = s.created_on
      ) d ON TRUE
      LEFT JOIN LATERAL (
          SELECT SUM(e.moisture_pct * e.qty_mt)
                 / NULLIF(SUM(e.qty_mt), 0) AS win_m
            FROM minehub.mines_rom_entry e
           WHERE e.on_date BETWEEN :frm AND :to
      ) w ON TRUE
     WHERE s.created_on BETWEEN :frm AND :to
       AND s.material_type = 'COB'
""")


def _rom_stack(frm: date, to: date) -> dict[str, dict[str, float | None]]:
    """What was stacked in the period, split into the two chains.

    SPLIT ON THE STACK'S OWN material_type, since migration 140. Until then
    there was no such column and the split was inferred from the assay -- a
    stack under 40% Cr2O3 was read as COB's. That was wrong in both
    directions: the mine's COB stack 4441 assays 37.47%, which the rule banded
    as LOW GRADE ORE, and a genuinely low-grade ore stack would have been
    banded as concentrate. COB is a PRODUCT, not a position on the grade
    scale, and is now recorded rather than guessed.

    LG IS IN THE ORE CHAIN, and the reason is worth keeping because the
    opposite was coded here first. "LG goes to COB" is a ROUTING RULE AT THE
    PIT -- it decides which way a truck of low-grade material turns, and it
    stops applying the moment that material is weighed onto a stack (the
    mine, 3 Dec 2026). After that a stack is a stack. An LG stack is ore
    stacked, is listed in the mine's own ROM STACK sheet alongside the HG and
    MG blocks, and is counted in this chain with them.

    Counting it nowhere -- which is what this did until 3 Dec 2026 -- lost
    2,981.38 MT from August, 1,384.21 from September and 2,067.03 from
    October, and made the ore chain's Mines Despatch read NEGATIVE for
    November: more contained chromium was leaving than the chain had ever
    recorded as stacked. A loss that cannot be negative going negative is the
    tell that a stream is missing, not that despatch is wrong.

    Dated on the STACK's creation date, not on the production dates of the
    lines inside it: a stack built in November out of October's ROM belongs to
    November's stacking, which is what this column counts.

    Moisture is weighted over the lines that carry one. Unlike ROM -- where a
    day the lab was silent on blanks the whole period -- a stack is a physical
    heap whose tonnage is known either way, so a partly measured stack reports
    what it measured. The count without one is logged.
    """
    try:
        from app.minehub_db import SessionLocal
        if SessionLocal is None:
            return {}
        pg = SessionLocal()
    except Exception:                                       # noqa: BLE001
        logger.warning("minehub unavailable for the ROM stack stage",
                       exc_info=True)
        return {}
    try:
        rows = pg.execute(_STACK_SQL, {"frm": frm, "to": to}).mappings().all()
    except Exception:                                       # noqa: BLE001
        logger.warning("the ROM stack stage could not be read", exc_info=True)
        return {}
    finally:
        pg.close()

    out: dict[str, dict[str, float | None]] = {}
    for r in rows:
        if r["ore_qty"] is None:
            continue                       # no stack of that material yet
        if r["no_moisture"]:
            logger.info("ROM stack %s: %s of %s carry no moisture",
                        r["stream"], r["no_moisture"], r["lines"])
        if r["imputed"]:
            logger.info("ROM stack %s: %s of %s stand on the ROM sampling for "
                        "moisture", r["stream"], r["imputed"], r["lines"])
        out[r["stream"]] = {
            "ore_qty":  float(r["ore_qty"]),
            "cr2o3":    float(r["cr2o3"]) if r["cr2o3"] is not None else None,
            "moisture": float(r["moisture"]) if r["moisture"] is not None else None,
            # How many of the stacks behind this column took their moisture
            # from the ROM sampling rather than from a measurement of their
            # own. Carried through so the screen can mark the cell.
            "moisture_imputed": int(r["imputed"]),
            "stacks": int(r["lines"]),
        }
    return out


#: Stages whose loss is a QUALITY VARIANCE rather than a drop in net chromium.
#: The ore chain's, at the mine's instruction (4 Dec 2026) -- see the long
#: note in _build_chain. The COB chain passes nothing and keeps the old rule
#: at every stage, which the mine confirmed when it asked for this.
ORE_QUALITY_VARIANCE: frozenset[str] = frozenset({"rom_stack", "mine_despatch"})


def _build_chain(stage_defs: tuple[tuple[str, str], ...],
                 built: tuple[str, ...],
                 figures: dict[str, dict[str, float | None]],
                 chain_from: str | None = None,
                 shared: tuple[str, ...] = (),
                 rate: dict[str, Any] | None = None,
                 quality_variance: frozenset[str] = frozenset(),
                 ) -> tuple[list[dict[str, Any]], dict[str, float | None]]:
    """One chain: its stages in order, and the Total column beneath them.

    Lifted out of get_amira_accounting unchanged when the COB chain arrived, so
    that the two chains cannot drift into measuring their losses differently.

    `chain_from` names the stage this chain's losses START at. Anything before
    it is CONTEXT: its figures are printed, but it carries no loss and does not
    become the next stage's baseline. The COB chain needs it because it opens
    with the shared Block Model and ROM, and the step out of ROM is a split
    rather than a loss. A chain without one measures from its first stage, as
    the ore chain always has.

    SHARED SAYS WHERE A COLUMN COMES FROM; chain_from says whether it counts.
    They used to be one flag, so a column could not be labelled "shared with
    Ore" without also being left out of the sum. The mine asked for every COB
    stage to be differenced while keeping those labels, so the two are now
    separate and `shared` is a display marker only.

    ── `quality_variance`: THE STAGES THAT CHARGE QUALITY AND NOT TONNAGE ───
    Named stages measure their loss a different way (the mine, 4 Dec 2026):

        loss = Qty(N) x (1 - Moist(N-1)) x Cr(N-1) x K      <- carried in
             - Qty(N) x (1 - Moist(N))   x Cr(N)   x K      <- Net Chromium

    BOTH TERMS CARRY THE STAGE'S OWN TONNAGE. Only the grade and the moisture
    differ, so the tonnage factors out and what is left is a pure quality
    variance:

        loss = Qty(N) x K x [ (1-Moist(N-1))xCr(N-1) - (1-Moist(N))xCr(N) ]

    WHAT IT STOPS CHARGING, which is the point of it. The ordinary rule
    compares two stages' contained chromium, so tonnage that never arrives at
    the next stage is charged as metal lost. November drops 433.26 MT between
    ROM and ROM Stack and 1,469.92 MT between ROM Stack and Mines Despatch,
    and under the old rule the chromium in those 1,903 MT is a loss. Under
    this rule it is not counted at all: only the change in grade and moisture
    on what DID arrive is charged.

    IT WILL OFTEN BE NEGATIVE, and that is correct rather than a fault to
    clamp. Grade rises down November's ore chain -- 44.94, then 45.20, then
    45.71 -- so the variance is a GAIN at both stages (-6.56 and -39.93 MT).
    The sign is carried through to the contribution exactly as a gain always
    has been.

    AND THE LOSSES NO LONGER TELESCOPE. Under the ordinary rule the stage
    losses sum to the whole chain's drop: 85.39 + 112.44 + 364.33 + 2.65 is
    564.81, which is Block Model's net chromium less Plant Receipt's, to the
    penny. Mixing the two rules breaks that -- November now sums to 41.55,
    which equals nothing in particular. The Total column came off the screen
    on 3 Dec 2026 so no reader meets the sum, but it is still in the response
    and anyone adding the stages up should know it is no longer an identity.

    THE NEXT STAGE'S BASELINE IS UNAFFECTED. A stage still hands on its OWN
    net chromium, never the carried-in figure, so Plant Receipt is measured
    against Mines Despatch's real 4,887.40 and keeps the loss it always had.
    That is what the mine's own sheet does: its G column carries no new
    formula and its Plant Receipt figure does not move.
    """
    rate = rate or {"available": False}
    stages: list[dict[str, Any]] = []
    prev_net: float | None = None
    prev_label: str | None = None
    # The previous stage's QUALITY, carried beside its net chromium because a
    # quality-variance stage needs the grade and moisture, not the total.
    prev_cr: float | None = None
    prev_moist: float | None = None
    counting = chain_from is None

    for key, label in stage_defs:
        if not counting and key == chain_from:
            counting = True
        # Excluded from the arithmetic -- a different thing from `shared`.
        excluded = not counting
        available = key in built and bool(figures.get(key))
        f = figures.get(key, {}) if available else {}
        ore, cr, moist = f.get("ore_qty"), f.get("cr2o3"), f.get("moisture")
        # EVERY stage computes from the three cells a reader can see. Block
        # Model was the one exception until 24 Nov 2026, when its borrowed
        # tonnage and moisture started being printed; there is now no stage
        # whose Net Chromium cannot be reproduced from the column above it.
        net = _net_chromium(ore, cr, moist)

        # LOSS IS AGAINST THE LAST STAGE THAT CARRIES A FIGURE, which while
        # the chain is part-sourced is not always the stage immediately to the
        # left. At the mine's instruction (24 Nov 2026), so that Mines Despatch
        # shows a loss now rather than waiting for the stock stages.
        #
        # READ THE RESULT WITH ITS LABEL, NOT ALONE. `loss_against` names the
        # stage each figure was actually measured against, and the screen
        # prints it, because a gap that spans skipped stages contains whatever
        # happened in them. Mines Despatch is the live example on the ore
        # chain: it despatched more than ROM mined, having drawn the difference
        # out of stock, so its "loss" comes out NEGATIVE -- and that is stock
        # movement, not metal found. It stops being a stock artefact only when
        # ROM Stack and Closing Stock are sourced and the skip disappears.
        if excluded or prev_net is None or net is None:
            loss = None
        elif key in quality_variance:
            # The stage's own tonnage at the previous stage's quality. If that
            # cannot be formed the loss stays blank rather than quietly
            # reverting to the other rule -- two rules in one column, with
            # nothing on the screen saying which produced the figure, is
            # worse than an empty cell.
            carried_in = _net_chromium(ore, prev_cr, prev_moist)
            loss = None if carried_in is None else carried_in - net
        else:
            loss = prev_net - net
        loss_against = prev_label if loss is not None else None

        stages.append({
            "key": key,
            "label": label,
            "available": available,
            # Shown with "shared with Ore" on the screen. Since 2 Dec 2026
            # this is a LABEL and nothing more -- a shared column is still
            # differenced from the one before it. `excluded` is what keeps a
            # stage out of the sum, and no stage is excluded today.
            "context": (key in shared) or excluded,
            "ore_qty":  _round(ore),
            "cr2o3":    _round(cr),
            "moisture": _round(moist),
            # Set only by the ROM Stack stage, and only for stacks that had no
            # moisture of their own. A reader must be able to tell a borrowed
            # figure from a measured one without leaving the screen.
            "moisture_imputed": f.get("moisture_imputed") or 0,
            "stacks": f.get("stacks"),
            "net_chromium": _round(net),
            "chromium_loss": _round(loss),
            "contribution_loss": _round(_contribution(loss, rate)),
            "loss_against": loss_against,
        })
        # Only a stage that HAS a figure becomes the next one's baseline. An
        # unsourced stage is stepped over rather than resetting the chain, and
        # a context stage never becomes one at all.
        if net is not None and not excluded:
            prev_net, prev_label = net, label
            prev_cr, prev_moist = cr, moist

    # -- THE TOTAL COLUMN ----------------------------------------------------
    # Summary!J9 is =SUM(C9:I9) and J10 is =SUM(C10:I10): the losses only. The
    # other four rows have no total in the workbook and must not grow one here:
    # summing Ore Quantity along the chain adds the same ore up five times over,
    # and a row of percentages does not sum to anything.
    #
    # A SIGNED SUM, deliberately. April gains 73.43 MT between ROM and ROM Stack
    # and the workbook's 781.10 is net of it; summing absolute values would read
    # 927.96 and describe a mine that lost chromium it still has.
    losses = [x["chromium_loss"] for x in stages if x["chromium_loss"] is not None]
    contribs = [x["contribution_loss"] for x in stages
                if x["contribution_loss"] is not None]
    total = {
        "chromium_loss": _round(sum(losses)) if losses else None,
        "contribution_loss": _round(sum(contribs)) if contribs else None,
    }
    return stages, total


def get_amira_accounting(db: Session, frm: date, to: date) -> dict[str, Any]:
    """Both chains as lists of stages, oldest first, with the losses between."""
    e2e = get_quality_e2e(db, frm, to)

    # ORE AND CONCENTRATE, SEPARATELY. totals["ALL"] carries both products
    # summed, which is right for the quality screen and wrong here -- see the
    # note on COB_STAGES. Both destinations stay together within each stream:
    # AMIRA accounts for what left the mine, not for where it went, and the
    # per-plant split is the End-to-End Quality section's job.
    streams = totals_by_stream(e2e["rows"])
    ore_tot = streams.get("ore") or {}
    cob_tot = streams.get("cob") or {}

    def _ends(tot: dict[str, Any]) -> dict[str, dict[str, float | None]]:
        """The two stages SAP can answer for, for one stream."""
        return {
            "mine_despatch": {
                "ore_qty":  tot.get("mines_qty"),
                "cr2o3":    tot.get("mines_cr2o3"),
                "moisture": tot.get("mines_moisture"),
            },
            "plant_receipt": {
                "ore_qty":  tot.get("plant_qty"),
                "cr2o3":    tot.get("plant_cr2o3"),
                "moisture": tot.get("plant_moisture"),
            },
        }

    # Block Model and ROM are the SAME figures in both chains -- one mine, one
    # excavation, read before the two products exist. Built once and handed to
    # both, so they cannot disagree.
    mine = _mine_entry(frm, to)
    stack = _rom_stack(frm, to)

    # ONE RATE FOR THE WHOLE REPORT, picked on the month it ENDS in, and both
    # chains get the same object. Reading it per chain would be two round
    # trips for one answer; reading it per stage would let a report span a
    # rate change and print two prices in one row with nothing to say so.
    rate = fecr_rates.rate_for(to)

    ore_stages, ore_total = _build_chain(
        STAGES, BUILT,
        {**mine, "rom_stack": stack.get("ore", {}), **_ends(ore_tot)},
        rate=rate,
        # ORE ONLY. ROM Stack and Mines Despatch charge the quality variance;
        # ROM and Plant Receipt keep the ordinary rule, and the COB chain
        # below passes nothing and keeps it throughout (the mine, 4 Dec 2026).
        quality_variance=ORE_QUALITY_VARIANCE)
    cob_stages, cob_total = _build_chain(
        COB_STAGES, COB_BUILT,
        {**mine, "rom_stack": stack.get("cob", {}),
         **_cob_plant(db, frm, to), **_ends(cob_tot)},
        chain_from=COB_CHAIN_FROM, shared=COB_SHARED, rate=rate)

    return {
        # NAMED from_date/to_date, NOT from/to. `from` is a Python keyword, so
        # the short form can never be a field on a Pydantic model and the
        # response model would drop it -- which is how this shipped returning
        # one pair of names while the schema and the screen read the other.
        "from_date": frm.isoformat(),
        "to_date": to.isoformat(),
        # THE ORE CHAIN IS STILL `stages` AND `total`. The screen reads
        # `chains` now, but these are kept -- and kept meaning ORE -- so that a
        # caller written against the one-chain shape gets the ore balance
        # rather than an empty list or, worse, ore and concentrate summed,
        # which is exactly what it used to get.
        "stages": ore_stages,
        "total": ore_total,
        "chains": [
            {
                "key": "ore",
                "label": "Ore",
                # HG, MG and LG. The LG->COB routing is a pit rule and is
                # spent once the material is weighed onto a stack, so an LG
                # stack is ore stacked and belongs here (the mine, 3 Dec 2026).
                "note": "HG, MG and LG together. Excludes COB concentrate.",
                "stages": ore_stages,
                "total": ore_total,
                # WHAT IS EMPTY FOR THIS PERIOD, not what is unwired. ROM
                # Stack is wired to minehub and still has no rows, and ROM
                # itself is blank for any month before November 2026 -- a list
                # built from the BUILT tuple called both of those sourced and
                # left the screen printing "are not yet sourced" with nothing
                # in front of it.
                "pending_stages": [x["label"] for x in ore_stages
                                   if not x["available"]],
            },
            {
                "key": "cob",
                "label": "COB",
                # The split is still a split; the table now books it as a
                # loss because the mine asked for it. The note says so rather
                # than letting the ROM Stack figure speak for itself.
                "note": ("Block Model and ROM shared with Ore. Every stage is "
                         "differenced from the one before it, so ROM Stack "
                         "carries the ore that went to the Ore chain rather "
                         "than to COB \u2014 read the plant\u2019s own performance "
                         "from COB Feed rightward."),
                "stages": cob_stages,
                "total": cob_total,
                "pending_stages": [x["label"] for x in cob_stages
                                   if not x["available"]],
            },
        ],
        "cr2o3_to_cr": round(CR2O3_TO_CR, 5),
        # Published so the screen can show what the money is built from, and so
        # a changed NSR is visible rather than buried.
        #
        # THE KEYS ARE UNCHANGED although the values now come from a table.
        # The footnote strip on the screen already reads them, and renaming
        # them would have been a silent blanking: the router declares
        # response_model=AmiraResponse, which drops any field the schema does
        # not name, so a renamed key reaches the browser as undefined with
        # nothing failing in between.
        "nsr_per_mt_fecr": rate["nsr_per_mt"],
        "variable_cost_per_mt_fecr": rate["variable_cost_per_mt"],
        "contribution_per_mt_fecr": rate["contribution_per_mt"],
        "fecr_cr_content": rate["fecr_cr_content"],
        # WHICH PERIOD PRICED THIS REPORT. Without it two people run the same
        # month a rate-change apart, get different Contribution figures and
        # have no way to see why.
        "rate_effective_from": rate["effective_from"],
        "rate_source": rate["source"],
        "rate_available": rate["available"],
        "rate_stale": rate["stale"],
        "rate_note": rate["note"],
        "pending_stages": [x["label"] for x in ore_stages
                           if not x["available"]],
        # The plant tonnage is currently the despatched tonnage, by the mine's
        # instruction, until the plant-side gate record is identified. Stated
        # here so the screen can say so rather than implying the plant
        # independently weighed what it received.
        "plant_qty_mirrors_despatch": True,
    }
