"""One background job at a time, across the API's two workers.

The API runs two gunicorn workers, and every loop started in main.py's
lifespan runs in BOTH. For the mirrors that meant two copies writing the same
rows at the same moment and queueing on each other's row locks: from
pg_stat_statements on 16 Dec 2026, an INSERT into usage_session that
normally takes 5 ms had waited up to 299 s, usage_page_view 272 s, and the
market collector's mineral_price insert 35 s. For the 07:00 insights digest it
meant the same 25-second model call made and paid for twice.

    with exclusive("usage_mirror") as mine:
        if not mine:
            return            # the other worker has it this time
        ...

A Postgres session-level advisory lock, taken with TRY so the loser skips its
turn instead of queueing. It is held on a connection of its own, committed at
once so that connection sits idle rather than idle-in-transaction while the
job runs. If minehub is not configured there is nothing to coordinate on and
the job simply runs.

Two-key form, namespace JOB_NS, so these locks cannot collide with any other
advisory lock in the database (punch_sync keeps its own single-key lock).
"""

from __future__ import annotations

import logging
import zlib
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import text

from app import minehub_db

logger = logging.getLogger(__name__)

JOB_NS = 4207  # namespace for the first key; any constant unique to this module


def _key(name: str) -> int:
    # crc32 is stable across processes and Python versions, unlike hash().
    # Folded into the signed int4 range the two-key lock takes.
    v = zlib.crc32(name.encode("utf-8"))
    return v - (1 << 32) if v >= (1 << 31) else v


@contextmanager
def exclusive(name: str) -> Iterator[bool]:
    """Yield True if this process holds the job's lock, False if another does."""
    if minehub_db.engine is None:
        yield True
        return
    k = _key(name)
    try:
        conn = minehub_db.engine.connect()
    except Exception:                                    # noqa: BLE001
        # The database the lock lives in is down; so is everything the job
        # would write. Skip the turn rather than run unguarded.
        logger.warning("job lock %s: minehub unreachable, skipping", name)
        yield False
        return
    got = False
    try:
        got = bool(conn.execute(text("SELECT pg_try_advisory_lock(:ns, :k)"),
                                {"ns": JOB_NS, "k": k}).scalar())
        conn.commit()
        yield got
    finally:
        try:
            if got:
                conn.execute(text("SELECT pg_advisory_unlock(:ns, :k)"),
                             {"ns": JOB_NS, "k": k})
                conn.commit()
        finally:
            conn.close()
