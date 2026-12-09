"""Notes that reach people.

── WHY THIS EXISTS ──────────────────────────────────────────────────────────
Three equipment modification requests sat open on this platform for thirty-
seven days. An eddy pump attachment for bottom-pit silt evacuation, a bucket
to crusher conversion, a gravity to pressurised sprinkling change. Every one
of them was written by somebody who expected an answer, and nobody was ever
told they existed: notes had no route to the bell, the platform has no email
and no push, and the only way to discover a note was to open the tab it was
on and look.

A message nobody is told about is not a message. It is a diary.

── WHO HEARS WHAT ───────────────────────────────────────────────────────────
Volume is what kills a notification system, so the audience is the narrowest
one that is still correct:

  a new note that mentions people   -> exactly those people
  a new note that mentions nobody   -> everyone who works with the register
  a reply                           -> the thread, not the estate

That last rule is the one that matters as the mine starts using this. A
busy thread must not put a bell on ninety screens for every line of a
conversation between two people, and the people already in that conversation
are precisely the ones who want to hear the next line.

The writer never hears their own note. Nobody needs telling what they just
typed.

── WHEN IT STOPS ────────────────────────────────────────────────────────────
Closed when the note is resolved or taken down, because the bell's job is
what is outstanding, not what has ever happened. Resolving the top of a
thread closes its replies too -- the question was answered, so the replies
asking it are not still waiting.

Reopening raises a fresh episode rather than reviving the old one. The old
one was read and cleared in good faith; a note that comes back is news
again, and news is an episode.
"""
from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

KIND = "Note"
#: Everything this module raises. The bell matches on it, and _record() in the
#: alerts router must never be allowed to evaluate it -- that function closes
#: anything in a family it did not find, and it has no idea what a note is.
FAMILY = "note-"

#: The most of a note the bell will carry. The bell is an index, not a reader.
EXCERPT = 180


def _excerpt(body: str) -> str:
    said = " ".join((body or "").split())
    return said if len(said) <= EXCERPT else said[:EXCERPT - 1].rstrip() + "\u2026"


def participants(db: Session, *, top_id: int) -> set[str]:
    """Everybody who has written in a thread, so a reply reaches them."""
    rows = db.execute(text("""
        SELECT DISTINCT author_emp_id FROM comment
         WHERE deleted_at IS NULL
           AND (comment_id = :top OR parent_id = :top)
    """), {"top": top_id}).scalars().all()
    return {r for r in rows if r}


def announce(db: Session, *, comment_id: int, author: str, author_name: str,
             thing: str, body: str, mentions: list[str],
             is_reply: bool, top_id: int | None, reopened: bool = False) -> None:
    """Put a note in the bells of the people it is for.

    Never raises. A note that saved but could not be announced is a worse
    outcome than one that announced late, so a failure here is logged and
    swallowed rather than rolled back over the top of the note itself.
    """
    try:
        who: list[str] | None
        if mentions:
            who = sorted(set(mentions) - {author})
            title = (f"{author_name} asked for you on {thing}"
                     if not is_reply else
                     f"{author_name} replied to you on {thing}")
        elif is_reply and top_id:
            who = sorted(participants(db, top_id=top_id) - {author})
            title = f"{author_name} replied on {thing}"
        else:
            # Nobody named, and the start of a thread: the mine at large.
            # alerts.py narrows this to people who can open the register.
            who = None
            title = (f"{author_name} reopened a note on {thing}" if reopened
                     else f"{author_name} wrote a note on {thing}")

        if who is not None and not who:
            return                       # addressed only to its own author

        db.execute(text("""
            INSERT INTO platform_alert
                   (alert_key, kind, title, detail, severity, audience,
                    since_at, last_seen_at)
            VALUES (:k, :kind, :t, :d, 'WARN', :aud, now(), now())
            ON CONFLICT (alert_key) WHERE resolved_at IS NULL
            DO UPDATE SET last_seen_at = now(),
                          title    = EXCLUDED.title,
                          detail   = EXCLUDED.detail,
                          audience = EXCLUDED.audience
        """), {"k": f"{FAMILY}{comment_id}", "kind": KIND, "t": title,
               "d": _excerpt(body), "aud": who})
    except Exception:                                        # noqa: BLE001
        logger.warning("Could not announce note %s", comment_id, exc_info=True)


def silence(db: Session, *, comment_ids: list[int]) -> None:
    """Close the episodes for notes that are resolved or gone."""
    if not comment_ids:
        return
    try:
        db.execute(text("""
            UPDATE platform_alert SET resolved_at = now()
             WHERE resolved_at IS NULL AND alert_key = ANY(:keys)
        """), {"keys": [f"{FAMILY}{i}" for i in comment_ids]})
    except Exception:                                        # noqa: BLE001
        logger.warning("Could not close note alerts %s", comment_ids, exc_info=True)


def thread_ids(db: Session, *, comment_id: int) -> list[int]:
    """A note and its replies, for closing a whole question at once."""
    try:
        return [comment_id, *db.execute(text(
            "SELECT comment_id FROM comment WHERE parent_id = :id"),
            {"id": comment_id}).scalars().all()]
    except Exception:                                        # noqa: BLE001
        return [comment_id]
