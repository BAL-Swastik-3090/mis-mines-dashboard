-- 155: the warning window the class sheet sets is the one the alert uses.
--
-- ── WHY ─────────────────────────────────────────────────────────────────────
-- 154 gave asset_type_document a reminder_days, because one warning window
-- across every paper is wrong at one end or the other: a fitness certificate
-- takes six weeks to replace and a PUC takes an afternoon. Thirty days'
-- notice is panic for one and noise for the other.
--
-- But nothing read it. asset_alert takes its window from
-- COALESCE(c.reminder_days, 30) -- the document's own column -- so the sheet
-- would have offered a control that changed nothing, which is worse than not
-- offering it. This connects the two.
--
-- ── WHY THE CLASS WINS OVER THE DOCUMENT, WHICH LOOKS BACKWARDS ─────────────
-- The obvious precedence is the specific over the general: a window set on
-- one document should beat the class default. That is right in principle and
-- wrong here, because asset_compliance.reminder_days carries no choice to
-- respect.
--
-- All 282 live documents hold 30. The column's DEFAULT is 30, the form has
-- never offered the field, and the API writes `reminder_days or 30` on
-- create -- so the column cannot even be null. Every value in it was put
-- there by the schema, not by a person. Behind the document's value in a
-- COALESCE, a class default could never fire on a single row.
--
-- So the class goes first, and this is honest only while that holds. The day
-- the document form offers a window, the precedence flips and the backfill
-- that distinguishes a chosen 30 from a defaulted one has to happen then --
-- not now, when the two are indistinguishable and the distinction would be
-- invented rather than recovered.
--
-- ── NOTHING MOVES TODAY ─────────────────────────────────────────────────────
-- No class has declared a window, so d.reminder_days is null everywhere and
-- every alert keeps the severity it had this morning. The first declaration
-- is what changes anything, which is the point: this migration makes the
-- control real without deciding anything on the mine's behalf.

SET lock_timeout = '5s';

-- Replaced, not altered: same columns, same names, same order, same types.
-- The only change is inside the severity expression on the compliance branch.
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
            -- ── changed by 155 ───────────────────────────────────────────────
            WHEN c.valid_upto <= CURRENT_DATE
                 + COALESCE(d.reminder_days, c.reminder_days, 30)
                 THEN 'DUE'
            ELSE 'OK' END                                 AS severity,
       s.machine_stage,
       CASE WHEN c.valid_upto < c.created_at::date THEN 'BACKLOG'
            ELSE 'CURRENT' END                            AS origin,
       (c.valid_upto < CURRENT_DATE AND s.in_operation)   AS blocks_operation,
       c.asset_compliance_id,
       c.valid_from,
       c.document_no,
       c.renewal_stage,
       c.renewal_started_on,
       c.assigned_to
  FROM asset_paper_status s
  JOIN asset_compliance c ON c.asset_id = s.asset_id
  -- LEFT, twice over: a machine with no class, and a class with no
  -- declaration for this paper, both keep their alerts. An inner join here
  -- would silence every alert on a machine whose asset_type_id is null --
  -- the failure mode that does not show up as an error anywhere.
  LEFT JOIN asset a ON a.asset_id = s.asset_id
  LEFT JOIN asset_type_document d ON d.asset_type_id = a.asset_type_id
                                 AND d.document_type = c.document_type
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
    'plying today; renewal_stage says whether anybody is already on it. How '
    'early a paper counts as DUE comes from the class sheet where the mine '
    'has set one. Migrations 151, 153 and 155.';

-- ── ownership, for the same reason 151 and 153 needed it ────────────────────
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
