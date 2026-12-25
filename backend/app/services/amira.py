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
#
# BOUND, NOT RESTATED. The same ratio runs backwards when a loss is valued
# (Cr -> Cr2O3), and the entry screen previews that figure, so fecr_rates
# needs it too. It is defined there -- the module this one imports -- and
# bound here so there is one definition rather than two that can drift.
CR2O3_TO_CR = fecr_rates.CR2O3_TO_CR

# ── MONETARY CHROMIUM LOSS: THE ORE IS PRICED, NOT THE METAL ─────────────────
# A chromium loss is converted back to the oxide it was weighed and assayed as,
# and that oxide is priced:
#
#     chromium lost (MT)
#       x 152/104              -> tonnes of Cr2O3 lost (= / 0.6842, x 1.4615)
#       x cr2o3_value_per_t    -> Rs
#       / 100,000              -> Rs. Lacs
#
# At the mine's 20,000 Rs/t that is 29,230.77 Rs per MT of chromium, and the
# sheet this came from checks out on it: 142.28 MT -> 207.94 t Cr2O3 ->
# Rs 41.59 lacs, and -6.56 -> Rs (1.92) lacs.
#
# WHAT IT REPLACED, AND WHY THE FIGURES MOVED. Until migration 186 the loss was
# valued through the ferro-chrome it would have become -- divide by the FeCr
# grade, multiply by (NSR - variable cost) -- which came to 50,000 Rs per MT of
# chromium on the November period. Every money figure on AMIRA therefore falls
# to 0.5846 of what it was. NOTHING ABOUT THE CHROMIUM CHANGED: every Net
# Chromium and every Chromium Loss in MT is the figure it was before, because
# only the price of a lost tonne moved, not the count of them.
#
# The old route assumed two things the oxide route does not: that the furnace
# was idle for want of this ore, and that contained chromium all reaches metal.
# This material is sold and assayed as Cr2O3, so the oxide price is the one
# term that is actually observed rather than modelled.
#
# THE PRICE IS NOT A CONSTANT, THE RATIO IS. cr2o3_value_per_t comes from
# minehub.mines_fecr_contribution_rate, effective-dated, through
# services/fecr_rates.py; a report uses the period in force in the month it
# ends in, so a past month reproduces instead of being silently repriced.
# 152/104 stays in code because it is stoichiometry, not policy.
#
# NOTHING IS KEPT HERE AS A FALLBACK, deliberately. A second copy here would be
# a number that can disagree with the table while looking authoritative --
# which is precisely how the IBM rates in lcm.py went a month stale without
# anybody noticing. If no period can be read, Monetary Chromium Loss is blank
# and the screen says why.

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
        -- THE TONNAGE THE BLOCK GRADE COVERS, so a part-filled period can say
        -- how much of itself is missing instead of only how many rows.
        SUM(CASE WHEN block_cr2o3_pct IS NOT NULL THEN qty_mt END) AS block_qty,
        SUM(CASE WHEN block_cr2o3_pct IS NOT NULL THEN qty_mt * block_cr2o3_pct END)
          / NULLIF(SUM(CASE WHEN block_cr2o3_pct IS NOT NULL THEN qty_mt END), 0)
            AS block_cr2o3
      FROM minehub.mines_rom_entry
     WHERE on_date BETWEEN :frm AND :to
       -- WHERE THE PARCEL WENT (migration 145). NULL means every sample,
       -- whatever its destination, which is what this column counted before
       -- the destination existed and what the COB chain still counts.
       AND (CAST(:dest AS text) IS NULL OR destination = CAST(:dest AS text))
""")


def _mine_entry(frm: date, to: date,
                dest: str | None) -> dict[str, dict[str, float | None]]:
    """The two stages the mine files itself: {"block_model": .., "rom": ..}.

    `dest` NAMES THE STREAM. 'FINES' is ore -- what the Ore chain counts since
    migration 145 -- and None is every sample regardless, which is what this
    read did before a destination existed. Only the Ore chain calls this now;
    the COB balance has no ROM column. See ORE_ROM_DESTINATION.

    IT IS CALLED ONCE PER STREAM rather than aggregating both in one pass, and
    the reason is the all-or-nothing rule below: "every sample carries the
    characteristic" has to be asked of the stream being reported, not of the
    day. Two scans of a table this size cost nothing; getting that test wrong
    would let one unmeasured COB row blank the Ore chain's moisture.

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
        r = pg.execute(_ROM_SQL,
                       {"frm": frm, "to": to, "dest": dest}).first()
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
    block = _block_model(r, full, rom)
    return {"block_model": block, "rom": rom,
            "pending": {} if block else {"block_model": _block_pending(r)}}


def _block_pending(r) -> str:
    """Why the Block Model column is empty, in the period's own numbers.

    THE COLUMN IS ALL-OR-NOTHING ON PURPOSE (see _block_model), so a reader
    who has just filed a block grade and still sees nothing has no way to
    tell a rule from a fault. On 10 December 2026 that cost a round trip: two
    of December's fifteen ROM samples carried a grade, the column stayed
    blank, and the entry screen -- which had saved both correctly -- was
    reported as broken.

    EVERY FIGURE HERE IS COUNTED, none is written in. The sentence is built
    from the same row the column itself is decided on, so it cannot drift
    from the rule it explains.
    """
    n, got = int(r.samples), int(r.n_block or 0)
    if not got:
        return (f"no block grade has been filed against any of this "
                f"period\u2019s {n} ROM samples")
    qty = float(r.ore_qty or 0) or None
    bq = float(r.block_qty or 0)
    share = f" \u2014 {bq:,.2f} MT of {qty:,.2f}" if qty else ""
    return (f"block grade filed on {got} of {n} ROM samples{share}. "
            f"The column fills when every sample carries one, so that the "
            f"grade cannot move each time another row is filed")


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

#: WHICH SAMPLES THE ORE CHAIN'S ROM COLUMN COUNTS, since migration 145 gave a
#: sample a destination.
#:
#: FINES. A parcel the lab came back low on is re-routed to the COB plant and
#: never despatched as ore, so counting it here put tonnage in the Ore ROM that
#: never becomes ore -- and, because the Block Model column borrows ROM's
#: tonnage and moisture, carried the same error into the first loss cell of the
#: chain.
#:
#: THERE IS NO COB COUNTERPART ANY MORE. There was -- COB_ROM_DESTINATION, None
#: meaning every sample -- and it went with the COB chain's ROM column on
#: 4 Dec 2026. The COB balance opens at the plant feed, which SAP measures, so
#: no question about which ROM samples belong to it arises.
ORE_ROM_DESTINATION = "FINES"


# ── THE SECOND BALANCE: COB ────────────────────────────────────
# NOT A CHAIN, AND NOT A SHORTER ONE. Until 4 Dec 2026 COB ran as seven stages
# beside the ore chain -- Block Model, ROM, ROM Stack, COB Feed, COB Production,
# Mines Despatch, Plant Receipt. The mine replaced it with the two-column
# balance its own COB sheet keeps: what the plant was fed, and what it made.
#
# THE OLD SHAPE CARRIED A FIGURE NOBODY COULD USE. The step out of ROM into the
# COB stream is a SPLIT, not a loss -- the ore that did not go to the plant went
# to despatch, where the ore chain already counts it, sold. Differencing ROM
# against ROM Stack booked that as metal the COB plant lost: 4,995.68 MT on
# November 2026, Rs 24.98 crore in one cell, with COB Feed then showing a
# -132.52 MT "gain" partly correcting it. Both cells go with the stages that
# made them. Nothing upstream moves -- ROM and the stacks still drive the ore
# chain exactly as before; they are simply no longer differenced here.
#
# WHAT ELSE WENT, AND WHERE IT STILL IS. Mines Despatch and Plant Receipt for
# the concentrate (November: 1,849.94 MT at 36.54%, losing 23.26 then 5.53 MT
# of chromium) are no longer on this screen. The End-to-End Quality section
# still carries both, and the COB stack tonnage is still in minehub and still
# read by _rom_stack. Say so before somebody concludes the concentrate stops
# being followed at the plant gate.
COB_STAGES: tuple[tuple[str, str], ...] = (
    ("cob_feed",       "Feed — LG Ore"),
    ("cob_production", "Production — COB"),
    ("cob_stack",      "COB Stack"),
    ("cob_despatch",   "COB Despatch"),
    ("cob_receipt",    "Plant Receipt"),
    ("cob_tailings",   "Tailings"),
)

#: THE CONCENTRATE FOLLOWED DOWNSTREAM -- each measured against the column
#: BEFORE it, not against the feed (added 5 Dec 2026).
#:
#: Feed and the plant's two immediate outputs are a BALANCE: Production and
#: Tailings both leave the plant and both answer to the Feed. What happens to
#: the concentrate AFTERWARDS is a CHAIN: it is stacked, it is despatched, it
#: is received, and it is the same material each time. So these three are
#: differenced against the one before them, exactly as the ore chain does it.
#:
#: MEASURING THEM AGAINST THE FEED WOULD DESTROY THE INFORMATION. November
#: 2026 reads 23.27 then 5.53 this way -- the handling loss at the gate, then
#: the variance between the two weighbridges and labs. Against the feed the
#: same two cells read 117.47 and 123.00, which are the plant's recovery loss
#: restated twice with the handling buried inside it, and the 23.27 and the
#: 5.53 would be nowhere on the screen. The mine's own seven-stage chain, the
#: one this table replaced, booked 23.26 and 5.53; this reproduces it.
#:
#: COB STACK IS ON THIS CHAIN TOO, and was moved onto it the same day. It had
#: been measured against the Feed for a few hours. A column cannot sensibly be
#: the BASELINE for the column after it while being measured against something
#: else, and against Production its cell finally says something a reader
#: wants: the metal between what was made and what was stacked.
#:
#: A BLANK STAGE IS STEPPED OVER, not treated as zero -- the ore chain's rule.
#: COB Stack carries no moisture today, so its own loss is blank AND COB
#: Despatch measures against Production instead. The moment a stack moisture
#: is typed in, the stack becomes the baseline and Despatch re-points at it
#: with no code change.
COB_FOLLOWS_ON = ("cob_stack", "cob_despatch", "cob_receipt")

#: THE TWO DOWNSTREAM COLUMNS THAT CHARGE A QUALITY VARIANCE, matching the
#: ore chain column for column (the mine, 5 Dec 2026):
#:
#:     COB Stack     <- ROM Stack's rule
#:     COB Despatch  <- Mines Despatch's rule
#:     Plant Receipt <- Plant Receipt's rule, which is the ORDINARY one and
#:                      is why it is not in this set
#:
#: THE RULE: the column's OWN tonnage valued at the PREVIOUS column's quality,
#: less its own contained chromium. It answers "what did the assay change cost
#: on the material that actually arrived", and it deliberately says nothing
#: about tonnage that did not arrive.
#:
#: SO THESE LOSSES NO LONGER TELESCOPE, and that is the point. Measured as a
#: plain difference, COB Despatch read 23.26 on November -- but 93.06 MT of
#: the 1,943.00 produced simply had not been despatched yet, and charging
#: stock in transit as metal lost is what the ore chain uses this rule to
#: avoid. On the quality rule the same cell reads 3.78, which is the assay
#: drop from 37.17% to 36.54% on the 1,849.94 MT that did move.
#:
#: IF THE CARRIED-IN FIGURE CANNOT BE FORMED THE CELL STAYS BLANK rather than
#: quietly falling back to the plain difference -- the ore chain's reasoning:
#: two rules in one column, with nothing on the screen saying which produced
#: the figure, is worse than an empty cell.
#: COB STACK LEFT THIS SET ON 7 DEC 2026. The mine asked for it to use "the
#: same formulae used in ORE section ROM", and ROM is NOT in
#: ORE_QUALITY_VARIANCE -- it takes the ordinary difference against the column
#: before it. COB Stack now does the same: Production's contained chromium
#: less its own. It charged a quality variance for two days.
COB_QUALITY_VARIANCE: frozenset[str] = frozenset({"cob_despatch"})

#: THE COLUMNS WHOSE CONTRIBUTION LOSS IS HELD BACK FROM THE SCREEN.
#:
#: PRODUCTION -- COB and COB STACK, at the mine's instruction (7 Dec 2026,
#: Production first and the stack the same day). "Remove the contribution
#: loss for now ... we will bring it later." The CHROMIUM loss stays and is
#: unchanged in both columns; only the money is withheld.
#:
#: THE FIGURES ARE NOT WRONG AND NOTHING ELSE CHANGES. November 2026 they are
#: Rs 47.16 lacs on Production and Rs 6.49 lacs on COB Stack, the same
#: arithmetic every other column uses. They are suppressed at the LAST step,
#: so bringing either back is removing its key from this set and nothing
#: else, and the chromium loss above it never moves. Do not "fix" the
#: contribution formula looking for why these cells are empty -- they are
#: empty on purpose.
#:
#: TWO OF THE FIVE LOSS CELLS NOW SHOW NO MONEY, so a reader adding the
#: Contribution Loss row gets the cost of Despatch, Receipt and Tailings
#: only. That row did not sum to anything meaningful before this either
#: (see COB_FEED_STAGE), but it is further from doing so now.
COB_CONTRIBUTION_WITHHELD: frozenset[str] = frozenset({"cob_production",
                                                       "cob_stack"})

#: THE TAILINGS MOISTURE THE MINE GAVE US, 7 Dec 2026: a flat 30%.
#:
#: IT IS A STATED FIGURE, NOT A MEASUREMENT, and that is the whole point of
#: naming it here rather than burying it in _tailings. Nothing in either
#: database holds a moisture for this material -- SAP carries no quality
#: inspection row for it at all, and every one of the mine lab's C.tailing
#: rows leaves the column blank. The mine knows what its filter cake runs at
#: and told us. If that number ever changes, it changes HERE.
#:
#: IT REPLACES "NO MOISTURE AT ALL". Until 7 Dec 2026 this column was computed
#: on a dry basis -- the tonnage taken as it stood -- because the mine's
#: earlier instruction was that tailings HAS no moisture, not merely that none
#: was recorded. That is now superseded. A derived moisture was also built and
#: rejected before that (21.34% from the dry mass balance); this is not that
#: figure returning, it is the mine's own.
#:
#: IT MOVES REAL MONEY. November 2026: contained chromium falls from 171.68 to
#: 120.11 MT and the contribution loss from Rs 85.84 to Rs 60.06 lacs. It also
#: halves the chromium imbalance -- see the note in _cob_balance.
COB_TAILINGS_MOISTURE = 30.0

#: THE ONE COB COLUMN THAT IS NOT SAP'S (added 5 Dec 2026).
#:
#: COB Stack is concentrate weighed onto a stockpile, and it is TYPED IN on
#: the ROM Stack screen's COB tab -- tonnage, Cr2O3, FeO and moisture, four
#: figures, by hand. SAP has no stack: it carries production and despatch,
#: and the despatch batch a stack eventually acquires is a different
#: measurement of a different thing (the mine, 5 Dec 2026).
#:
#: SO ITS MOISTURE IS ENTERED OR IT IS BLANK. Nothing stands in for it --
#: not the concentrate's plant moisture, not the pit's ROM sampling, not a
#: derivation off the mass balance. A blank moisture blanks Net Chromium Qty
#: and both loss cells beneath it, and the column still prints the tonnage
#: and the grade that WERE measured. The mine enters the figure and the
#: column fills itself; no code changes when it does.
#:
#: IT IS MEASURED AGAINST PRODUCTION, the column before it -- see
#: COB_FOLLOWS_ON. It was measured against the Feed for a few hours on
#: 5 Dec 2026, before COB Despatch and Plant Receipt arrived and made it the
#: head of a chain. Read the cell knowing what it is: the stack holds what has
#: been STACKED, not what was produced, so concentrate made and not yet
#: stacked lands in this loss as stock timing rather than metal.
#: November 2026: 1,873.53 MT stacked against 1,943.00 produced, 96.4%.
COB_STACK_STAGE = "cob_stack"

#: ONE FEED, TWO OUTPUTS -- the mine, 4 Dec 2026. Ore is fed to the plant and
#: comes out as concentrate AND tailings, the residue. They are not a sequence:
#: tailings does not follow the concentrate, it leaves beside it. So each of
#: the plant's TWO IMMEDIATE OUTPUTS is measured against the FEED, never
#: against the column to its left, and each carries its own loss because each
#: carries its own tonnage.
#:
#: THE COLUMNS AFTER PRODUCTION ARE A CHAIN, NOT PART OF THIS BALANCE. Stack,
#: Despatch and Receipt follow the concentrate downstream and are differenced
#: against the column before them -- see COB_FOLLOWS_ON, which is where that
#: rule and the reason for it live.
#:
#: THE LOSS ROW DOES NOT SUM TO ANYTHING, and two separate reasons make that
#: so. Stack and Despatch charge a QUALITY VARIANCE (COB_QUALITY_VARIANCE),
#: which deliberately ignores tonnage that has not moved yet, so the chain no
#: longer telescopes to Feed less Plant Receipt. And Tailings restates the
#: plant's own recovery loss by a second route, so adding it counts that loss
#: twice. The ore chain's row does not sum either, for the first of those
#: reasons. The Total column came off this screen on 3 Dec 2026, which is the
#: only thing making that safe to leave implicit.
COB_FEED_STAGE = "cob_feed"

#: THE OUTPUT WHOSE LOSS IS ITS OWN CONTAINED CHROMIUM, not a difference
#: against anything (the mine, 5 Dec 2026).
#:
#: Tailings is the residue. Every tonne of chromium in it is a tonne the plant
#: failed to recover, so the loss IS the Net Chromium Qty of that column --
#: the same Qty x (1 - Moist%) x Cr2O3% x 104/152, read straight across rather
#: than subtracted from the feed.
#:
#: IT WAS Feed MINUS Tailings FOR A DAY, and that was the wrong way round: it
#: measured the chromium that did NOT go to waste, which is a number nobody
#: wants. November read 329.33 where the chromium actually lost to tailings is
#: 171.68.
#:
#: IT IS NEVER A BASELINE. Tailings leaves the plant beside the concentrate,
#: so the haul that follows must never be measured from it; _cob_balance
#: excludes it when it steps the downstream baseline forward.
#:
#: IT RESTATES THE PLANT'S LOSS BY A SECOND ROUTE -- the concentrate's cell by
#: difference from the feed, this one measured directly -- so the two should
#: AGREE. November: 94.33 against 171.68, a 77.35 MT disagreement that says
#: one of the three assays is wrong. Open with the plant lab; not a code bug.
COB_LOSS_IS_OWN_METAL = frozenset({"cob_tailings"})

#: "CR NET QUANTITY" ON THE MINE'S COB SHEET IS CONTAINED CHROMIUM -- the Ore
#: table's Net Chromium Qty, same formula, the 104/152 included (the mine,
#: 5 Dec 2026). The row is named Net Chromium Qty on the screen so the two
#: tables read alike.
#:
#: IT WAS BUILT AS CONTAINED Cr2O3 FIRST -- the same thing without the
#: 104/152 -- and the reasoning is worth keeping because it was good and it
#: was still wrong. The sheet carries TWO loss columns, CHROME LOSS and
#: CHROMIUM LOSS (MT), and on a Cr2O3 reading those are two different numbers
#: with the conversion between them; on a chromium reading they are one figure
#: printed twice with opposite signs, which looked like something no sheet
#: would keep two columns for. The mine keeps them anyway. ASK, DO NOT INFER:
#: inferring from that arithmetic cost a rebuild.
#:
#: THE CHROME LOSS ROW IS GONE (the mine, 5 Dec 2026). Once Cr Net became
#: contained chromium it was Chromium Loss negated, two identical rows under
#: different names, and the mine said it was confusing the screen. Chromium
#: Loss is the survivor and it keeps the ORE table's sign, so a loss is
#: positive.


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


def _monetary_chromium_loss(cr_loss: float | None,
                            rate: dict[str, Any]) -> float | None:
    """Rs. Lacs lost on `cr_loss` MT of chromium, priced as the oxide it was.

    Converts back to Cr2O3 by the same stoichiometry that made it chromium
    (divide by 104/152, i.e. multiply by 1.4615) and prices that at the
    period's Rs/t. Sign is carried through, so a stage that GAINED chromium
    shows a negative figure rather than being clamped at zero — the workbook
    prints those in brackets and the chain's own total depends on them being
    signed.

    NO RATE MEANS NO FIGURE. If no period could be read the cell is blank, the
    same as a missing moisture leaves Net Chromium blank: an unpriced loss
    priced at the last number somebody happened to hard-code is worse than one
    the screen admits it cannot price.
    """
    if cr_loss is None or not rate.get("available"):
        return None
    oxide_rate = rate.get("cr2o3_value_per_t")
    if not oxide_rate:
        return None
    # cr_loss / CR2O3_TO_CR is the oxide tonnage, NOT cr_loss * CR2O3_TO_CR.
    # Chromium is the lighter part of the compound, so there is always MORE
    # oxide than chromium: 142.28 MT of Cr was 207.94 t of Cr2O3. Multiplying
    # instead would understate every figure by a factor of 2.14 and still look
    # entirely plausible on the screen.
    return (cr_loss / CR2O3_TO_CR) * oxide_rate / LAKH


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
            # POSTED ONLY, NEVER THE FILLED TOTAL. The COB card stands the
            # mine's own concentrate figure in for a day SAP has not reached,
            # so its headline agrees with the Executive Summary -- but
            # prev_day_actual holds no plant feed, so taking that total here
            # would weigh an estimated output against a posted input and show
            # the shortfall as a loss. See mtd_cob_actual_posted in cob.py.
            "ore_qty":  cob.get("mtd_cob_actual_posted") or None,
            "cr2o3":    _weighted(rows, "output_cr2o3", "cob_actual"),
            "moisture": _weighted(rows, "output_moisture", "cob_actual"),
        },
        "cob_tailings": _tailings(cob, rows),
    }


def _tailings(cob: dict[str, Any],
              rows: list[dict]) -> dict[str, Any]:
    """The plant's other output: the residue the concentrate was taken out of.

    TONNAGE and Cr2O3 are measured. SAP posts the tailings movement at plant
    1210 beside the other two, and the mine lab assays it -- 83 shift samples
    in November 2026, every one carrying a grade. The grade is weighted by the
    day's tailings tonnage here rather than taken as the plain mean the COB
    screen prints, for the same reason every other assay on this screen is.

    MOISTURE IS THE MINE'S STATED 30%, not a reading -- see
    COB_TAILINGS_MOISTURE, which is where it lives and where to change it.
    Neither database holds one: SAP carries no quality inspection row for this
    material at all, where the feed and the concentrate each carry Cr2O3,
    moisture, FeO and Cr/Fe, and all 83 of the lab's C.tailing rows leave the
    column blank.

    IT IS PRINTED, NOT HIDDEN. The cell shows 30.00% like any other moisture,
    because it is now a figure the mine stands behind rather than an absence.
    Until 7 Dec 2026 this column was computed dry and the cell left empty, on
    the mine's earlier word that tailings HAS no moisture; that is superseded.

    THE REJECTED DERIVATION IS STILL REJECTED. A moisture was once computed
    here from the dry mass balance -- dry tailings = dry feed less dry
    concentrate, 21.34% on November -- and the mine threw it out because it
    was an estimate of nothing. The 30% is not that figure coming back by
    another route; it is the mine's own number. Do not replace it with a
    derivation.
    """
    return {
        "ore_qty":   cob.get("mtd_tailings_actual") or None,
        "cr2o3":     _weighted(rows, "tailings_cr2o3", "tailings_actual"),
        "moisture":  COB_TAILINGS_MOISTURE,
        # SAID SO ON THE WIRE, not left for the screen to know. This moisture
        # is the mine's stated figure for its filter cake, not a reading --
        # see COB_TAILINGS_MOISTURE. A reader must not take it for a
        # measurement, and the only way the screen can mark it is if the
        # service says which it is. The alternative was the UI testing for
        # the stage key, which puts a rule of this service in a component
        # that would never hear about it changing.
        "moisture_stated": True,
    }


def _cob_balance(db: Session, frm: date, to: date,
                 rate: dict[str, Any],
                 ends: dict[str, dict[str, float | None]] | None = None,
                 ) -> tuple[list[dict[str, Any]],
                            dict[str, float | None]]:
    """The mine's COB sheet: what the plant was fed, and what it made.

    A BALANCE, NOT A CHAIN, so _build_chain is not used and should not be.
    That function carries a baseline forward along a run of stages and decides
    which earlier column a loss is measured against. Here there is nothing to
    carry: one feed and three outputs, every one of them measured against that
    same feed. Threading the two rules below through _build_chain would make
    the ore chain harder to read for no gain here.

    THE TWO LOSS ROWS:

        Chromium Loss     For the CONCENTRATE, Feed Cr Net - its own Cr Net,
                          the ore chain's rule and sign. For the TAILINGS, its
                          own Cr Net unchanged -- the residue's chromium is
                          the loss, not a difference against anything.
        Contribution      Off Chromium Loss, so the two tables price a tonne
                          of chromium identically.

    A THIRD ROW, Chrome Loss, was built and removed on 5 Dec 2026. The mine's
    sheet carries it as "Production Cr Net minus Feed Cr Net" -- the same gap
    in the opposite order -- and once Cr Net was settled as contained chromium
    it was Chromium Loss negated. Two identical rows under different names
    confused the screen, so it went. Do not put it back without a reason that
    survives that.

    NOTHING IS IMPUTED AND NOTHING IS BORROWED. Three columns are
    _cob_plant's, which is services/cob.py's, which is SAP plant 1210's --
    the same figures the COB Plant screen prints. The fourth, COB Stack, is
    typed in by the mine and read from minehub. Either way a term the source
    has not got leaves its cell, and everything derived from it, blank; no
    column borrows a figure from another.
    """
    figures = _cob_plant(db, frm, to)

    # THE STACK IS THE ONE COLUMN THAT IS NOT SAP'S -- it is typed in, and it
    # is read straight off minehub rather than through services/cob.py, which
    # knows only about the plant. Its moisture is the stack's own or it is
    # nothing; see COB_STACK_STAGE and the COB half of _STACK_SQL. A window
    # with no stack in it leaves the key absent, the loop below sees {}, and
    # the column draws empty rather than disappearing.
    stacked = _rom_stack(frm, to).get("cob")
    if stacked:
        # MOISTURE FALLS BACK TO THE CONCENTRATE'S OWN, at the mine's
        # instruction (7 Dec 2026): "use the same moisture as of Production".
        #
        # THIS IS THE RIGHT MATERIAL TO BORROW FROM, which the fallback it
        # replaced was not. A COB stack IS the concentrate, weighed onto a
        # stockpile within hours of leaving the plant, so the plant's own
        # discharge moisture is the nearest thing there is to a reading of it.
        # The fallback removed on 5 Dec took the PIT's ROM moisture -- about
        # 10.6% against the plant's 17.7%, six points wrong on the wettest
        # term in the column, and on material the pit never handled.
        #
        # A MEASUREMENT STILL WINS. If somebody types a moisture on the stack
        # itself, that is what is used; this only fills the gap. No COB stack
        # has ever carried one, so today it always fills it.
        #
        # IT IS BORROWED, NOT MEASURED, and nothing on the screen says which.
        # That is the cost of the instruction and it is worth remembering
        # before anyone reads this column's loss as a weighed fact.
        figures[COB_STACK_STAGE] = {
            "ore_qty":  stacked.get("ore_qty"),
            "cr2o3":    stacked.get("cr2o3"),
            "moisture": (stacked.get("moisture")
                         if stacked.get("moisture") is not None
                         else (figures.get("cob_production") or {}).get("moisture")),
        }

    # THE GATE AND THE PLANT GATE, from the End-to-End Quality section's own
    # totals for the CONCENTRATE stream -- the weighbridge tonnage and the
    # assay at each end of the haul, read through sap_rows and so answered by
    # the Postgres sap_odata_api feed. Passed in rather than read here for the
    # same reason _cob_plant goes through services/cob.py: one resolution of
    # a figure, not two that can drift apart.
    #
    # THE TWO TONNAGES ARE THE SAME NUMBER BY CONSTRUCTION. Receipt is matched
    # to despatch on the batch, trip for trip, so var_qty is 0.00 every month
    # and the whole of the loss between these two columns is QUALITY -- a
    # different assay on the same material, not metal that went missing.
    figures.update(ends or {})

    feed_key, feed_label = COB_FEED_STAGE, dict(COB_STAGES)[COB_FEED_STAGE]

    stages: list[dict[str, Any]] = []
    feed_net: float | None = None
    # The last column of the downstream run that actually carried a figure.
    # Seeded by Production and stepped forward by each stage that has one, so
    # a blank column is stepped over rather than breaking the chain.
    prev_net: float | None = None
    prev_label: str | None = None
    # The quality rule needs the previous column's ASSAY as well as its metal.
    prev_cr: float | None = None
    prev_moist: float | None = None

    for key, label in COB_STAGES:
        f = figures.get(key) or {}
        ore, cr, moist = f.get("ore_qty"), f.get("cr2o3"), f.get("moisture")
        # A BLANK MOISTURE BLANKS THE CHROMIUM BENEATH IT. Every column now
        # has a moisture from somewhere -- measured, borrowed from Production,
        # or the mine's stated 30% on tailings -- so none of them should hit
        # this. It is the behaviour that matters if one ever does: treating a
        # missing moisture as zero would overstate the metal by a tenth and
        # then show up as a loss at the NEXT column, looking like a real one.
        #
        # THE DRY-BASIS ESCAPE HATCH IS GONE (7 Dec 2026). Tailings was the
        # only column that used it, and it now carries COB_TAILINGS_MOISTURE.
        net = _net_chromium(ore, cr, moist)

        if key == feed_key:
            feed_net = net
            chromium_loss = None
            against = None
        elif key in COB_LOSS_IS_OWN_METAL:
            # The residue. What it carries out IS what was lost -- no
            # subtraction. See COB_LOSS_IS_OWN_METAL.
            chromium_loss = net
            against = label
        elif key in COB_FOLLOWS_ON:
            # The concentrate followed downstream: stacked, despatched,
            # received -- measured against the column before it that has a
            # figure, by the same two rules the ore chain uses for the same
            # three columns. See COB_FOLLOWS_ON and COB_QUALITY_VARIANCE.
            if net is None or prev_net is None:
                chromium_loss = None
            elif key in COB_QUALITY_VARIANCE:
                carried_in = _net_chromium(ore, prev_cr, prev_moist)
                chromium_loss = (None if carried_in is None
                                 else carried_in - net)
            else:
                chromium_loss = prev_net - net
            against = prev_label
        else:
            # A PLANT OUTPUT IS MEASURED AGAINST THE FEED, never against the
            # column to its left: the two outputs leave the plant beside each
            # other, not one after the other. See COB_FEED_STAGE.
            chromium_loss = (None if net is None or feed_net is None
                             else feed_net - net)
            against = feed_label

        stages.append({
            "key": key,
            "label": label,
            # AVAILABLE MEANS THE TONNAGE IS THERE. SAP posts the movement
            # before the lab posts the assay, so a day -- or a part month --
            # can have a real tonnage and no grade. The column is drawn and
            # the cells below the tonnage are blank, which says more than
            # greying the whole column would.
            "available": ore is not None,
            "context": False,
            "ore_qty":  _round(ore),
            "cr2o3":    _round(cr),
            "moisture": _round(moist),
            # Tailings only: the mine's stated filter-cake figure, not a
            # reading. See COB_TAILINGS_MOISTURE. Said on the wire so the
            # screen can mark it without carrying a copy of this rule.
            "moisture_stated": bool(f.get("moisture_stated")),
            "net_chromium": _round(net),
            "chromium_loss": _round(chromium_loss),
            # THIS COLUMN'S LOSS IS ITS OWN CONTAINED CHROMIUM, not a
            # difference against the column before it -- so a screen drawing
            # the chain must not put this figure in the gap between two
            # cards as though metal fell out between them. Tailings is the
            # residue: the whole of it is the loss. Without this the only
            # clue is loss_against naming the stage itself, which reads as a
            # glitch rather than a statement.
            "loss_is_own_metal": key in COB_LOSS_IS_OWN_METAL,
            # HELD BACK FOR SOME COLUMNS, at the mine's request. The chromium
            # loss above is untouched; only the money is withheld, and only
            # for the keys in COB_CONTRIBUTION_WITHHELD.
            "contribution_loss": (
                None if key in COB_CONTRIBUTION_WITHHELD
                else _round(_monetary_chromium_loss(chromium_loss, rate))),
            "loss_against": against if chromium_loss is not None else None,
        })

        # ONLY A COLUMN WITH A FIGURE BECOMES THE NEXT ONE'S BASELINE, and
        # only one on the downstream run -- Tailings leaves beside the
        # concentrate and must never become the thing the haul is measured
        # from. Production opens the run; see COB_FOLLOWS_ON.
        if net is not None and key not in COB_LOSS_IS_OWN_METAL and key != feed_key:
            prev_net, prev_label = net, label
            prev_cr, prev_moist = cr, moist

    # A SIGNED SUM OF EVERY LOSS CELL, AND IT IS NOT A FIGURE TO PUBLISH.
    # Two different things stop it meaning anything: Stack and Despatch charge
    # a quality variance, which is not a quantity of metal that went anywhere,
    # and Tailings restates the plant's recovery loss already counted in
    # Production. November 2026 reads 275.32 against a real Feed-to-plant-gate
    # gap of 123.13. Kept only because the response shape has carried a total
    # since both chains were chains and a caller reading chains[].total should
    # not have to special-case this one.
    # THE TOTAL COLUMN IS OFF THE SCREEN (3 Dec 2026). Do not put it back
    # without deciding what it is supposed to mean.
    losses = [x["chromium_loss"] for x in stages
              if x["chromium_loss"] is not None]
    contribs = [x["contribution_loss"] for x in stages
                if x["contribution_loss"] is not None]
    total = {
        "chromium_loss": _round(sum(losses)) if losses else None,
        "contribution_loss": _round(sum(contribs)) if contribs else None,
    }
    return stages, total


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
    -- COB: concentrate off the plant, weighed onto a stack. It has no lines
    -- -- no production date, no shift, no parcel -- so the stack itself
    -- carries the figures, and they are summed and weighted across the
    -- stacks of the window.
    --
    -- MOISTURE IS THE STACK'S OWN OR IT IS NOTHING (the mine, 5 Dec 2026).
    -- A COB stack's moisture is TYPED IN on the ROM Stack screen's COB tab,
    -- exactly as its tonnage and its Cr2O3 are, and nothing stands in for it.
    --
    -- IT FELL BACK TO THE DAY'S ROM SAMPLING UNTIL 5 DEC 2026 and that was
    -- wrong twice over. A COB stack is not stacked ROM -- it is CONCENTRATE,
    -- the plant's output, which is why it carries a despatch batch and assays
    -- 37% against the pit's 20%. Borrowing the pit's moisture put roughly
    -- 10.6% on material the plant discharges at about 17%, a six-point error
    -- on the wettest term in the column; and it did it invisibly, because an
    -- imputed moisture reads on the screen exactly like a measured one. The
    -- column it feeds now leaves its metal cells BLANK until somebody
    -- measures the stack, which is what the entry screen's own warning
    -- promises will happen.
    --
    -- A PARTLY MEASURED WINDOW reports what it measured, weighted over the
    -- stacks that carry a figure -- the ore side's rule, for the ore side's
    -- reason: a stack is a physical heap whose tonnage is known either way.
    -- `no_moisture` counts the stacks standing outside that average.
    SELECT 'cob' AS stream,
           SUM(s.qty_mt)                                          AS ore_qty,
           SUM(s.cr2o3_pct * s.qty_mt) / NULLIF(SUM(s.qty_mt), 0) AS cr2o3,
           SUM(s.moisture_pct * s.qty_mt)
             FILTER (WHERE s.moisture_pct IS NOT NULL)
             / NULLIF(SUM(s.qty_mt) FILTER (WHERE s.moisture_pct IS NOT NULL), 0)
                                                                  AS moisture,
           count(*)                                               AS lines,
           count(*) FILTER (WHERE s.moisture_pct IS NULL)         AS no_moisture,
           -- Nothing is imputed on either side of this union any more.
           0                                                      AS imputed
      FROM minehub.mines_rom_stack s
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
        # Counted here rather than inferred from an empty result, so the
        # screen can tell "nobody stacked in this period" from "minehub could
        # not be read" -- which look identical in an empty dict.
        n_stacks = pg.execute(text(
            "SELECT count(*) FROM minehub.mines_rom_stack "
            " WHERE created_on BETWEEN :frm AND :to"),
            {"frm": frm, "to": to}).scalar() or 0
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
    # WHY THE ORE COLUMN IS EMPTY, when it is. The ore side is assembled from
    # stack LINES, so "a stack exists" and "the column can be built" are two
    # different statements and the reader needs to know which failed.
    if "ore" not in out:
        out["pending"] = {"rom_stack": (
            "no stack was created in this period"
            if not n_stacks else
            f"{n_stacks} stack(s) created in this period, none of them "
            f"ore (HG, MG or LG) with lines behind it")}
    return out


#: Stages whose loss is a QUALITY VARIANCE rather than a drop in net chromium.
#: The ore chain's, at the mine's instruction (4 Dec 2026) -- see the long
#: note in _build_chain. The COB chain passes nothing and keeps the old rule
#: at every stage, which the mine confirmed when it asked for this.
ORE_QUALITY_VARIANCE: frozenset[str] = frozenset({"rom_stack", "mine_despatch"})


def _build_chain(stage_defs: tuple[tuple[str, str], ...],  # noqa: C901
                 built: tuple[str, ...],
                 figures: dict[str, dict[str, float | None]],
                 chain_from: str | None = None,
                 shared: tuple[str, ...] = (),
                 rate: dict[str, Any] | None = None,
                 quality_variance: frozenset[str] = frozenset(),
                 pending: dict[str, str] | None = None,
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
            # Set only by Tailings, whose moisture is the mine's stated figure
            # for its filter cake and not a reading. Same purpose as the line
            # above and a DIFFERENT fact: that one counts stacks whose
            # moisture was inherited from a ROM parcel, this one says the
            # column has no measurement behind it at all.
            "moisture_stated": bool(f.get("moisture_stated")),
            "net_chromium": _round(net),
            "chromium_loss": _round(loss),
            "contribution_loss": _round(_monetary_chromium_loss(loss, rate)),
            "loss_against": loss_against,
            # WHY THIS COLUMN IS EMPTY, when its source could say. Set only on
            # a stage with no figures, and only by the source that knows --
            # the chain cannot work it out from an empty dict. Without it the
            # screen prints "not yet sourced" over a column the mine has been
            # filling in, which reads as a fault in the entry screen.
            "pending_reason": (None if available
                               else (pending or {}).get(key)),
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
    # ONLY THE ORE STREAM IS TAKEN. The concentrate's own despatch and plant
    # receipt left this screen on 4 Dec 2026 with the COB chain; the quality
    # section still reports them. Taking totals["ALL"] instead would be the
    # old bug back -- it sums both products, which put a month of concentrate
    # inside the ore chain's loss.
    streams = totals_by_stream(e2e["rows"])
    ore_tot = streams.get("ore") or {}
    # THE CONCENTRATE STREAM IS READ AGAIN, for the COB balance's own gate and
    # plant-gate columns (5 Dec 2026). It was dropped on 4 Dec with the old
    # COB chain and the note below still says why taking totals["ALL"] would
    # be wrong -- that has not changed. What changed is that `cob` has a home
    # again, as two columns of the balance rather than two links of a chain.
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

    # ONLY THE ORE CHAIN READS THE MINE'S OWN ENTRY NOW. It was read twice,
    # once per chain, because the COB chain opened on the same Block Model and
    # ROM columns and -- since migration 145 -- counted a different set of
    # samples through them. The COB balance has neither column as of 4 Dec
    # 2026, so the second read and the label that compared the two are gone.
    # ORE_ROM_DESTINATION still decides which samples this one counts.
    ore_mine = _mine_entry(frm, to, ORE_ROM_DESTINATION)
    stack = _rom_stack(frm, to)
    # Each source explains its own empty columns; neither knows about the
    # other's, so they are merged here and nowhere else.
    ore_pending = {**ore_mine.get("pending", {}), **stack.get("pending", {})}

    # ONE RATE FOR THE WHOLE REPORT, picked on the month it ENDS in, and both
    # chains get the same object. Reading it per chain would be two round
    # trips for one answer; reading it per stage would let a report span a
    # rate change and print two prices in one row with nothing to say so.
    rate = fecr_rates.rate_for(to)

    ore_stages, ore_total = _build_chain(
        STAGES, BUILT,
        {**ore_mine, "rom_stack": stack.get("ore", {}), **_ends(ore_tot)},
        rate=rate,
        pending=ore_pending,
        # ORE ONLY. ROM Stack and Mines Despatch charge the quality variance;
        # ROM and Plant Receipt keep the ordinary rule, and the COB chain
        # below passes nothing and keeps it throughout (the mine, 4 Dec 2026).
        quality_variance=ORE_QUALITY_VARIANCE)
    # The same two figures under the COB balance's own keys. _ends names them
    # for the ore chain's stages; the balance has its own stage keys, and
    # renaming them here beats a second builder that reads the same columns.
    _cob_ends = _ends(cob_tot)
    cob_stages, cob_total = _cob_balance(db, frm, to, rate, {
        "cob_despatch": _cob_ends["mine_despatch"],
        "cob_receipt":  _cob_ends["plant_receipt"],
    })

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
                # A BALANCE AND A CHAIN IN ONE TABLE, so the note has to say
                # which cell is which. Three loss rules run here on purpose
                # (see COB_FEED_STAGE, COB_FOLLOWS_ON, COB_LOSS_IS_OWN_METAL)
                # and a reader meeting 94.33 beside 23.26 beside 171.68 will
                # otherwise add them and report the sum.
                "note": ("LG ore fed to the plant, the two outputs it makes, "
                         "and the concentrate followed to the plant gate. "
                         "Production and Tailings are each measured against "
                         "the Feed. Stack, Despatch and Receipt follow the "
                         "Ore table column for column: Stack and Receipt take "
                         "the plain difference against the column before "
                         "them, Despatch a quality variance — its own "
                         "tonnage at that column’s assay. Do not sum "
                         "the row: a quality variance is not metal that moved, "
                         "and Tailings restates the plant’s own loss by "
                         "a second route. Two moistures are not readings — "
                         "COB Stack takes Production’s, and Tailings "
                         "carries the mine’s stated 30%. The monetary "
                         "chromium loss on Production and COB Stack is "
                         "held back at the mine’s request; both "
                         "chromium losses are unchanged."),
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
        # The term the money is actually built from since migration 186.
        "cr2o3_value_per_t": rate["cr2o3_value_per_t"],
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
