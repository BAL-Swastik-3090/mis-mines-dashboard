"""Keep sap_copy level with the SAP feed, so SAP reads can use an index.

The feed's quality and despatch tables are not indexed for the questions the
screens ask, and they are not ours to index (migration 225 has the numbers).
This keeps an indexed copy of each in schema sap_copy; sap_source.sap_session
reads it in preference to the feed while it is fresh, and ignores it when not.

A PASS, per table, in ONE transaction (so a reader sees the copy before the
pass or after it, never halfway):

  1. read the feed once into a temp table, with row_hash = md5(whole row);
  2. delete copy rows whose (primary key, row_hash) the feed no longer has --
     rows SAP deleted, and the old version of rows SAP changed;
  3. insert feed rows whose primary key the copy does not have -- new rows,
     and the new version of changed ones.

An unchanged row is never rewritten, so a quiet pass writes nothing. There is
no sync timestamp on the feed to work incrementally from (sap_source.py says
why), and the whole-row hash is what makes a full comparison cheap.

It runs in one API worker at a time (job_lock), every SYNC_SECONDS.

ONLY WHEN SAP HAS WRITTEN. A full comparison reads the whole feed -- 9.3 s on
16 Dec 2026 for both tables -- and the feed is loaded in batches; it did not
change once in a ten-minute watch. Comparing every three minutes regardless
would have cost the database more than the screen reads the copy saves. So a
pass first reads the feed tables' insert/update/delete counters from
pg_stat_user_tables. Unchanged since the last full comparison means unchanged
feed, and the pass only records that the copy is still level.

Why that is safe: the counters are read BEFORE the comparison reads the feed.
A write that lands between the two is already in the copy and moves the
counters too, so the next pass compares again -- redundant, never missed. A
counter reset (stats reset, server restart) also reads as "moved". And a full
comparison runs every FULL_EVERY_HOURS whatever the counters say.
"""
from __future__ import annotations

import json
import logging
import time

from sqlalchemy import bindparam, text

from app.services.job_lock import exclusive

logger = logging.getLogger(__name__)

SYNC_SECONDS = 180
FULL_EVERY_HOURS = 6
# A copy older than this is not used; reads go to the feed instead. Three
# missed passes, so one slow pass or a restart does not flip the source.
FRESH_MINUTES = 10

# The feed tables behind TABLES, whose counters say whether SAP wrote.
FEED_TABLES = ("quality_inspect", "zsd_outbound_despatch")

# copy table -> (feed relation, primary key)
TABLES: dict[str, tuple[str, tuple[str, ...]]] = {
    "pp_quality_inspection": ("sap_odata_api.pp_quality_inspection",
                              ("lot_number", "node_number", "inspec_char_no")),
    "zsd_outbound_despatch": ("sap_odata_api.zsd_outbound_despatch",
                              ("gateinno", "deliveryno", "gateoutno")),
}


def _sync_table(conn, name: str, feed: str, key: tuple[str, ...]) -> dict:
    on_key = " AND ".join(f"s.{k} = c.{k}" for k in key)
    conn.execute(text("SET LOCAL lock_timeout = '5s'"))
    conn.execute(text(f"""
        CREATE TEMP TABLE _feed ON COMMIT DROP AS
        SELECT v.*, md5(v::text) AS row_hash FROM {feed} v"""))
    feed_rows = conn.execute(text("SELECT count(*) FROM _feed")).scalar()
    if not feed_rows:
        # An empty feed is an outage, not a mine with no history. Leave the
        # copy as it was; its age will take it out of use if this persists.
        raise RuntimeError(f"{feed} returned no rows; copy left unchanged")
    removed = conn.execute(text(f"""
        DELETE FROM sap_copy.{name} c
         WHERE NOT EXISTS (SELECT 1 FROM _feed s
                            WHERE {on_key} AND s.row_hash = c.row_hash)""")).rowcount
    added = conn.execute(text(f"""
        INSERT INTO sap_copy.{name}
        SELECT s.* FROM _feed s
         WHERE NOT EXISTS (SELECT 1 FROM sap_copy.{name} c WHERE {on_key})""")).rowcount
    copy_rows = conn.execute(text(f"SELECT count(*) FROM sap_copy.{name}")).scalar()
    if copy_rows != feed_rows:
        # Cannot happen with a primary key on both sides; if it does, the
        # copy is wrong and must not be committed.
        raise RuntimeError(f"{name}: copy {copy_rows} rows vs feed {feed_rows}")
    return {"added": added, "removed": removed, "rows": copy_rows}


def run_once() -> dict | None:
    """One pass over both tables. None if the other worker holds the job."""
    from app import minehub_db
    if minehub_db.engine is None:
        return None
    with exclusive("sap_copy") as mine:
        if not mine:
            return None
        started = time.perf_counter()
        with minehub_db.engine.connect() as conn:
            stats = {r[0]: [r[1], r[2], r[3]] for r in conn.execute(text("""
                SELECT relname, n_tup_ins, n_tup_upd, n_tup_del
                  FROM pg_stat_user_tables
                 WHERE schemaname = 'sap_odata_api' AND relname IN :t"""
                ).bindparams(bindparam("t", expanding=True)),
                {"t": list(FEED_TABLES)})}
            prev = conn.execute(text("""
                SELECT feed_stats,
                       last_full_at > now() - make_interval(hours => :h)
                  FROM sap_copy.sap_copy_sync WHERE sync_id = 1"""),
                {"h": FULL_EVERY_HOURS}).one()
        if (len(stats) == len(FEED_TABLES) and prev[0] == stats and prev[1]
                and prev[0] is not None):
            # SAP has not written since the copy was last compared: it is
            # still level. Say so, so the copy stays in use.
            with minehub_db.engine.begin() as conn:
                conn.execute(text("""
                    UPDATE sap_copy.sap_copy_sync
                       SET last_run_at = now(), last_ok_at = now(),
                           last_seconds = :secs, last_changed = '{}'::jsonb,
                           last_error = NULL
                     WHERE sync_id = 1"""),
                    {"secs": round(time.perf_counter() - started, 2)})
            return {"seconds": 0, "changed": {}, "error": None, "skipped": True}

        changed: dict = {}
        error = None
        for name, (feed, key) in TABLES.items():
            try:
                with minehub_db.engine.begin() as conn:
                    changed[name] = _sync_table(conn, name, feed, key)
            except Exception as exc:                     # noqa: BLE001
                error = f"{name}: {exc}"[:500]
                logger.warning("sap copy: %s", error)
        secs = round(time.perf_counter() - started, 2)
        with minehub_db.engine.begin() as conn:
            conn.execute(text("""
                UPDATE sap_copy.sap_copy_sync
                   SET last_run_at = now(),
                       last_ok_at = CASE WHEN CAST(:err AS text) IS NULL
                                         THEN now() ELSE last_ok_at END,
                       last_seconds = :secs,
                       last_changed = CAST(:chg AS jsonb),
                       last_error = CAST(:err AS text),
                       last_full_at = CASE WHEN CAST(:err AS text) IS NULL
                                           THEN now() ELSE last_full_at END,
                       feed_stats = CASE WHEN CAST(:err AS text) IS NULL
                                         THEN CAST(:st AS jsonb) ELSE feed_stats END
                 WHERE sync_id = 1"""),
                {"err": error, "secs": secs, "chg": json.dumps(changed),
                 "st": json.dumps(stats)})
        return {"seconds": secs, "changed": changed, "error": error}
