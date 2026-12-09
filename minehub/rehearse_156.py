"""Rehearse migration 156 in a scratch schema, then roll back.

The discipline CLAUDE.md asks for, and the two traps it names:

  * The file uses unqualified names, so redirecting it means SET LOCAL
    search_path, not a string rewrite -- AND it also writes `minehub.` by
    hand in the trigger function and the backfill, so those are rewritten
    too. Miss either and the statements run against live minehub, do
    nothing because they are IF NOT EXISTS, and the comparison afterwards
    passes judgement on an empty schema.

  * So the object count is asserted to have RISEN before anything is
    compared.

And one this project learned the hard way on 155: CREATE TABLE ... LIKE
INCLUDING ALL does NOT copy triggers or foreign keys. A rehearsal that needs
an earlier migration's trigger has to rebuild it, or it silently tests
nothing and reports the absence as a failure of the file under test.

Usage:  python minehub/rehearse_156.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import psycopg                                    # noqa: E402
from app.config import get_settings               # noqa: E402

SCRATCH = "scratch156"
FILE = Path(__file__).resolve().parent / "migrations" / \
    "156_the_shift_wise_form_answers_to_the_same_list.sql"

#: Copied from live minehub so the scratch schema is the real shape. The
#: dsr_* tables are copied rather than created here because migrations 152
#: and 153 declare them and run first; 156 only adds to dsr_unit_shift.
#:
#: While 156 carried its own recovered CREATE TABLEs, this script built them
#: instead and compared all nine dsr tables to minehub column by column.
#: That comparison lives in the merge: 152 and 153 passed it, so the
#: recovered copies were removed and the check with them.
COPY = ("location", "location_alias", "location_source_link",
        "dsr_location", "dsr_unit", "dsr_report", "dsr_unit_shift")


def connect():
    s = get_settings()
    return psycopg.connect(host=s.pg_host, port=s.pg_port, dbname=s.pg_database,
                           user=s.pg_user, password=s.pg_password)


def plain_columns(cur, table: str) -> list[str]:
    """Every column but the generated ones, which cannot be inserted into."""
    cur.execute("""
        SELECT column_name FROM information_schema.columns
         WHERE table_schema = 'minehub' AND table_name = %s
           AND is_generated <> 'ALWAYS'
         ORDER BY ordinal_position""", (table,))
    return [r[0] for r in cur.fetchall()]


def objects(cur) -> tuple[int, int, int]:
    cur.execute("SELECT count(*) FROM information_schema.columns "
                "WHERE table_schema = %s", (SCRATCH,))
    cols = cur.fetchone()[0]
    cur.execute("SELECT count(DISTINCT trigger_name) FROM information_schema.triggers "
                "WHERE trigger_schema = %s", (SCRATCH,))
    trgs = cur.fetchone()[0]
    cur.execute("""SELECT count(*) FROM pg_constraint c
                     JOIN pg_namespace n ON n.oid = c.connamespace
                    WHERE n.nspname = %s AND c.contype = 'f'""", (SCRATCH,))
    fks = cur.fetchone()[0]
    return cols, trgs, fks


def main() -> int:
    sql = FILE.read_text(encoding="utf-8")
    assert "BEGIN;" not in sql and "COMMIT;" not in sql, \
        "156 carries transaction control; it cannot be rehearsed in one."

    # Redirect BOTH the search_path and the hand-written minehub. prefixes.
    sql = sql.replace("SET LOCAL search_path = minehub, public;",
                      f"SET LOCAL search_path = {SCRATCH}, public;")
    sql = sql.replace("minehub.", f"{SCRATCH}.")

    conn = connect()
    cur = conn.cursor()
    ok = True
    try:
        cur.execute(f"DROP SCHEMA IF EXISTS {SCRATCH} CASCADE")
        cur.execute(f"CREATE SCHEMA {SCRATCH}")
        cur.execute(f"SET LOCAL search_path = {SCRATCH}, public")

        for t in COPY:
            cur.execute(f"CREATE TABLE {SCRATCH}.{t} "
                        f"(LIKE minehub.{t} INCLUDING ALL)")
            if t == "dsr_unit_shift":
                # Live already has 156 applied. The rehearsal must start from
                # the shape 152 leaves behind, or it proves nothing about the
                # column this file adds.
                cur.execute(f"ALTER TABLE {SCRATCH}.{t} "
                            f"DROP COLUMN IF EXISTS master_location_id")
            # master_location_id is what 156 adds, so it is not part of the
            # starting shape even though live has it.
            cols = ", ".join(f'"{c}"' for c in plain_columns(cur, t)
                             if not (t == "dsr_unit_shift"
                                     and c == "master_location_id"))
            # OVERRIDING SYSTEM VALUE: minehub.location.location_id is a
            # GENERATED ALWAYS identity, and the copy must keep the real ids
            # or every link in location_source_link would point elsewhere.
            cur.execute(f"INSERT INTO {SCRATCH}.{t} ({cols}) "
                        f"OVERRIDING SYSTEM VALUE "
                        f"SELECT {cols} FROM minehub.{t}")
            # LIKE gives a fresh sequence starting at 1, which collides with
            # the rows just copied. Identity columns carry no column_default,
            # so both kinds have to be asked for.
            cur.execute("""SELECT column_name, is_identity
                             FROM information_schema.columns
                            WHERE table_schema = %s AND table_name = %s
                              AND (column_default LIKE 'nextval%%'
                                   OR is_identity = 'YES')""",
                        (SCRATCH, t))
            for c, identity in cur.fetchall():
                cur.execute(f"SELECT coalesce(max({c}), 0) + 1000 "
                            f"FROM {SCRATCH}.{t}")
                nxt = cur.fetchone()[0]
                if identity == "YES":
                    cur.execute(f"ALTER TABLE {SCRATCH}.{t} ALTER COLUMN {c} "
                                f"RESTART WITH {nxt}")
                else:
                    # A serial's sequence is a separate object; RESTART WITH
                    # is identity-only and errors on one.
                    cur.execute("SELECT setval(pg_get_serial_sequence(%s, %s), "
                                "%s, false)", (f"{SCRATCH}.{t}", c, nxt))

        # LIKE does not copy foreign keys. The one 156 relies on is
        # location_source_link -> location; rebuilt so a bad link is refused
        # here exactly as it would be live.
        cur.execute(f"""ALTER TABLE {SCRATCH}.location_source_link
                        ADD CONSTRAINT location_source_link_location_id_fkey
                        FOREIGN KEY (location_id)
                        REFERENCES {SCRATCH}.location(location_id)
                        ON DELETE CASCADE""")

        before = objects(cur)
        cur.execute(sql)
        after = objects(cur)
        print(f"  columns/triggers/fks  {before} -> {after}")
        assert after[0] > before[0] and after[1] > before[1] \
            and after[2] > before[2], \
            "the scratch schema gained nothing -- the file did not run here"

        checks: list[tuple[str, bool, str]] = []

        cur.execute(f"""SELECT pg_get_constraintdef(oid) FROM pg_constraint
                         WHERE conrelid = '{SCRATCH}.location_source_link'::regclass
                           AND conname = 'location_source_link_source_table_check'""")
        cdef = cur.fetchone()[0]
        checks.append(("source map admits dsr_location",
                       "dsr_location" in cdef, cdef[:70]))

        cur.execute(f"""SELECT count(*) FROM information_schema.columns
                         WHERE table_schema = '{SCRATCH}'
                           AND table_name = 'dsr_unit_shift'
                           AND column_name = 'master_location_id'""")
        checks.append(("dsr_unit_shift gained the column",
                       cur.fetchone()[0] == 1, ""))

        # ── the trigger, which is the only part that can be wrong quietly ──
        cur.execute(f"SELECT location_id, name FROM {SCRATCH}.dsr_location "
                    f"WHERE name = 'Pit Bottom East'")
        dsr_id, dsr_name = cur.fetchone()
        cur.execute(f"SELECT location_id FROM {SCRATCH}.location "
                    f"WHERE name = 'East'")
        master = cur.fetchone()[0]

        cur.execute(f"""INSERT INTO {SCRATCH}.dsr_report
                        (report_date, shift_code, shift_hours, entry_id)
                        VALUES ('2026-12-09', 'A', 8, 'REHEARSAL')""")
        cur.execute(f"SELECT min(unit_id) FROM {SCRATCH}.dsr_unit")
        unit = cur.fetchone()[0]
        cur.execute(f"""INSERT INTO {SCRATCH}.dsr_unit_shift
                        (report_date, shift_code, unit_id, location, entry_id)
                        VALUES ('2026-12-09', 'A', %s, %s, 'REHEARSAL')""",
                    (unit, dsr_name))
        cur.execute(f"SELECT master_location_id FROM {SCRATCH}.dsr_unit_shift "
                    f"WHERE entry_id = 'REHEARSAL'")
        unplaced = cur.fetchone()[0]
        checks.append(("unplaced wording -> NULL", unplaced is None,
                       f"got {unplaced}"))

        # Place it, then write again. Only now may the trigger answer.
        cur.execute(f"""INSERT INTO {SCRATCH}.location_source_link
                        (source_table, source_id, location_id, status, entry_id)
                        VALUES ('dsr_location', %s, %s, 'CONFIRMED', 'REHEARSAL')""",
                    (dsr_id, master))
        cur.execute(f"""UPDATE {SCRATCH}.dsr_unit_shift SET location = %s
                         WHERE entry_id = 'REHEARSAL'""", (dsr_name,))
        cur.execute(f"SELECT master_location_id FROM {SCRATCH}.dsr_unit_shift "
                    f"WHERE entry_id = 'REHEARSAL'")
        placed = cur.fetchone()[0]
        checks.append((f"placed wording -> master {master}",
                       placed == master, f"got {placed}"))

        # A wording the 20-row list does not hold stays NULL.
        cur.execute(f"""UPDATE {SCRATCH}.dsr_unit_shift
                           SET location = 'Somewhere Nobody Listed'
                         WHERE entry_id = 'REHEARSAL'""")
        cur.execute(f"SELECT master_location_id FROM {SCRATCH}.dsr_unit_shift "
                    f"WHERE entry_id = 'REHEARSAL'")
        unknown = cur.fetchone()[0]
        checks.append(("unknown wording -> NULL", unknown is None,
                       f"got {unknown}"))

        # Case and padding must not matter: the form's text is typed.
        cur.execute(f"""UPDATE {SCRATCH}.dsr_unit_shift
                           SET location = %s WHERE entry_id = 'REHEARSAL'""",
                    ("  pit bottom EAST ",))
        cur.execute(f"SELECT master_location_id FROM {SCRATCH}.dsr_unit_shift "
                    f"WHERE entry_id = 'REHEARSAL'")
        sloppy = cur.fetchone()[0]
        checks.append(("case/padding ignored", sloppy == master,
                       f"got {sloppy}"))

        # Every table that answers "which place on the master" uses the one
        # name 155 settled on: the four from 154/155 plus dsr_unit_shift.
        cur.execute("""SELECT count(*) FROM information_schema.columns
                        WHERE table_schema = 'minehub'
                          AND column_name = 'master_location_id'""")
        n = cur.fetchone()[0]
        checks.append(("live carries master_location_id on 4 or 5 tables",
                       n in (4, 5), f"got {n}"))

        for name, passed, detail in checks:
            print(f"  {'PASS' if passed else 'FAIL'}  {name}"
                  f"{'  [' + detail + ']' if detail and not passed else ''}")
            ok = ok and passed

    except Exception as exc:                       # noqa: BLE001
        print(f"  ERROR  {type(exc).__name__}: {exc}")
        ok = False
    finally:
        conn.rollback()
        with conn.cursor() as c2:
            c2.execute("SELECT count(*) FROM information_schema.schemata "
                       "WHERE schema_name = %s", (SCRATCH,))
            left = c2.fetchone()[0]
        conn.commit()
        conn.close()
        print(f"  rolled back; scratch schemas left behind: {left}")

    print("\n  156 REHEARSED CLEAN" if ok else "\n  156 NOT SAFE TO APPLY")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
