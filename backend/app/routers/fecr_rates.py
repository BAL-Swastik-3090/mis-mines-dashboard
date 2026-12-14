"""The contribution rate AMIRA prices lost chromium at — the entry form.

What this writes is not a production figure. It is a market price, a cost and
a product spec, and every Contribution Loss figure on the AMIRA screen for the
months a period covers is calculated from it. So the permissions are its own
(fecrrate.view / fecrrate.edit, migration 143) rather than borrowed from the
dashboard, and the edit code is marked sensitive.

Checked against request.state.permissions the way rom_stack and rom_entry do
it, and the gate is also declared in main.py's _PERMISSION_RULES on
/api/fecr-rates. The check here is not the belt to that braces: the rule in
main.py says who may reach the router at all, this says who may WRITE.

A PERIOD IS ITS START DATE. There is no separate "add" and "edit" -- saving a
period that already exists corrects it, which is the same statement about the
same month. The response says which happened so the screen can tell the user,
rather than the form guessing from state it would get wrong the moment
somebody retyped a date.
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Request

from app.services import fecr_rates as fr

router = APIRouter(prefix="/api/fecr-rates", tags=["Contribution Rate"])

VIEW = "fecrrate.view"
EDIT = "fecrrate.edit"

# The screen offers the FeCr chromium content as a percentage and stores a
# fraction. Anything at or above 1 is a percentage somebody typed into the
# fraction box -- 60 rather than 0.60 -- and the table's own CHECK refuses it,
# but a constraint violation reaches the user as a 500. Caught here so the
# message says what to type.
_MAX_CONTENT = 1.0


def _actor(request: Request) -> str:
    return getattr(request.state, "emp_id", None) or "unknown"


def _require(request: Request, code: str, doing: str) -> None:
    held = getattr(request.state, "permissions", None) or set()
    if code not in held:
        raise HTTPException(403, f"You do not have permission to {doing}.")


def _may(request: Request, code: str) -> bool:
    return code in (getattr(request.state, "permissions", None) or set())


def _number(raw: object, what: str) -> float:
    try:
        v = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise HTTPException(400, f"{what} must be a number.")
    # NaN survives float() and every comparison against it is False, so it
    # would slip past a range check and reach the table as NULL-ish nonsense.
    if v != v:
        raise HTTPException(400, f"{what} must be a number.")
    return v


def _effective(raw: object) -> date:
    """The first of the month a period starts in.

    NORMALISED TO THE FIRST, because the read is monthly: rate_for() matches
    on the first of the month a report ends in. A period filed as the 14th
    would be stored faithfully and then never match anything between the 1st
    and the 13th -- it would simply appear not to have been saved. Taking the
    month is the honest reading of what the form asks for, and the form only
    offers a month.
    """
    if isinstance(raw, date):
        d = raw
    else:
        try:
            d = date.fromisoformat(str(raw or "")[:10])
        except ValueError:
            raise HTTPException(400, "Give the month this rate starts in.")
    return d.replace(day=1)


@router.get("", summary="Every contribution-rate period")
def get_periods(request: Request) -> dict:
    _require(request, VIEW, "read the contribution rates")
    try:
        periods = fr.list_periods()
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
    return {
        "periods": periods,
        # The screen hides Save on a read-only permission. The gate is this
        # router, not that button -- hiding a control is a courtesy.
        "may_edit": _may(request, EDIT),
    }


@router.get("/in-force", summary="The period that prices a given month")
def get_in_force(request: Request, on: date | None = None) -> dict:
    """What AMIRA would use for a report ending on `on` (default: today).

    Here so the form can show the consequence of what is about to be saved --
    which period a month currently resolves to -- without the screen
    reimplementing the "latest effective on or before" rule and getting it
    subtly different from the service.
    """
    _require(request, VIEW, "read the contribution rates")
    return fr.rate_for(on or date.today())


@router.post("", summary="File or correct a period")
def post_period(request: Request, body: dict) -> dict:
    _require(request, EDIT, "set the contribution rates")

    eff = _effective(body.get("effective_from"))
    nsr = _number(body.get("nsr_per_mt"), "NSR")
    var = _number(body.get("variable_cost_per_mt"), "Variable cost")
    cr = _number(body.get("fecr_cr_content"), "FeCr chromium content")
    oxide = _number(body.get("cr2o3_value_per_t"), "Cr2O3 value")

    # The same three rules the table's CHECK constraints enforce, stated here
    # so the user gets a sentence instead of a constraint name. The table
    # keeps them too: this process is not the only thing that can write.
    if nsr <= 0:
        raise HTTPException(400, "NSR must be more than zero.")
    if var < 0:
        raise HTTPException(400, "Variable cost cannot be negative.")
    if cr <= 0 or cr > _MAX_CONTENT:
        raise HTTPException(
            400, "FeCr chromium content is a fraction between 0 and 1 — "
                 "60% is 0.60, not 60.")
    # THE ONE TERM AMIRA NOW PRICES WITH, so a zero here is not a cheap period,
    # it is a month with no Monetary Chromium Loss at all. Refused rather than
    # saved, because the blank it would produce looks exactly like minehub
    # being unreachable.
    if oxide <= 0:
        raise HTTPException(400, "Cr2O3 value must be more than zero — "
                                 "it is the rate every Monetary Chromium Loss "
                                 "figure on AMIRA is calculated from.")

    # NOT AN ERROR. A period where cost exceeds NSR is what a bad market looks
    # like and the arithmetic handles it: contribution goes negative and the
    # screen prints it in brackets. Refusing it would refuse to record the
    # month somebody most needs to look back at. The caller is told, and
    # decides.
    warning = None
    if var > nsr:
        warning = ("Variable cost is above NSR, so contribution is negative. "
                   "Saved as given — AMIRA will show the loss cells in "
                   "brackets for the months this covers.")

    note = (str(body.get("note") or "").strip() or None)

    try:
        saved = fr.save_period(eff, nsr, var, cr, oxide, note,
                               _actor(request))
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))

    return {**saved, "warning": warning}


@router.delete("/{effective_from}", summary="Remove a period")
def remove_period(request: Request, effective_from: date) -> dict:
    """Remove a period filed against the wrong month.

    Correcting a date is not an edit: the date IS the key, so the wrong month
    has to go and the right one be filed. Everything the removed period priced
    falls back to the period before it, which is why the screen names those
    months before it asks.
    """
    _require(request, EDIT, "set the contribution rates")
    eff = effective_from.replace(day=1)
    try:
        gone = fr.delete_period(eff)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
    if not gone:
        raise HTTPException(404, "No rate period starts that month.")
    return {"removed": eff.isoformat()}
