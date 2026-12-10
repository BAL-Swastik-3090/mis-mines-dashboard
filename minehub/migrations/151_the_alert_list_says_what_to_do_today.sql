-- 151: the alert list says what to do today, and stops counting the backlog.
--
-- ── WHY ─────────────────────────────────────────────────────────────────────
-- Equipment 360 shows 129 alerts. In the six weeks the page log covers it was
-- opened 30 times by 6 people -- 0.6% of all traffic, while the Executive
-- Summary took 2,017 views. The register behind it was loaded in September
-- (218 of its 283 rows by an IMPORT on the 19th) and has not been added to
-- since: 121 machine edits, two people, every one of them in September. One
-- certificate has been renewed, ever.
--
-- So every one of those 129 is a statement about September's import, not about
-- today, and the first time anybody opened the screen it read as noise. That
-- is why nobody opened it twice.
--
-- Three things make the list untrue rather than merely long.
--
-- ── 1. IT COUNTS MACHINES THAT ARE NOT COMING BACK ──────────────────────────
-- Six alerts sit on SCRAPPED machines, and the oldest is a fitness certificate
-- that ran out in March 2019. The COMMERCIAL arm of this view already excludes
-- retired machines, and says why: "a released machine's expired PO is history,
-- and putting it on the alert list would train people to ignore the list."
-- The COMPLIANCE arm never got the same clause -- and it does precisely what
-- that comment warns against.
--
-- That exclusion was also written against stage names that do not exist.
-- asset.status is checked against ACTIVE, MAINTENANCE, STANDBY, IDLE,
-- OFF_ROAD, CANNIBALISED, SCRAPPED, DISPOSED. The old list excluded RELEASED
-- and INACTIVE -- neither is a stage -- so of the three it named, only
-- DISPOSED ever matched. A scrapped machine's expired PO would have shown.
-- Nothing has surfaced because no asset carries a service PO date yet, which
-- is luck, not correctness.
--
-- ── 2. IT COUNTS THE BACKLOG AS NEWS, EVERY DAY ─────────────────────────────
-- 80 of the 127 expired documents were ALREADY EXPIRED ON THE DAY THEY WERE
-- WRITTEN DOWN -- valid_upto is earlier than created_at. They came in with the
-- import carrying whatever date the previous record held, some from 2019.
--
-- They are real work. They are not today's work, and counting them beside a
-- certificate that lapsed last week says the two are equally urgent, which is
-- how a list of 129 becomes a list nobody reads. `origin` separates them:
-- BACKLOG is a one-time clean-up somebody schedules, CURRENT is a renewal
-- somebody missed.
--
-- The test is deliberately the record's own history and not a hard-coded
-- cut-off date, so it keeps telling the truth on a database loaded any day.
--
-- ── 3. IT DOES NOT SAY WHICH ONES STOP A MACHINE ────────────────────────────
-- An expired fitness certificate on a tipper that is plying today is a
-- statutory exposure happening now. The same certificate on a machine under
-- maintenance is a job to finish before it goes back out. `blocks_operation`
-- is the difference, and it is what the screen should lead with.
--
-- ── WHAT THIS CHANGES DOWNSTREAM ────────────────────────────────────────────
-- severity keeps its three values exactly -- EXPIRED, DUE, OK -- because
-- services/readiness.py filters on them and the alerts endpoint selects
-- `severity <> 'OK'`. Everything new arrives as an extra column. readiness
-- sees the same shape, minus the alerts for machines that have been scrapped,
-- which it should never have been counting.
--
-- On today's data the daily list falls from 129 to 43, with 80 behind it as
-- named backlog and 6 dropped with the machines they belong to.

SET LOCAL search_path = minehub, public;


-- ---------------------------------------------------------------------------
-- 1. STAGES A MACHINE CAN BE IN, AND WHAT THEY MEAN FOR ITS PAPERS
-- ---------------------------------------------------------------------------
-- Kept as a view rather than repeated in three arms below, so the next person
-- to add a stage changes one place. CANNIBALISED is retired on purpose: a
-- machine being stripped for parts is not going to be registered again.
CREATE OR REPLACE VIEW asset_paper_status AS
SELECT a.asset_id,
       a.fleet_code,
       a.nickname,
       COALESCE(a.status, 'ACTIVE')                       AS machine_stage,
       COALESCE(a.status, 'ACTIVE') IN ('SCRAPPED', 'DISPOSED', 'CANNIBALISED')
                                                          AS retired,
       -- Plying today. Only these can be caught running without papers.
       COALESCE(a.status, 'ACTIVE') = 'ACTIVE'            AS in_operation
  FROM asset a;

COMMENT ON VIEW asset_paper_status IS
    'One row per machine saying whether its papers still matter: retired '
    'machines raise no alerts, and only a machine in operation can be stopped '
    'by an expired one. Migration 151.';


-- ---------------------------------------------------------------------------
-- 2. THE ALERT LIST
-- ---------------------------------------------------------------------------
-- THE FIRST EIGHT COLUMNS KEEP THEIR NAMES AND THEIR ORDER, and everything new
-- is appended after them. CREATE OR REPLACE VIEW can add columns at the end
-- and nothing else: insert machine_stage in the middle, where it reads better,
-- and the statement is refused with "cannot change name of view column". The
-- alternative is DROP ... CASCADE, which would take readiness's dependants
-- with it. A tidier column order is not worth that.
CREATE OR REPLACE VIEW asset_alert AS

-- ── Statutory and commercial papers ─────────────────────────────────────────
SELECT s.asset_id,
       s.fleet_code,
       s.nickname,
       'COMPLIANCE'::text                                 AS alert_kind,
       c.document_type                                    AS alert_type,
       c.valid_upto                                       AS due_on,
       (c.valid_upto - CURRENT_DATE)                      AS days_left,
       CASE WHEN c.valid_upto < CURRENT_DATE THEN 'EXPIRED'
            WHEN c.valid_upto <= CURRENT_DATE + COALESCE(c.reminder_days, 30)
                 THEN 'DUE'
            ELSE 'OK' END                                 AS severity,
       -- ── appended by 151 ──────────────────────────────────────────────────
       s.machine_stage,
       -- Already out of date when it was first written down: the import
       -- brought the lapse with it rather than the mine letting it slip.
       CASE WHEN c.valid_upto < c.created_at::date THEN 'BACKLOG'
            ELSE 'CURRENT' END                            AS origin,
       -- Expired, on a machine that is plying. This is the one that matters
       -- before lunch.
       (c.valid_upto < CURRENT_DATE AND s.in_operation)   AS blocks_operation,
       c.asset_compliance_id,
       c.valid_from,
       c.document_no
  FROM asset_paper_status s
  JOIN asset_compliance c ON c.asset_id = s.asset_id
 WHERE NOT s.retired
   AND c.status = 'ACTIVE'
   AND c.superseded_at IS NULL
   AND c.valid_upto IS NOT NULL

UNION ALL

-- ── Services falling due ────────────────────────────────────────────────────
SELECT s.asset_id,
       s.fleet_code,
       s.nickname,
       'MAINTENANCE',
       m.name,
       m.next_due_on,
       (m.next_due_on - CURRENT_DATE),
       CASE WHEN m.next_due_on < CURRENT_DATE THEN 'EXPIRED'
            WHEN m.next_due_on <= CURRENT_DATE + 15 THEN 'DUE'
            ELSE 'OK' END,
       s.machine_stage,
       -- A service is scheduled from the day it is set up, so it has no
       -- backlog of its own to separate out.
       'CURRENT',
       -- An overdue service is a reason to take a machine off, but it is the
       -- workshop's call and not a statutory bar, so it does not claim to
       -- stop the machine.
       FALSE,
       NULL::integer,
       m.last_done_on,
       NULL::text
  FROM asset_paper_status s
  JOIN asset_maintenance_schedule m ON m.asset_id = s.asset_id
 WHERE NOT s.retired
   AND m.status = 'ACTIVE'
   AND m.next_due_on IS NOT NULL

UNION ALL

-- ── The service PO the machine is hired under ───────────────────────────────
SELECT s.asset_id,
       s.fleet_code,
       s.nickname,
       'COMMERCIAL',
       'SERVICE_PO' || COALESCE(' ' || a.service_po_no, ''),
       a.po_valid_to,
       (a.po_valid_to - CURRENT_DATE),
       CASE WHEN a.po_valid_to < CURRENT_DATE THEN 'EXPIRED'
            WHEN a.po_valid_to <= CURRENT_DATE + 30 THEN 'DUE'
            ELSE 'OK' END,
       s.machine_stage,
       'CURRENT',
       FALSE,
       NULL::integer,
       NULL::date,
       a.service_po_no
  FROM asset_paper_status s
  JOIN asset a ON a.asset_id = s.asset_id
 WHERE NOT s.retired
   AND a.po_valid_to IS NOT NULL;

COMMENT ON VIEW asset_alert IS
    'Documents expiring and services falling due, for machines that are '
    'coming back. origin separates the import backlog from what lapsed on '
    'our watch; blocks_operation marks an expired paper on a machine that is '
    'plying today. Migration 151.';


-- ---------------------------------------------------------------------------
-- 3. THE PAPERS THAT ARE NOT THERE AT ALL
-- ---------------------------------------------------------------------------
-- A machine with no fitness certificate ON RECORD raises no alert, because
-- there is no row to expire. Silence reads as compliance, which makes the
-- missing ones more dangerous than the expired ones.
--
-- WHICH PAPERS A MACHINE OUGHT TO HAVE IS DERIVED, NOT TYPED. A tipper needs
-- road tax; an excavator does not, because it never goes on a public road. On
-- this data the difference is unmistakable:
--
--   Tipper     53 machines   FITNESS 100%  INSURANCE 100%  ROAD_TAX 100%
--                            PUC 74%       POLLUTION_NOC 26%
--   Excavator  14 machines   INSURANCE 21%  everything else 0%
--   Dozer       3 machines   nothing
--   Drill       5 machines   nothing
--
-- So the rule is: a document type is expected of an asset type when at least
-- two thirds of that type's live machines already hold one. Tippers then
-- expect fitness, insurance, road tax and PUC -- and the gap is the 14 tippers
-- with no PUC on file. Excavators expect nothing, so no excavator is reported
-- as missing road tax, which would have been 14 fresh pieces of noise on a
-- screen this migration exists to quieten.
--
-- A type below the threshold is NOT silently dropped: asset_paper_norm keeps
-- the proportion, so the mine can be asked whether 3 insured excavators out of
-- 14 means the other 11 are uninsured or merely unrecorded. That is a question
-- for the mine, and a view should put it to them rather than answer it.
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
    SELECT DISTINCT document_type FROM asset_compliance
)
SELECT l.asset_type_id,
       k.document_type,
       count(DISTINCT l.asset_id)                          AS machines,
       count(DISTINCT h.asset_id)                          AS machines_holding,
       round(100.0 * count(DISTINCT h.asset_id)
             / NULLIF(count(DISTINCT l.asset_id), 0))      AS pct_holding,
       (count(DISTINCT h.asset_id) * 3 >= count(DISTINCT l.asset_id) * 2)
                                                           AS expected
  FROM live l
  CROSS JOIN kinds k
  LEFT JOIN held h ON h.asset_id = l.asset_id AND h.document_type = k.document_type
 GROUP BY l.asset_type_id, k.document_type;

COMMENT ON VIEW asset_paper_norm IS
    'Which documents each kind of machine is expected to carry, derived from '
    'what two thirds of that kind already hold rather than typed into a list. '
    'pct_holding is kept so a type below the threshold can be put to the mine '
    'as a question. Migration 151.';


CREATE OR REPLACE VIEW asset_paper_gap AS
SELECT s.asset_id,
       s.fleet_code,
       s.nickname,
       s.machine_stage,
       s.in_operation,
       t.name                                              AS asset_type,
       n.document_type,
       n.pct_holding                                       AS peers_holding_pct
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
    'expected to hold. An expired paper raises an alert; a missing one raises '
    'nothing, which is why it needs a list of its own. Migration 151.';


-- ---------------------------------------------------------------------------
-- 4. THE NEW VIEWS MUST BELONG TO THE SAME ROLE AS THE OLD ONES
-- ---------------------------------------------------------------------------
-- A view runs with its OWNER's privileges, not the caller's. asset_alert is
-- owned by the role that owns the schema -- bal_dba on this estate -- and it
-- now selects from asset_paper_status. Created by a DBA connected as anyone
-- else, that new view belongs to THEM, and every read of asset_alert fails
-- with "permission denied for view asset_paper_status" even for a superuser:
-- the check is against bal_dba, who does not own it.
--
-- That is exactly how this migration failed the first time it was rehearsed.
-- The screen would have gone blank the moment it shipped, with an error naming
-- a view nobody had heard of.
--
-- So the owner is taken from an object that is already right, rather than
-- named here: a hard-coded 'bal_dba' is wrong on any estate that uses another
-- role, and would be found the same slow way.
DO $$
DECLARE
    established_owner text;
    v                 text;
BEGIN
    SELECT pg_get_userbyid(c.relowner) INTO established_owner
      FROM pg_class c
      JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'minehub' AND c.relname = 'asset';

    FOREACH v IN ARRAY ARRAY['asset_paper_status', 'asset_paper_norm',
                             'asset_paper_gap', 'asset_alert'] LOOP
        IF established_owner IS NOT NULL THEN
            EXECUTE format('ALTER VIEW minehub.%I OWNER TO %I', v, established_owner);
        END IF;

        -- The application reads these; it never writes a view.
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mines_app') THEN
            EXECUTE format('GRANT SELECT ON minehub.%I TO mines_app', v);
        END IF;
    END LOOP;
END $$;
