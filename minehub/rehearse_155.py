"""Rehearse 155 (Phase 2) in a throwaway schema, prove it, roll back.

Run this FIRST, before applying. It needs the office LAN: the database is
192.168.10.27:5432 and was unreachable when this was written.

Like 154, the file names `minehub.` explicitly inside its trigger functions
and backfills, so BOTH that and `SET LOCAL search_path` are redirected here,
and the scratch schema is asserted to have gained the objects before any
other result is believed.
"""
import io, re, sys
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, r"D:\Mines_Dashboard\backend")
from sqlalchemy import text
from app.minehub_db import SessionLocal as Pg

S = "scratch155"
SQL = open(r"D:\Mines_Dashboard\minehub\migrations\155_the_rom_rows_carry_their_location_too.sql",
           encoding="utf-8").read()

sql, n1 = re.subn(r"SET\s+LOCAL\s+search_path\s*=\s*minehub\s*,\s*public\s*;",
                  "SET LOCAL search_path = " + S + ", public;", SQL)
assert n1 == 1, n1
# information_schema lookups inside the file filter on table_schema='minehub';
# they have to look at the scratch schema instead or the renames are skipped.
sql = sql.replace("table_schema='minehub'", "table_schema='" + S + "'")
sql, n2 = re.subn(r"\bminehub\.", S + ".", sql)
assert "minehub" not in sql, "a minehub reference survived the rewrite"
print("redirected: search_path + %d explicit minehub. references" % n2)

TABLES = ("location", "mine_face", "mines_rom_location", "location_source_link",
          "excavation_plan", "day_wise_excavation",
          "mines_rom_stack", "mines_rom_entry", "mines_rom_stack_line")

with Pg() as db:
    db.execute(text("DROP SCHEMA IF EXISTS " + S + " CASCADE"))
    db.execute(text("CREATE SCHEMA " + S))
    for t in TABLES:
        db.execute(text("CREATE TABLE %s.%s (LIKE minehub.%s INCLUDING ALL)" % (S, t, t)))
    db.execute(text("INSERT INTO %s.location OVERRIDING SYSTEM VALUE "
                    "SELECT * FROM minehub.location" % S))
    db.execute(text("ALTER TABLE %s.location "
                    "ALTER COLUMN location_id RESTART WITH 1000" % S))
    def plain_columns(t):
        """Every column except the generated ones.

        SELECT * cannot be inserted into a copy of a table that has a
        GENERATED column -- mines_rom_stack.stack_key is one -- because
        Postgres refuses a non-DEFAULT value for it. The copy recomputes it
        from the columns that are copied, which is what we want anyway.
        """
        return ", ".join(r[0] for r in db.execute(text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='minehub' AND table_name=:t "
            "AND is_generated <> 'ALWAYS' ORDER BY ordinal_position"),
            {"t": t}).all())

    for t in TABLES[1:]:
        cl = plain_columns(t)
        db.execute(text("INSERT INTO %s.%s (%s) SELECT %s FROM minehub.%s"
                        % (S, t, cl, cl, t)))

    # CREATE TABLE ... LIKE ... INCLUDING ALL copies columns, defaults, CHECKs
    # and indexes -- and NOT triggers. So the scratch copy of the excavation
    # tables arrives without migration 154's triggers, and a test of "does
    # 154's trigger still work after 155 renames its column" would be testing
    # a trigger that was never there and would pass or fail meaninglessly.
    # Rebuild them here so the scratch schema really is the post-154 state.
    db.execute(text("""
        CREATE OR REPLACE FUNCTION %s.excavation_location_from_face()
        RETURNS trigger LANGUAGE plpgsql AS $f$
        BEGIN
          SELECT s.location_id INTO NEW.location_id
            FROM %s.location_source_link s
           WHERE s.source_table = 'mine_face'
             AND s.source_id    = NEW.loc_id
             AND s.status       = 'CONFIRMED';
          RETURN NEW;
        END $f$""" % (S, S)))
    for t in ("excavation_plan", "day_wise_excavation"):
        db.execute(text("CREATE TRIGGER trg_%s_location BEFORE INSERT OR "
                        "UPDATE OF loc_id ON %s.%s FOR EACH ROW EXECUTE "
                        "FUNCTION %s.excavation_location_from_face()"
                        % (t, S, t, S)))

    def one(s):
        return db.execute(text(s)).scalar()

    def q(s):
        return db.execute(text(s)).all()

    def cols():
        return one("SELECT count(*) FROM information_schema.columns "
                   "WHERE table_schema='%s' AND column_name='master_location_id'" % S)

    def trgs():
        return one("SELECT count(DISTINCT trigger_name) FROM information_schema.triggers "
                   "WHERE trigger_schema='%s'" % S)

    before = (cols(), trgs())
    print("scratch before : master_location_id cols=%d triggers=%d  "
          "(0 and 2 = the post-154 state)" % before)

    db.execute(text(sql))

    after = (cols(), trgs())
    print("scratch after  : master_location_id cols=%d triggers=%d" % after)
    # 2 renamed (excavation) + 2 added (ROM) = 4 columns.
    # 154's two triggers (rebuilt above) + 155's two ROM ones = 4.
    assert before[0] == 0 and after[0] == 4, (before, after)
    assert before[1] == 2 and after[1] == 4, (before, after)
    print("  -> the scratch schema genuinely changed; the rest is meaningful")
    print("")

    print("the old name is gone from the excavation tables:")
    left = q("SELECT table_name FROM information_schema.columns "
             "WHERE table_schema='%s' AND column_name='location_id' "
             "AND table_name IN ('excavation_plan','day_wise_excavation')" % S)
    print("   excavation tables still carrying 'location_id':", [r[0] for r in left] or "none")
    assert not left, left

    print("")
    print("the ROM tables keep THEIR location_id (it means the ROM list):")
    for r in q("SELECT table_name, column_name FROM information_schema.columns "
               "WHERE table_schema='%s' AND table_name LIKE 'mines_rom%%' "
               "AND column_name IN ('location_id','master_location_id') "
               "ORDER BY table_name, column_name" % S):
        print("   %-24s %s" % tuple(r))

    print("")
    print("backfill (only ROM locations the mine has placed):")
    for t in ("mines_rom_entry", "mines_rom_stack_line",
              "excavation_plan", "day_wise_excavation"):
        tot = one("SELECT count(*) FROM %s.%s" % (S, t))
        fil = one("SELECT count(*) FROM %s.%s WHERE master_location_id IS NOT NULL"
                  % (S, t))
        print("   %-24s %5d of %5d rows filled" % (t, fil, tot))

    # -- the ROM trigger, on a row that names a PLACED rom location ---------
    placed = one("""SELECT source_id FROM %s.location_source_link
                     WHERE source_table='mines_rom_location' AND status='CONFIRMED'
                     LIMIT 1""" % S)
    print("")
    if placed is None:
        print("no ROM location is placed yet, so the trigger is tested by placing")
        print("one inside the rehearsal:")
        loc = one("SELECT location_id FROM %s.location WHERE code='PIT-SOUTH-WEST'" % S)
        rom = one("SELECT location_id FROM %s.mines_rom_location ORDER BY location_id LIMIT 1" % S)
        db.execute(text("""INSERT INTO %s.location_source_link
                     (source_table, source_id, location_id, status, entry_id)
                   VALUES ('mines_rom_location', :r, :l, 'CONFIRMED', 'REHEARSAL')"""
                        % S), {"r": rom, "l": loc})
        placed = rom
        print("   placed ROM location %s -> master location %s" % (rom, loc))

    got = db.execute(text("""SELECT location_id FROM %s.location_source_link
                              WHERE source_table='mines_rom_location'
                                AND source_id=:r AND status='CONFIRMED'""" % S),
                     {"r": placed}).scalar()
    db.execute(text("""
        INSERT INTO %s.mines_rom_entry
               (rom_id, on_date, shift, location_id, trips, qty_mt,
                cr2o3_pct, feo_pct, rom_entry_id)
        VALUES (9000001, '2027-05-01', 'A', :r, 1, 10, 30, 12, 'REHEARSAL')"""
                    % S), {"r": placed})
    fill = one("SELECT master_location_id FROM %s.mines_rom_entry "
               "WHERE rom_id=9000001" % S)
    print("   a fresh ROM entry on that location -> master_location_id %s "
          "(expected %s)" % (fill, got))
    assert fill == got, (fill, got)

    # -- and a row on an UNPLACED rom location stays NULL -------------------
    un = one("""SELECT l.location_id FROM %s.mines_rom_location l
                 WHERE NOT EXISTS (SELECT 1 FROM %s.location_source_link s
                                    WHERE s.source_table='mines_rom_location'
                                      AND s.source_id=l.location_id
                                      AND s.status='CONFIRMED')
                 ORDER BY l.location_id LIMIT 1""" % (S, S))
    if un is not None:
        db.execute(text("""
            INSERT INTO %s.mines_rom_entry
                   (rom_id, on_date, shift, location_id, trips, qty_mt,
                    cr2o3_pct, feo_pct, rom_entry_id)
            VALUES (9000002, '2027-05-02', 'A', :r, 1, 10, 30, 12, 'REHEARSAL')"""
                        % S), {"r": un})
        nil = one("SELECT master_location_id FROM %s.mines_rom_entry "
                  "WHERE rom_id=9000002" % S)
        print("   a ROM entry on an UNPLACED location   -> %s  (NULL is correct)" % nil)
        assert nil is None, nil

    # -- 154's excavation trigger must still work after the rename ----------
    db.execute(text("""
        INSERT INTO %s.day_wise_excavation
               (prod_date, shift, loc_id, variant, agency, no_of_trips,
                units, qty, entry_id, entry_date, updated_at, revision)
        VALUES ('2027-05-03', 'A', 2, '1', '1', 1, 'Mt', 7,
                'REHEARSAL', now(), now(), 1)""" % S))
    exc = one("SELECT master_location_id FROM %s.day_wise_excavation "
              "WHERE entry_id='REHEARSAL'" % S)
    print("")
    print("154's excavation trigger still fills after the rename: face 2 -> %s" % exc)
    assert exc == 4, exc

    print("")
    print("--- rolling back ---")

with Pg() as db:
    db.execute(text("DROP SCHEMA IF EXISTS " + S + " CASCADE"))
    db.commit()
    print("live untouched? mines_rom_entry has master_location_id:",
          db.execute(text("SELECT count(*) FROM information_schema.columns "
                          "WHERE table_schema='minehub' AND table_name='mines_rom_entry' "
                          "AND column_name='master_location_id'")).scalar(),
          "(0 = not applied yet, as expected)")
