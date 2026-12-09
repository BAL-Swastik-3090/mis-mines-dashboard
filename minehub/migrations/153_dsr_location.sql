-- 153 · Daily Shift Report — its own list of locations
-- ===========================================================================
--
-- The LOCATION column of the Daily Shift Report (152) offered the portal's
-- location master (minehub.location) as suggestions and took any text. The
-- mine reports equipment against its own working-place names — "Pit Bottom
-- West", "ETP Side", "Gabion Wall" — which are not that master's areas, and
-- free text spells one place five ways, which no dashboard can group.
--
-- So the report gets its own list, and the column takes only a name on it:
--
--   dsr_location   one row per working place, in the order the dropdown shows
--                  them. Seeded with the mine's 20 names; added, renamed,
--                  reordered and retired from the portal by dsr.manage. A row
--                  is never deleted — a retired place leaves the dropdown, but
--                  a shift already filed against it keeps it.
--
-- dsr_unit_shift.location stays text (the name as filed). Nothing here touches
-- minehub.location or any other section's table.
--
-- Safe to run twice. No BEGIN / COMMIT: it can be rehearsed in a transaction.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

CREATE TABLE IF NOT EXISTS dsr_location (
    location_id  bigserial     PRIMARY KEY,
    name         varchar(120)  NOT NULL,
    sort_order   integer       NOT NULL DEFAULT 100,
    is_active    boolean       NOT NULL DEFAULT TRUE,
    entry_id     varchar(50)   NOT NULL,
    entry_date   timestamptz   NOT NULL DEFAULT now(),
    updated_at   timestamptz   NOT NULL DEFAULT now(),
    updated_by   varchar(50),
    CONSTRAINT ck_dsr_location_name CHECK (btrim(name) <> '')
);
-- One place, one row, however it is capitalised or spaced.
CREATE UNIQUE INDEX IF NOT EXISTS ux_dsr_location_name ON dsr_location (lower(btrim(name)));

INSERT INTO dsr_location (name, sort_order, entry_id)
SELECT v.name, v.so, 'MIGRATION_153'
  FROM (VALUES
        ('Out Side',            10),
        ('Near Weighbridge-1',  20),
        ('COBP',                30),
        ('Gabion Wall',         40),
        ('View Point',          50),
        ('ETP Side',            60),
        ('ORE Plot',            70),
        ('Dump-1',              80),
        ('Dump-2',              90),
        ('Dump-3',             100),
        ('North East',         110),
        ('North West',         120),
        ('North Side',         130),
        ('South Side',         140),
        ('South East',         150),
        ('South West',         160),
        ('Pit Bottom',         170),
        ('Pit Bottom East',    180),
        ('Pit Bottom West',    190),
        ('Garage Side',        200)
       ) AS v(name, so)
 WHERE NOT EXISTS (SELECT 1 FROM dsr_location l WHERE lower(btrim(l.name)) = lower(btrim(v.name)));
