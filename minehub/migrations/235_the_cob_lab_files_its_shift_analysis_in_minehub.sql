-- 235: The COB plant's shift lab analysis becomes a minehub entry form.
--
-- WHAT THIS REPLACES. balcorpdb.mines_cobp_sample_analysis -- the LAST live
-- MySQL feed on this estate, still written to on 15 December 2026. Two readers
-- depend on it: cob._get_tailings_cr (the COB panel's tailings grade) and
-- cob._get_lab_feed_moisture, which AMIRA's COB balance is built on. The note
-- in cob.py has said since 28 November that when this table moves to minehub,
-- that function is the only thing that has to follow it.
--
-- WHY A STREAM TABLE AND NOT A CHECK CONSTRAINT. Migration 206 learned this
-- the hard way for equipment stages: a list the mine owns does not belong in a
-- constraint, because changing it then needs a migration. The source data says
-- the same thing -- 'Feed dump' ran from December 2025 to 28 November 2026 and
-- stopped, and 'Fines tailing' appears twice in a year. Three streams are
-- seeded because that is what the mine asked for; a fourth is an INSERT.
--
-- The per-stream field rules live on that table as data, not in the form's
-- code: Feed and Concentrate take moisture and REQUIRE it, Tailing has no
-- moisture field at all. Measured over all 2,855 source rows, that is exactly
-- what the lab already does -- moisture appears on 907 of 937 Feed rows and on
-- no Tailing row ever.
--
-- WHY moisture_pct IS NULLABLE WHEN THE RULE SAYS MANDATORY. Because the rule
-- is new. Concentrate moisture was first recorded in OCTOBER 2026; the 862
-- Concentrate rows before it have none and never will. A NOT NULL column
-- could not hold the history this table is going to be reseeded with. The
-- form enforces it for new entries, where it can actually be satisfied.
--
-- WHY crfe_ratio IS GENERATED. It is not an independent reading. Checked
-- against 1,832 source rows that carry all three figures, the stored Ratio
-- equals (Cr2O3 x 0.6843) / (FeO x 0.7773) -- the metal-basis Cr:Fe -- to
-- within 0.02 on 1,830 of them. The two that differ are typos. Typed by hand
-- it can drift; generated it cannot.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;


-- ── The streams the COB plant samples ───────────────────────────────────────
CREATE TABLE IF NOT EXISTS cobp_sample_stream (
    stream_code       varchar(20)  PRIMARY KEY,
    label             varchar(60)  NOT NULL,
    sort_order        integer      NOT NULL,
    takes_feo         boolean      NOT NULL DEFAULT false,
    takes_moisture    boolean      NOT NULL DEFAULT false,
    moisture_required boolean      NOT NULL DEFAULT false,
    status            varchar(10)  NOT NULL DEFAULT 'ACTIVE',
    created_at        timestamptz  NOT NULL DEFAULT now(),
    created_by        varchar(120),
    CONSTRAINT chk_cobp_sample_stream_status
        CHECK (status IN ('ACTIVE', 'RETIRED')),
    -- Moisture cannot be required on a stream that is not asked for it.
    CONSTRAINT chk_cobp_sample_stream_moisture
        CHECK (NOT moisture_required OR takes_moisture)
);

INSERT INTO cobp_sample_stream
    (stream_code, label, sort_order, takes_feo, takes_moisture, moisture_required, created_by)
VALUES
    ('FEED',    'Feed',        10, true,  true,  true,  'migration-235'),
    ('CONC',    'Concentrate', 20, true,  true,  true,  'migration-235'),
    ('TAILING', 'C.tailing',   30, false, false, false, 'migration-235')
ON CONFLICT (stream_code) DO NOTHING;


-- ── One shift's analysis of one stream ──────────────────────────────────────
CREATE TABLE IF NOT EXISTS cobp_sample_analysis (
    prod_date     date         NOT NULL,
    shift         varchar(1)   NOT NULL,
    stream_code   varchar(20)  NOT NULL,

    cr2o3_pct     numeric(6,3) NOT NULL,
    feo_pct       numeric(6,3),
    moisture_pct  numeric(6,3),

    -- The metal-basis Cr:Fe. Never typed; see the header.
    crfe_ratio    numeric(6,3) GENERATED ALWAYS AS (
                      CASE WHEN feo_pct IS NOT NULL AND feo_pct > 0
                           THEN round((cr2o3_pct * 0.6843) / (feo_pct * 0.7773), 3)
                      END
                  ) STORED,

    analyst       varchar(120),
    remarks       text,

    entry_id      varchar(120) NOT NULL,
    entry_date    timestamptz  NOT NULL DEFAULT now(),
    updated_at    timestamptz  NOT NULL DEFAULT now(),
    updated_by    varchar(120),
    revision      integer      NOT NULL DEFAULT 1,

    CONSTRAINT pk_cobp_sample_analysis PRIMARY KEY (prod_date, shift, stream_code),
    CONSTRAINT fk_cobp_sample_analysis_stream
        FOREIGN KEY (stream_code) REFERENCES cobp_sample_stream (stream_code),
    CONSTRAINT chk_cobp_sample_analysis_shift
        CHECK (shift IN ('A', 'B', 'C')),
    -- Ranges as mines_rom_entry states them, so an assay means the same thing
    -- on both screens. A zero IS a reading here: tailings Cr2O3 is genuinely
    -- near zero some shifts, and cob._get_tailings_cr averages those in on
    -- purpose. Not-measured is NULL, which is the distinction the varchar
    -- column this replaces could never make.
    CONSTRAINT chk_cobp_sample_analysis_cr2o3
        CHECK (cr2o3_pct >= 0 AND cr2o3_pct <= 100),
    CONSTRAINT chk_cobp_sample_analysis_feo
        CHECK (feo_pct IS NULL OR (feo_pct >= 0 AND feo_pct <= 100)),
    CONSTRAINT chk_cobp_sample_analysis_moisture
        CHECK (moisture_pct IS NULL OR (moisture_pct >= 0 AND moisture_pct <= 100)),
    CONSTRAINT chk_cobp_sample_analysis_revision
        CHECK (revision >= 1)
);

-- The readers ask by date range, both of them.
CREATE INDEX IF NOT EXISTS ix_cobp_sample_analysis_date
    ON cobp_sample_analysis (prod_date);
-- cob._get_tailings_cr and _get_lab_feed_moisture each filter one stream
-- across a range, which is this index the other way round.
CREATE INDEX IF NOT EXISTS ix_cobp_sample_analysis_stream_date
    ON cobp_sample_analysis (stream_code, prod_date);


-- ── Who may open it ─────────────────────────────────────────────────────────
-- The SUPERADMIN grant is written by the permission_grants_owner trigger on
-- minehub.permission; it is not listed below and must not be.
INSERT INTO permission (code, module, name, description, is_sensitive, sort_order)
VALUES
    ('cob.view', 'Daily Entry', 'See COB Analysis',
     'Open the COB Analysis form and read the shift lab results behind the '
     'COB panel and the AMIRA COB balance.', false, 585),
    ('cob.edit', 'Daily Entry', 'Enter COB Analysis',
     'File and correct the COB plant''s shift lab analysis: Cr2O3, FeO and '
     'moisture for each stream, each shift.', false, 586)
ON CONFLICT (code) DO NOTHING;

INSERT INTO role_permission (role_id, permission_id, granted_by)
SELECT r.role_id, p.permission_id, 'migration-235'
  FROM role r, permission p
 WHERE r.code IN ('MANAGEMENT')
   AND p.code IN ('cob.view', 'cob.edit')
ON CONFLICT DO NOTHING;
