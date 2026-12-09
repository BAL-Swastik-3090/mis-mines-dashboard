-- 153: a renewal in hand stops looking like neglect.
--
-- ── WHY ─────────────────────────────────────────────────────────────────────
-- The alert list can say a paper expired 34 days ago. It cannot say anybody
-- has done anything about it. So the day after somebody posts the renewal
-- cheque, the screen reads exactly as it did the day before -- EXPIRED, in
-- red, with no sign of life -- and it will keep reading that way for the six
-- weeks the RTO takes.
--
-- That is what makes a list like this stop being used. Work disappears into
-- it. The second time you see your own completed action still screaming at
-- you, you learn the screen is not about you, and you stop opening it.
--
-- A renewal is a case, not a date: applied, paid, received, and then filed --
-- and filing it is the thing that already works, because _save_documents
-- supersedes the old row with the new one. What is missing is the middle,
-- where the money has gone out and the paper has not come back.
--
-- ── WHY COLUMNS AND NOT A CASE TABLE ───────────────────────────────────────
-- A case table would need its own history of who moved it to PAID and when,
-- and asset_compliance_revision already records exactly that for every field
-- on this table -- 1,328 rows of it. Columns here inherit that for free. A
-- separate table would have meant writing the audit trail a second time and
-- then keeping the two honest about each other.
--
-- The stage deliberately stops at RECEIVED. FILED is not a stage: it is the
-- renewal completing, which supersedes this row and starts a new one. Adding
-- FILED would have left every finished renewal sitting in a terminal state
-- on a row nobody reads again.
--
-- ── NOT_APPLICABLE NEEDED NOTHING ──────────────────────────────────────────
-- status already allows it -- the CHECK has carried ACTIVE/EXPIRED/
-- NOT_APPLICABLE since the table was written, and asset_alert already filters
-- on status = 'ACTIVE'. So marking a paper not applicable removes it from the
-- list with no change to either. All 299 rows are ACTIVE today because
-- nothing has ever offered the option. Only the reason is new: a row that
-- quietly left the list should say who excused it and why, or the next person
-- to notice an excavator has no PUC will add one.

SET lock_timeout = '5s';

ALTER TABLE asset_compliance
    --: Where a renewal has got to. NULL means nothing is in hand -- which is
    --: the honest default for all 299 existing rows, including the ones
    --: somebody may well be chasing today without having been able to say so.
    ADD COLUMN IF NOT EXISTS renewal_stage      text,
    ADD COLUMN IF NOT EXISTS renewal_started_on date,
    --: The application or acknowledgement number the authority gave back.
    --: Without it "applied" is a claim; with it, it is checkable.
    ADD COLUMN IF NOT EXISTS renewal_ref        text,
    --: Whose job this is. Employee id, same as created_by.
    ADD COLUMN IF NOT EXISTS assigned_to        text,
    --: Why this machine does not need this paper. Required in the API when
    --: status becomes NOT_APPLICABLE; not enforced here, because the 299 rows
    --: that predate the column have no reason to give and should not be made
    --: to invent one.
    ADD COLUMN IF NOT EXISTS excused_reason     text;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conrelid = 'minehub.asset_compliance'::regclass
                      AND conname = 'asset_compliance_renewal_stage_check') THEN
        ALTER TABLE asset_compliance
            ADD CONSTRAINT asset_compliance_renewal_stage_check
            CHECK (renewal_stage IS NULL
                   OR renewal_stage IN ('APPLIED', 'PAID', 'RECEIVED'));
    END IF;
END $$;

COMMENT ON COLUMN asset_compliance.renewal_stage IS
    'APPLIED, PAID or RECEIVED while a renewal is in progress; NULL when '
    'nothing is in hand. There is no FILED -- filing supersedes the row. 153.';
COMMENT ON COLUMN asset_compliance.excused_reason IS
    'Why this machine does not need this document. Set with status = '
    'NOT_APPLICABLE, which removes the row from asset_alert. 153.';

-- Finding what somebody is chasing, and what is assigned to them, are both
-- list-wide questions. Partial, because the answer is almost always NULL.
CREATE INDEX IF NOT EXISTS ix_asset_compliance_renewal_stage
    ON asset_compliance (renewal_stage)
 WHERE renewal_stage IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_asset_compliance_assigned
    ON asset_compliance (assigned_to)
 WHERE assigned_to IS NOT NULL;

-- ── asset_alert carries the case ────────────────────────────────────────────
-- Appended, not inserted. CREATE OR REPLACE VIEW can only add columns at the
-- end; putting renewal_stage next to severity where it belongs would be
-- refused with "cannot change name of view column", and the alternative is a
-- DROP CASCADE that takes readiness's dependants with it. Same trade 151 made.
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
       s.machine_stage,
       CASE WHEN c.valid_upto < c.created_at::date THEN 'BACKLOG'
            ELSE 'CURRENT' END                            AS origin,
       (c.valid_upto < CURRENT_DATE AND s.in_operation)   AS blocks_operation,
       c.asset_compliance_id,
       c.valid_from,
       c.document_no,
       -- ── appended by 153 ──────────────────────────────────────────────────
       c.renewal_stage,
       c.renewal_started_on,
       c.assigned_to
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
       'CURRENT',
       FALSE,
       NULL::integer,
       m.last_done_on,
       NULL::text,
       -- A service is not renewed with an authority, so it has no case to
       -- track and nobody to assign it to through this route.
       NULL::text,
       NULL::date,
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
       a.service_po_no,
       NULL::text,
       NULL::date,
       NULL::text
  FROM asset_paper_status s
  JOIN asset a ON a.asset_id = s.asset_id
 WHERE NOT s.retired
   AND a.po_valid_to IS NOT NULL;

COMMENT ON VIEW asset_alert IS
    'Documents expiring and services falling due, for machines that are '
    'coming back. origin separates the import backlog from what lapsed on '
    'our watch; blocks_operation marks an expired paper on a machine that is '
    'plying today; renewal_stage says whether anybody is already on it. '
    'Migrations 151 and 153.';

-- ── ownership, for the same reason 151 needed it ────────────────────────────
-- A view runs as its owner, not its caller. asset_alert created by a DBA
-- connected as themselves cannot read asset_paper_status, which belongs to
-- the role that owns asset -- and the screen goes blank with "permission
-- denied", even for a superuser.
DO $$
DECLARE established_owner text;
BEGIN
    SELECT pg_get_userbyid(c.relowner) INTO established_owner
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'minehub' AND c.relname = 'asset';

    IF established_owner IS NOT NULL THEN
        EXECUTE format('ALTER VIEW minehub.asset_alert OWNER TO %I', established_owner);
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mines_app') THEN
        EXECUTE 'GRANT SELECT ON minehub.asset_alert TO mines_app';
    END IF;
END $$;
