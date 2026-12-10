-- 154: the mine says which papers a class of machine carries.
--
-- ── WHY ─────────────────────────────────────────────────────────────────────
-- 151 worked out which documents a kind of machine ought to hold by looking
-- at what two thirds of that kind already held. That was the right thing to
-- do with nothing declared: it is how the screen knows a tipper needs road
-- tax and an excavator does not, without anybody typing 240 cells first.
--
-- But a derivation cannot answer the cases that matter most. Three insured
-- excavators out of fourteen is below the threshold, so the rule says
-- excavators do not need insurance -- which is either correct or eleven
-- uninsured machines, and the rule has no way to tell. 151 was honest about
-- this and put those on the screen as open questions. This is where they get
-- answered.
--
-- ── A DECLARATION BEATS THE DERIVATION, ABSENCE KEEPS IT ────────────────────
-- Every cell is in one of three states, not two:
--
--   REQUIRED      the mine has said this class carries this paper
--   NOT_REQUIRED  the mine has said it does not
--   undeclared    no row here at all -- fall back to the two-thirds rule
--
-- The third state is the one that makes this usable. 24 classes by 10
-- document types is 240 decisions, and a master sheet that must be filled
-- completely before the screen works again is a master sheet nobody starts.
-- So the mine declares what it is sure of, the derivation covers the rest,
-- and asset_paper_norm says which answer each cell came from, so the sheet
-- can show its own progress.
--
-- ── WHY A TABLE AND NOT COLUMNS ON asset_type ───────────────────────────────
-- Document types are data: asset_compliance's own CHECK carries ten and the
-- mine adds one the first time an authority invents one. Columns would mean
-- a migration every time that happened, which is exactly the thing
-- AssessmentSheet's dimensions were moved out of the source to avoid.

SET lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS asset_type_document (
    asset_type_document_id bigserial PRIMARY KEY,
    asset_type_id bigint NOT NULL
        REFERENCES asset_type (asset_type_id) ON DELETE CASCADE,
    --: Same shape as asset_compliance.document_type, so a type declared here
    --: and a type filed there are the same type. Without the match, "Road
    --: tax" declared against "ROAD_TAX" filed is a gap that can never close.
    document_type text NOT NULL
        CHECK (document_type = upper(btrim(document_type))
               AND length(btrim(document_type)) BETWEEN 2 AND 40),
    requirement text NOT NULL
        CHECK (requirement IN ('REQUIRED', 'NOT_REQUIRED')),
    --: How early to start warning, for this paper on this class. A fitness
    --: certificate takes six weeks to replace and a PUC takes an afternoon,
    --: so one reminder window across both is wrong at one end or the other.
    --: NULL leaves the document's own reminder_days, or the 30-day default.
    reminder_days smallint CHECK (reminder_days IS NULL
                                  OR reminder_days BETWEEN 1 AND 365),
    --: Why. A NOT_REQUIRED with no reason is indistinguishable next year from
    --: somebody having clicked the wrong cell.
    note text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by text,
    CONSTRAINT uq_asset_type_document UNIQUE (asset_type_id, document_type)
);

COMMENT ON TABLE asset_type_document IS
    'Which papers each class of machine carries, as the mine declares it. '
    'A missing row is undeclared, not "not required" -- asset_paper_norm '
    'falls back to the two-thirds derivation for those. Migration 154.';

CREATE INDEX IF NOT EXISTS ix_asset_type_document_type
    ON asset_type_document (asset_type_id);

-- ── the norm now prefers what the mine said ─────────────────────────────────
-- Appended, not reordered: CREATE OR REPLACE VIEW can only add columns at the
-- end. `expected` keeps its name and its position and changes only what it
-- means, which is allowed and is the whole point of the migration.
CREATE OR REPLACE VIEW asset_paper_norm AS
WITH live AS (
    SELECT a.asset_id, a.asset_type_id
      FROM asset a
      JOIN asset_paper_status s ON s.asset_id = a.asset_id
     WHERE NOT s.retired AND a.asset_type_id IS NOT NULL
), held AS (
    SELECT DISTINCT asset_id, document_type
      FROM asset_compliance
     WHERE status = 'ACTIVE' AND superseded_at IS NULL
), kinds AS (
    -- Every document type anybody holds, PLUS every type the mine has
    -- declared. Without the second half, declaring that tippers need a
    -- pollution NOC before any tipper has one would produce no row at all --
    -- the declaration would be silently ignored precisely when it is most
    -- useful, which is before the first one is filed.
    SELECT document_type FROM asset_compliance
    UNION
    SELECT document_type FROM asset_type_document
)
SELECT l.asset_type_id,
       k.document_type,
       count(DISTINCT l.asset_id)                          AS machines,
       count(DISTINCT h.asset_id)                          AS machines_holding,
       round(100.0 * count(DISTINCT h.asset_id)
             / NULLIF(count(DISTINCT l.asset_id), 0))      AS pct_holding,
       -- The mine's word where there is one, the two-thirds rule where
       -- there is not.
       COALESCE(max(d.requirement) = 'REQUIRED',
                count(DISTINCT h.asset_id) * 3 >= count(DISTINCT l.asset_id) * 2)
                                                           AS expected,
       -- ── appended by 154 ──────────────────────────────────────────────────
       max(d.requirement)                                  AS requirement,
       CASE WHEN max(d.requirement) IS NOT NULL THEN 'DECLARED'
            ELSE 'DERIVED' END                             AS source,
       max(d.reminder_days)                                AS reminder_days,
       max(d.note)                                         AS note
  FROM live l
  CROSS JOIN kinds k
  LEFT JOIN held h ON h.asset_id = l.asset_id AND h.document_type = k.document_type
  LEFT JOIN asset_type_document d ON d.asset_type_id = l.asset_type_id
                                 AND d.document_type = k.document_type
 GROUP BY l.asset_type_id, k.document_type;

COMMENT ON VIEW asset_paper_norm IS
    'Which documents each kind of machine is expected to carry. The mine''s '
    'declaration in asset_type_document where there is one; otherwise derived '
    'from what two thirds of that kind already hold. source says which, so a '
    'sheet can show what is still a guess. Migrations 151 and 154.';

-- asset_paper_gap reads asset_paper_norm.expected and needs no change --
-- declaring a class REQUIRED makes its machines appear as gaps, and
-- NOT_REQUIRED removes them, with no edit here. Replaced only to carry the
-- source through to the screen that asks the mine to settle things.
CREATE OR REPLACE VIEW asset_paper_gap AS
SELECT s.asset_id,
       s.fleet_code,
       s.nickname,
       s.machine_stage,
       s.in_operation,
       t.name                                              AS asset_type,
       n.document_type,
       n.pct_holding                                       AS peers_holding_pct,
       -- ── appended by 154 ──────────────────────────────────────────────────
       n.source,
       a.asset_type_id
  FROM asset_paper_status s
  JOIN asset a       ON a.asset_id = s.asset_id
  JOIN asset_type t  ON t.asset_type_id = a.asset_type_id
  JOIN asset_paper_norm n ON n.asset_type_id = a.asset_type_id
 WHERE NOT s.retired
   AND n.expected
   AND NOT EXISTS (SELECT 1 FROM asset_compliance c
                    WHERE c.asset_id = s.asset_id
                      AND c.document_type = n.document_type
                      AND c.status = 'ACTIVE'
                      AND c.superseded_at IS NULL);

COMMENT ON VIEW asset_paper_gap IS
    'Machines carrying no record at all of a document their own kind is '
    'expected to hold. source says whether that expectation was declared by '
    'the mine or derived from its peers. Migrations 151 and 154.';

-- ── ownership, for the reason 151 and 153 needed it ─────────────────────────
-- A view runs as its owner. Created by a DBA connected as themselves, these
-- cannot read asset_paper_status, and the screen goes blank with "permission
-- denied" even for a superuser.
DO $$
DECLARE established_owner text; v text;
BEGIN
    SELECT pg_get_userbyid(c.relowner) INTO established_owner
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'minehub' AND c.relname = 'asset';

    FOREACH v IN ARRAY ARRAY['asset_paper_norm', 'asset_paper_gap',
                             'asset_type_document'] LOOP
        IF established_owner IS NOT NULL THEN
            EXECUTE format('ALTER TABLE minehub.%I OWNER TO %I', v, established_owner);
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mines_app') THEN
            EXECUTE format('GRANT SELECT ON minehub.%I TO mines_app', v);
        END IF;
    END LOOP;

    -- The sheet is edited by the mine, so the application needs more than
    -- SELECT on the table behind it.
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mines_app') THEN
        EXECUTE 'GRANT INSERT, UPDATE, DELETE ON minehub.asset_type_document TO mines_app';
        EXECUTE 'GRANT USAGE, SELECT ON SEQUENCE '
                'minehub.asset_type_document_asset_type_document_id_seq TO mines_app';
    END IF;
END $$;
