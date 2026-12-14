"""How the shift starts for the person, not the machine.

The pre-deployment sheet records what every machine is before the shift begins.
Nothing records what the people are, and at a mine that is the same kind of
fact: somebody who has not slept is a hazard in the way a machine with soft
brakes is a hazard, and both are knowable before the shift rather than after.

THE RULE THAT DECIDES WHETHER ANY OF THIS IS TRUE DATA: an answer must never
cost the person anything. The moment "Unwell" means being sent home unpaid,
everybody taps OK forever and the table becomes an expensive random number
generator. That is a promise the organisation makes, not something code can
enforce -- but the code can at least avoid handing line managers the weapon.
Which is why there is no endpoint here that returns one named person's answers.
`mine` returns your own. `summary` returns counts. There is deliberately
nothing in between, and adding it should require someone to argue for it.
"""
from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.minehub_db import get_minehub_db
from app.services.predeployment import shift_now

router = APIRouter(prefix="/api/checkin", tags=["Daily check-in"])

STATES = ("FRESH", "OK", "TIRED", "UNWELL", "STRESSED")

# What each answer is called on screen, kept here so the summary and the prompt
# cannot drift apart into two vocabularies for one scale.
LABEL = {"FRESH": "Fresh", "OK": "OK", "TIRED": "Tired",
         "UNWELL": "Unwell", "STRESSED": "Stressed"}

# Which answers are worth somebody acting on. Not a severity ranking -- a
# roster question and a welfare question are different questions.
NEEDS_A_WORD = ("UNWELL", "STRESSED")

# Below this many answers in a group, the breakdown is withheld and only the
# total is reported. Five is a judgement, not a standard: small enough that the
# summary stays useful on an ordinary day, large enough that a reader holding
# the roster cannot work backwards to a person. Raise it rather than lower it.
SMALL = 5


def _always_ask() -> bool:
    """Ask again on every sign-in, and let a new answer replace the old one.

    FOR BUILDING AND DEMONSTRATING THIS, NOT FOR RUNNING IT. Once a day is the
    whole design: it is what makes the answers comparable day to day, and what
    stops the prompt becoming the thing people click past on the way to work.

    Hung off app_env rather than a flag of its own so it cannot be left on by
    accident. app_env is already what decides whether the session cookie is
    marked secure and whether a placeholder signing key is fatal, so a
    deployment that got it wrong has louder problems than this one -- and in
    production this returns False without anybody having to remember it.
    """
    return get_settings().app_env.lower() != "production"


def _actor(request: Request) -> str | None:
    return getattr(request.state, "emp_id", None)


def _working_day(db: Session) -> date:
    """Which day an answer belongs to.

    Somebody signing in at 00:40 for a C shift that began at 22:00 is answering
    for a shift that started yesterday, and calling that a new day would split
    one shift's answers across two dates and make the night shift look like two
    half-empty ones. Before 05:00 the answer belongs to the day before.
    """
    return db.execute(text(
        "SELECT (CASE WHEN EXTRACT(hour FROM now()) < 5 "
        "             THEN CURRENT_DATE - 1 ELSE CURRENT_DATE END)::date"
    )).scalar()


@router.get("/mine")
def my_checkin(request: Request, db: Session = Depends(get_minehub_db)) -> dict:
    """Have I answered for today, and what are the choices?

    The prompt asks this before it shows itself. A prompt that appears and then
    disappears once the answer loads is worse than a half-second wait.
    """
    emp_id = _actor(request)
    if not emp_id:
        raise HTTPException(401, "Sign in first.")

    day = _working_day(db)
    row = db.execute(text(
        "SELECT state, shift_code, created_at FROM daily_checkin "
        " WHERE emp_id = :e AND for_day = :d"
    ), {"e": emp_id, "d": day}).mappings().first()

    return {
        "day": day.isoformat(),
        # Outside production, report nothing as answered so the prompt opens
        # on every sign-in. The row is still there and still readable below.
        "answered": (row is not None) and not _always_ask(),
        "really_answered": row is not None,
        "always_ask": _always_ask(),
        "state": row["state"] if row else None,
        "shift": (row["shift_code"] if row else None) or shift_now(db),
        "choices": [{"state": s, "label": LABEL[s]} for s in STATES],
    }


@router.post("")
def record_checkin(request: Request, body: dict = Body(...),
                   db: Session = Depends(get_minehub_db)) -> dict:
    """Record one answer, once, for today."""
    emp_id = _actor(request)
    if not emp_id:
        raise HTTPException(401, "Sign in first.")

    state = str(body.get("state") or "").strip().upper()
    if state not in STATES:
        raise HTTPException(400, "That is not one of the answers.")

    day = _working_day(db)
    shift = body.get("shift_code") or shift_now(db)

    try:
        db.execute(text(
            "INSERT INTO daily_checkin (emp_id, for_day, state, shift_code, source) "
            "VALUES (:e, :d, :s, :sh, 'DASHBOARD')"
        ), {"e": emp_id, "d": day, "s": state, "sh": shift})
        db.commit()
    except IntegrityError:
        db.rollback()
        if _always_ask():
            # Building or demonstrating: let the new answer take the old one's
            # place, so testing the screen twice in a day shows what answering
            # it actually does rather than the message that says you already
            # did. The unique index still stands -- this replaces, it does not
            # accumulate a second row.
            db.execute(text(
                "UPDATE daily_checkin SET state = :s, shift_code = :sh, "
                "       created_at = now() "
                " WHERE emp_id = :e AND for_day = :d"
            ), {"s": state, "sh": shift, "e": emp_id, "d": day})
            db.commit()
        else:
            # Already answered today. A double-submit from an impatient click
            # is not an error worth showing anybody -- the answer they already
            # gave stands, and saying so is the whole of the correct behaviour.
            had = db.execute(text(
                "SELECT state FROM daily_checkin WHERE emp_id = :e AND for_day = :d"
            ), {"e": emp_id, "d": day}).scalar()
            return {"ok": True, "already": True, "state": had,
                    "message": "Thanks — you have already answered today."}

    said = {"FRESH":    "Good. Have a safe shift.",
            "OK":       "Thanks. Have a safe shift.",
            "TIRED":    "Thanks for saying so. Take your breaks.",
            "UNWELL":   "Thanks for saying so. Please tell your supervisor "
                        "before you start.",
            "STRESSED": "Thanks for saying so. Please talk to someone "
                        "before you start."}[state]
    return {"ok": True, "already": False, "state": state,
            "shift": shift, "day": day.isoformat(), "message": said}


@router.get("/summary")
def summary(request: Request, days: int = 14,
            db: Session = Depends(get_minehub_db)) -> dict:
    """Counts, never names.

    A supervisor who can see yesterday's answers from their own team will
    manage people with them, and the week after that everybody taps OK forever.
    So this returns how many, by day and by shift, and no identity reaches the
    caller at any point -- not even for the answers that need acting on, where
    "two people on C shift" is the actionable part and the names are a matter
    for the person who already knows who was on C shift.
    """
    if not _actor(request):
        raise HTTPException(401, "Sign in first.")
    days = max(1, min(int(days or 14), 90))
    since = _working_day(db) - timedelta(days=days - 1)

    by_day = db.execute(text("""
        SELECT for_day, state, count(*) AS n
          FROM daily_checkin WHERE for_day >= :since
         GROUP BY for_day, state ORDER BY for_day DESC
    """), {"since": since}).mappings().all()

    by_shift = db.execute(text("""
        SELECT COALESCE(shift_code, 'GENERAL') AS shift, state, count(*) AS n
          FROM daily_checkin WHERE for_day >= :since
         GROUP BY COALESCE(shift_code, 'GENERAL'), state
         ORDER BY shift
    """), {"since": since}).mappings().all()

    today = _working_day(db)
    answered_today = db.execute(text(
        "SELECT count(*) FROM daily_checkin WHERE for_day = :d"), {"d": today}).scalar()
    need_a_word = db.execute(text(
        "SELECT count(*) FROM daily_checkin WHERE for_day = :d AND state = ANY(:s)"
    ), {"d": today, "s": list(NEEDS_A_WORD)}).scalar()

    def fold(rows, key):
        """Counts by group -- but not when the group is small enough to name
        somebody.

        "Counts, never names" is not kept by leaving the name column out. If C
        shift has three people on it and the breakdown says C shift reported one
        Unwell, anybody who knows the roster has narrowed it to three people,
        and on a quiet day to one. The promise made on the prompt -- nobody sees
        your answer against your name -- would then be false in exactly the
        cases where it matters most, because the people most likely to be
        identified are the ones who answered something unusual.

        So a group holding fewer than SMALL answers reports its total and
        nothing else. Suppressed rather than dropped: a day that vanishes looks
        like a day nobody answered, which is a different and misleading fact.
        """
        out: dict = {}
        for r in rows:
            k = r[key].isoformat() if hasattr(r[key], "isoformat") else r[key]
            out.setdefault(k, {s: 0 for s in STATES})[r["state"]] = r["n"]
        folded = []
        for k, v in out.items():
            total = sum(v.values())
            if total < SMALL:
                folded.append({key: k, "total": total, "withheld": True})
            else:
                folded.append({key: k, **v, "total": total, "withheld": False})
        return folded

    return {"since": since.isoformat(), "days": days,
            "today": today.isoformat(),
            "answered_today": answered_today,
            # On a day when three people have answered, "1 needs a word" is a
            # name to anybody who can see who signed in. Withheld until there
            # are enough answers for the figure to be about the mine rather
            # than about a person.
            "need_a_word_today": need_a_word if answered_today >= SMALL else None,
            "need_a_word_withheld": answered_today < SMALL,
            "small_group_floor": SMALL,
            "by_day": fold(by_day, "for_day"),
            "by_shift": fold(by_shift, "shift"),
            "labels": LABEL}
