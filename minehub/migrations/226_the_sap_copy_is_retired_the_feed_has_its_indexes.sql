-- 226: the SAP copy from 225 is retired; the feed has its own indexes now
--
-- Migration 225 kept an indexed copy of sap_odata_api.quality_inspect and
-- zsd_outbound_despatch in schema sap_copy, because the feed had no index on
-- date, plant/location, customer or gate-out date. On 16 Dec 2026 the SAP
-- Sync team added exactly those indexes to the feed tables themselves
-- (quality_inspect_plant_sloc_date, quality_inspect_qltstartdate,
-- zsd_outbound_despatch_customer_gateout / _one_truck / _gateout / _batch).
--
-- Checked on production the same day, server time for 1-15 Dec: MTD grade
-- 5.6 ms on the feed vs 6.0 ms on the copy, despatch by batch 4.5 vs 4.5,
-- identical rows. The copy bought nothing more, so the code stopped reading
-- it (sap_source, commit after e71ca80) and this removes it.
--
-- Nothing is lost: every row in sap_copy is a row still in sap_odata_api.
-- Apply only after the release without sap_copy.py is running, or the old
-- job would log an error every three minutes until it is replaced.

SET lock_timeout = '5s';

DROP SCHEMA IF EXISTS sap_copy CASCADE;
