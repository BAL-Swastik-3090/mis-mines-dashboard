-- 255 — Moisture Loss: the royalty, DMF, NMET and freight paid on water.
--
-- WHAT THIS SECTION IS. Royalty on chromite is charged on the WET tonne that
-- leaves the gate, and so is the freight. The water in that tonne is bought,
-- carried and taxed exactly like ore, and it is never sold. The mine's finance
-- team has reconstructed that loss by hand every month in
-- "Loss to Company_For the FY 2025-26" since April 2025. This migration opens
-- nothing new in the database -- every figure the workbook uses is already
-- here -- it only lets the application reach the one schema it could not, and
-- says who may open the screen.
--
-- NO NEW TABLE, DELIBERATELY. The calculation is derived end to end and
-- nothing about it is stored, so a corrected assay or a revised IBM price
-- shows up on the next read instead of needing a reseed. Each input and where
-- it already lives:
--
--   despatch tonnage        sap_odata_api.zsd_outbound_despatch  NETWEIGHT
--   moisture %, Cr2O3, FeO  sap_odata_api.pp_quality_inspection  one assay
--                           per PO+BATCH, constant across its lots
--   nature of ore           pp_quality_inspection.MATERIAL_DESC -- the
--                           despatch table's own MATDESC is NULL on every
--                           mines row, so the quality side is the only source
--   IBM average sale price  minehub.mineral_price                monthly
--   royalty / DMF / NMET    minehub.royalty_rate                 effective-dated
--   transportation rate     crm.crm_road_transport_rate          per lane
--
-- WHY crm, AND WHY ONLY TWO TABLES. The freight rate the workbook uses is the
-- company's own contracted lane rate, and it is already maintained in crm --
-- KALIAPANI->BALASORE and KALIAPANI->SUKINDA, effective-dated, matching the
-- workbook's 1809 and 705 for FY 2025-26 and 1846 and 717 from 2 May 2026.
-- Duplicating it into minehub would create a second copy that silently stops
-- agreeing with the first.
--
-- mines_app had NO privilege on crm at all before this file. It is granted
-- SELECT on exactly the two tables the rate lookup joins, NOT on the schema --
-- crm also holds customer, pricing and sales-proposal data that this
-- application has no business reading. Migration 095's pattern of
-- "SELECT ON ALL TABLES IN SCHEMA" is deliberately NOT followed here, and no
-- default privilege is set, so a table added to crm tomorrow stays unreadable.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;


-- ── The freight rate, and nothing else in crm ───────────────────────────────
-- Skipped rather than raised if crm is absent: a rebuild stands minehub up
-- first and the other platforms arrive with their own. The screen degrades to
-- "transport rate unavailable" in that case rather than failing, so the grant
-- being missing is survivable and visible.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'crm') THEN
        RAISE NOTICE 'schema crm absent; freight rate grant skipped';
        RETURN;
    END IF;

    EXECUTE 'GRANT USAGE ON SCHEMA crm TO mines_app';

    IF to_regclass('crm.crm_road_transport_lane') IS NOT NULL THEN
        EXECUTE 'GRANT SELECT ON crm.crm_road_transport_lane TO mines_app';
    END IF;
    IF to_regclass('crm.crm_road_transport_rate') IS NOT NULL THEN
        EXECUTE 'GRANT SELECT ON crm.crm_road_transport_rate TO mines_app';
    END IF;
END
$$;


-- ── Who may open it ─────────────────────────────────────────────────────────
-- Superadmin and management only, at the mine's request: the figure is a
-- statement about money the company has lost and is not a production number.
--
-- The SUPERADMIN grant is written by the permission_grants_owner trigger on
-- minehub.permission; it is not listed below and must not be.
INSERT INTO permission (code, module, name, description, is_sensitive, sort_order)
VALUES
    ('dashboard.moisture_loss', 'Dashboard', 'See Moisture Loss',
     'Open the Moisture Loss section: the royalty, DMF, NMET and freight paid '
     'on the water in despatched ore, month by month and consignment by '
     'consignment.', true, 335)
ON CONFLICT (code) DO NOTHING;

INSERT INTO role_permission (role_id, permission_id, granted_by)
SELECT r.role_id, p.permission_id, 'migration-255'
  FROM role r, permission p
 WHERE r.code IN ('MANAGEMENT')
   AND p.code IN ('dashboard.moisture_loss')
ON CONFLICT DO NOTHING;
