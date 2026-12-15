"""Where a machine can be in its life, as the mine defines it.

Fourteen places used to carry their own list of which stages mean "not
working". Each was asking one of a handful of questions, and the answers now
live in asset_stage as a column each, set from the screen.

The fallbacks matter. Every read here falls back to the behaviour the code had
before migration 206, so a database that has not taken 206 yet -- or a query
that runs while the table is briefly unreadable -- behaves as it always did
rather than deciding the fleet is empty. A master that fails open to "nothing
counts" would quietly empty every production figure on the dashboard.
"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

# What the code did before the master existed, kept as the floor.
FALLBACK_IN_FLEET = ("ACTIVE", "MAINTENANCE", "STANDBY", "IDLE", "OFF_ROAD")
FALLBACK_IN_SERVICE = ("ACTIVE", "MAINTENANCE", "STANDBY", "IDLE")
FALLBACK_ON_SHEET = ("ACTIVE", "MAINTENANCE")
FALLBACK_CAN_DEPLOY = FALLBACK_IN_FLEET
FALLBACK_RETIRED = ("DISPOSED", "SCRAPPED", "CANNIBALISED")

_FLAGS = ("in_fleet", "in_service", "on_sheet", "can_deploy",
          "expects_return", "needs_dispose_right")


def _codes(db: Session, flag: str, fallback: tuple[str, ...]) -> tuple[str, ...]:
    if flag not in _FLAGS:                      # never interpolate a caller's word
        raise ValueError(f"unknown stage flag {flag!r}")
    try:
        rows = db.execute(text(
            f"SELECT code FROM asset_stage WHERE {flag} AND is_active "
            "ORDER BY sort_order")).scalars().all()
    except Exception:
        return fallback
    return tuple(rows) or fallback


def in_fleet(db: Session) -> tuple[str, ...]:
    """Counts in productivity, fuel, manpower and the shift report."""
    return _codes(db, "in_fleet", FALLBACK_IN_FLEET)


def in_service(db: Session) -> tuple[str, ...]:
    """The Equipment 360 "In service" filter. Deliberately wider than the
    sheet: the register calls a machine on standby in service; the morning
    sheet does not ask about it."""
    return _codes(db, "in_service", FALLBACK_IN_SERVICE)


def on_sheet(db: Session) -> tuple[str, ...]:
    """The pre-deployment sheet asks about these each morning."""
    return _codes(db, "on_sheet", FALLBACK_ON_SHEET)


def can_deploy(db: Session) -> tuple[str, ...]:
    return _codes(db, "can_deploy", FALLBACK_CAN_DEPLOY)


def retired(db: Session) -> set[str]:
    """The other side of in_fleet: machines the mine no longer counts.

    Returned as the complement of in_fleet over the whole list rather than as
    a flag of its own, so the two can never disagree.
    """
    try:
        rows = db.execute(text(
            "SELECT code FROM asset_stage WHERE NOT in_fleet")).scalars().all()
    except Exception:
        return set(FALLBACK_RETIRED)
    return set(rows) or set(FALLBACK_RETIRED)


def all_stages(db: Session) -> list[dict]:
    """The whole list with its flags, for the screens that edit it."""
    try:
        return [dict(r) for r in db.execute(text(
            "SELECT stage_id, code, label, sort_order, is_active, in_fleet, "
            "       in_service, on_sheet, can_deploy, expects_return, "
            "       needs_dispose_right, is_system "
            "  FROM asset_stage ORDER BY sort_order, code")).mappings().all()]
    except Exception:
        return []


def labels(db: Session) -> dict[str, str]:
    """Code to the mine's own word for it, for anything shown to a person."""
    try:
        return {r[0]: r[1] for r in db.execute(
            text("SELECT code, label FROM asset_stage")).all()}
    except Exception:
        return {}
