"""Response shapes for AMIRA accounting.

KEEP EVERY FIELD DECLARED. FastAPI's response_model drops any key the model
does not name, silently and with no error — the field simply never reaches the
screen, which then renders an empty column and looks like a data problem. The
route declares this model, so a key added to the service and forgotten here is
invisible rather than broken.
"""
from pydantic import BaseModel
from typing import Optional


class AmiraStage(BaseModel):
    key:   str
    label: str
    # False for the stages not yet sourced. The row is still returned, so the
    # table keeps the shape of the whole chain instead of hiding the gap.
    available: bool
    # True for a stage shown as CONTEXT rather than as part of this chain's
    # arithmetic -- Block Model and ROM in the COB chain, which are the ore
    # chain's own figures repeated before the two products separate. KEEP
    # DECLARED: without it the screen cannot tell a shared column from an
    # owned one and would print a loss of nothing against it.
    context: bool = False
    ore_qty:   Optional[float] = None
    cr2o3:     Optional[float] = None
    moisture:  Optional[float] = None
    # KEEP DECLARED. response_model drops any key this model does not name,
    # so without these two the screen cannot tell a borrowed or stated
    # moisture from a measured one and prints all three the same way.
    moisture_imputed: int = 0
    stacks: Optional[int] = None
    moisture_stated: bool = False
    net_chromium: Optional[float] = None
    # Against the last stage that carries a figure, which while the chain is
    # part-sourced is not always the stage immediately to the left.
    chromium_loss:     Optional[float] = None
    # SHOWN AS "Monetary Chromium Loss" SINCE THE ORE-PRICED FORMULA LANDED,
    # but the key keeps its old name on purpose. services/six_sigma_projects.py
    # reads it, and the whole point of this schema is that a key the model does
    # not name is dropped in silence -- a rename here would blank a figure on
    # another screen with nothing failing in between. The label lives in
    # AmiraAccountingTable.tsx; this is the wire name, and they differ.
    contribution_loss: Optional[float] = None
    # WHICH stage the loss above was measured against. KEEP DECLARED -- without
    # it response_model drops the key and the screen silently stops saying that
    # a figure spans skipped stages, which is the one thing that makes a
    # skipped-stage loss readable.
    # TRUE WHERE THE LOSS IS THE COLUMN'S OWN CONTAINED CHROMIUM rather than
    # a difference against the column before it -- Tailings, the residue.
    # KEEP DECLARED: without it the screen draws that figure in the gap
    # between two cards, which says metal fell out between them. It did not;
    # the whole column IS the loss.
    loss_is_own_metal: bool = False
    loss_against:      Optional[str] = None
    # WHY an unavailable column is empty, in the period's own counted figures.
    # KEEP DECLARED -- response_model drops any field the schema does not name,
    # so without this line the reason reaches the browser as undefined and the
    # screen goes back to saying only "not yet sourced", which is what sent
    # somebody hunting through the entry screen on 10 Dec 2026.
    pending_reason:    Optional[str] = None


class AmiraTotal(BaseModel):
    """The workbook's Total column — Summary!J9 and J10, the two loss rows.

    Ore Quantity, Cr2O3 and Moisture have no total in the sheet and must not
    gain one here: ore summed along the chain counts the same ore five times
    over, and a row of percentages does not sum to anything.
    """
    chromium_loss:     Optional[float] = None
    contribution_loss: Optional[float] = None


class AmiraChain(BaseModel):
    """One balance, end to end. There are two: ore, and COB concentrate.

    They are separate products with separate tonnages, assays and losses, and
    the mine's workbook keeps them as two tables rather than one. Summing them
    is what this screen used to do by accident -- the quality service reads
    inspection plants 1200 and 1210 together -- and it put a month of
    concentrate inside the ore chain's loss.
    """
    key:   str
    label: str
    #: What the chain covers, in a sentence, for the screen to print under the
    #: heading. KEEP DECLARED: without it response_model drops the key and the
    #: ore table stops saying it excludes concentrate, which is the one thing a
    #: reader needs to know to trust the number.
    note:  str
    stages: list[AmiraStage]
    total:  AmiraTotal
    #: The stages in THIS chain that have no source yet, by label.
    pending_stages: list[str]


class AmiraResponse(BaseModel):
    from_date: str
    to_date:   str
    # THE ORE CHAIN, kept at the top level so a caller written against the
    # single-chain shape still gets a coherent answer. Identical to
    # chains[0].stages / chains[0].total.
    stages:    list[AmiraStage]
    total:     AmiraTotal
    #: Both balances, ore first. The screen renders one table per chain.
    chains:    list[AmiraChain]
    cr2o3_to_cr: float
    # THE TERM MONETARY CHROMIUM LOSS IS PRICED WITH, since migration 186:
    # Rs per tonne of Cr2O3. A loss in MT of chromium is divided by cr2o3_to_cr
    # above to get the oxide tonnage, then multiplied by this. Published so the
    # screen can show the figure behind the money rather than a factor nobody
    # can point at.
    #
    # KEEP DECLARED -- response_model drops any field the schema does not name,
    # so leaving it out sends the rate footnote to the browser without the one
    # number it is now about.
    cr2o3_value_per_t:         float | None = None
    # The three terms behind the OLD ferro-chrome route, kept because they are
    # what every figure filed before migration 186 was computed from. AMIRA no
    # longer prices with them; a report re-run over an earlier month still has
    # to be able to say what it used.
    #
    # OPTIONAL SINCE MIGRATION 143, because they now come from an
    # effective-dated table rather than from constants in the service. If no
    # period can be read -- none filed, or minehub unreachable -- they are
    # None and every Monetary Chromium Loss on the screen is blank, which is
    # the deliberate choice: an unpriced loss is better than one priced at a
    # number nobody can point at. Declared None-able so that state survives
    # the response model instead of failing validation and turning a blank
    # footnote into a 500.
    nsr_per_mt_fecr:           float | None = None
    variable_cost_per_mt_fecr: float | None = None
    contribution_per_mt_fecr:  float | None = None
    fecr_cr_content:           float | None = None
    #: Which period priced this report, and whether it is current.
    #  Without these two people run the same month a rate-change apart, get
    #  different figures, and have nothing on the screen to explain it.
    rate_effective_from: str | None = None
    rate_source:         str | None = None
    rate_available:      bool = False
    rate_stale:          bool = False
    rate_note:           str | None = None
    pending_stages:    list[str]
    plant_qty_mirrors_despatch: bool
