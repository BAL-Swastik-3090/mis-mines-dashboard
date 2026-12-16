"""Answer a repeated SAP read from memory until SAP has written something.

Why. The same SAP figures are asked for thousands of times a day -- the stock
and despatch sums each ran about 4,700 times between 3 Nov and 16 Dec 2026
(pg_stat_statements) -- while SAP loads the feed in batches: in a ten-minute
watch on 16 Dec its quality and despatch tables did not change once. Every
one of those repeats did the full work again.

HOW IT STAYS RIGHT. Not by a timer. Each cached answer remembers the
insert/update/delete counters (pg_stat_user_tables) of the SAP tables its
query read, and is used only while those counters have not moved. The moment
the SAP sync writes to one of them, every answer that read it is recomputed on
the next ask; answers over other tables stay. The counters are re-read at most
every VERSION_SECONDS, so the longest a screen can trail a SAP load is about
that long -- which is far shorter than SAP's own loading interval.

WHAT IS NEVER CACHED -- the query is run as before:
  * anything that is not a plain SELECT / WITH;
  * a query reading any table that is not in sap_odata_api (a minehub table
    can change because somebody pressed Save, and that must show at once);
  * a query whose tables cannot all be identified, or that uses the clock
    (now(), CURRENT_TIMESTAMP, ...); CURRENT_DATE is fine because the date is
    part of the key;
  * a result over MAX_ROWS rows;
  * reads that went to MySQL because the feed was down (sap_session yields the
    MySQL session then, and this is not involved).

It lives in each API worker's memory, LRU-capped at MAX_ENTRIES.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import OrderedDict
from datetime import date

from sqlalchemy import text

logger = logging.getLogger(__name__)

VERSION_SECONDS = 30
MAX_ENTRIES = 600
MAX_ROWS = 20_000

_lock = threading.Lock()
_entries: "OrderedDict[tuple, tuple[tuple, object]]" = OrderedDict()
_deps: dict[str, tuple[int, ...] | None] = {}      # sql -> base table oids, or None
_versions: dict[int, tuple] = {}                    # oid -> counters
_versions_at = 0.0
stats = {"hits": 0, "misses": 0, "skipped": 0}

_REL = re.compile(r'\b(?:FROM|JOIN)\s+((?:"?[A-Za-z_][\w$]*"?\.)?"?[A-Za-z_][\w$]*"?)', re.I)
_CTE = re.compile(r'(?:\bWITH(?:\s+RECURSIVE)?|,)\s*([A-Za-z_][\w$]*)\s+AS\s*\(', re.I)
_CLOCK = re.compile(r'\b(now\s*\(|current_timestamp|current_time\b|localtime|'
                    r'clock_timestamp|statement_timestamp|random\s*\()', re.I)
_COMMENT = re.compile(r'--[^\n]*|/\*.*?\*/', re.S)


def _sql_text(sql) -> str:
    return str(sql)


def _resolve(pg, sql: str) -> tuple[int, ...] | None:
    """Base-table oids the query reads, if every one is in sap_odata_api."""
    body = _COMMENT.sub(" ", sql)
    head = body.lstrip().split(None, 1)[0].upper() if body.strip() else ""
    if head not in ("SELECT", "WITH", "(") or _CLOCK.search(body):
        return None
    ctes = {m.group(1).lower() for m in _CTE.finditer(body)}
    names = {m.group(1) for m in _REL.finditer(body)}
    names = {n for n in names if n.strip('"').lower() not in ctes}
    if not names:
        return None
    oids: set[int] = set()
    for n in names:
        oid = pg.execute(text("SELECT to_regclass(:n)::oid"), {"n": n}).scalar()
        if oid is None:
            return None
        oids.add(int(oid))
    # Views expand to the tables under them, all the way down.
    rows = pg.execute(text("""
        WITH RECURSIVE r(oid) AS (
            SELECT unnest(CAST(:o AS oid[]))
            UNION
            SELECT d.refobjid FROM r
              JOIN pg_rewrite w ON w.ev_class = r.oid
              JOIN pg_depend d ON d.objid = w.oid AND d.classid = 'pg_rewrite'::regclass
                              AND d.refclassid = 'pg_class'::regclass
                              AND d.refobjid <> r.oid
        )
        SELECT c.oid, c.relkind, n.nspname
          FROM r JOIN pg_class c ON c.oid = r.oid
          JOIN pg_namespace n ON n.oid = c.relnamespace"""),
        {"o": sorted(oids)}).all()
    base = []
    for oid, kind, nsp in rows:
        if kind in ("v", "m"):
            continue
        if nsp != "sap_odata_api":
            return None
        base.append(int(oid))
    return tuple(sorted(base)) or None


def _refresh_versions(pg) -> None:
    global _versions_at
    now = time.monotonic()
    if now - _versions_at < VERSION_SECONDS:
        return
    rows = pg.execute(text(
        "SELECT relid, n_tup_ins, n_tup_upd, n_tup_del FROM pg_stat_user_tables "
        "WHERE schemaname = 'sap_odata_api'")).all()
    with _lock:
        _versions.clear()
        _versions.update({int(r[0]): (r[1], r[2], r[3]) for r in rows})
        _versions_at = now


def _key(sql: str, params) -> tuple:
    try:
        p = tuple(sorted((k, repr(v)) for k, v in (params or {}).items()))
    except Exception:                                    # noqa: BLE001
        p = (repr(params),)
    return (sql, p, date.today())


class CachingSession:
    """Stands in for the feed session inside sap_session. Only execute() is
    different; everything else goes straight to the real session."""

    def __init__(self, pg):
        self._pg = pg

    def __getattr__(self, name):
        return getattr(self._pg, name)

    def execute(self, statement, params=None, *args, **kwargs):
        if args or kwargs:
            return self._pg.execute(statement, params, *args, **kwargs)
        try:
            sql = _sql_text(statement)
            if sql not in _deps:
                # In a savepoint: a catalogue lookup that fails must not
                # abort the transaction the real query is about to run in.
                with self._pg.begin_nested():
                    _deps[sql] = _resolve(self._pg, sql)
            deps = _deps[sql]
            if deps is None:
                stats["skipped"] += 1
                return self._pg.execute(statement, params)
            with self._pg.begin_nested():
                _refresh_versions(self._pg)
            ver = tuple(_versions.get(o) for o in deps)
            key = _key(sql, params)
            with _lock:
                hit = _entries.get(key)
                if hit and hit[0] == ver:
                    _entries.move_to_end(key)
                    stats["hits"] += 1
                    return hit[1]()
        except Exception:                                # noqa: BLE001
            # Anything wrong in the cache's own bookkeeping: run the query.
            logger.debug("sap cache bypassed", exc_info=True)
            return self._pg.execute(statement, params)

        frozen = self._pg.execute(statement, params).freeze()
        stats["misses"] += 1
        if len(frozen.data) <= MAX_ROWS:
            with _lock:
                _entries[key] = (ver, frozen)
                _entries.move_to_end(key)
                while len(_entries) > MAX_ENTRIES:
                    _entries.popitem(last=False)
        return frozen()


def summary() -> dict:
    total = stats["hits"] + stats["misses"]
    return {**stats, "entries": len(_entries),
            "hit_rate": round(stats["hits"] / total, 3) if total else None}
