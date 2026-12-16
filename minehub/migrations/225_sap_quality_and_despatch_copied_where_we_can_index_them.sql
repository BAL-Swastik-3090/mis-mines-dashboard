-- 225: SAP quality and despatch rows, copied where we can index them
--
-- WHY. The two SAP reads the dashboard runs most read the OData feed's
-- sap_odata_api.quality_inspect (through the view pp_quality_inspection) and
-- sap_odata_api.zsd_outbound_despatch. Neither is indexed on a date, a
-- customer or the gate-in of a truck, and both belong to the feed (owner
-- bal_dba, shared with other applications), so they are not ours to index.
-- From pg_stat_statements, 3 Nov - 16 Dec 2026: the top quality reads ran
-- 24,500 times at 180-200 ms, the despatch reads thousands of times at
-- 100-600 ms.
--
-- Measured on 16 Dec 2026 against an indexed copy built inside a rolled-back
-- transaction: identical rows, and 3.5-6 ms of server time instead of
-- 120-270 ms.
--
-- HOW IT IS USED. sap_source.sap_session() puts sap_copy FIRST on the search
-- path of a SAP read -- but only while sap_copy_sync says the copy is fresh.
-- So the unqualified FROM pp_quality_inspection / zsd_outbound_despatch in
-- the existing queries land here with no call site changed, and a copy that
-- stops being refreshed drops out by itself and the reads go back to the feed.
--
-- HOW IT IS KEPT EXACT. Both feed tables carry a primary key, and each copied
-- row carries row_hash = md5 of the whole feed row. A pass deletes copy rows
-- whose (key, hash) the feed no longer has and inserts feed rows whose key the
-- copy lacks: inserts, changes and deletions in SAP all arrive, and an
-- unchanged row is never rewritten. See app/services/sap_copy.py.
--
-- AND IT ONLY COMPARES WHEN SAP HAS WRITTEN. A full comparison reads the
-- whole feed (9.3 s on 16 Dec 2026) and the feed is loaded in batches -- it
-- did not change once in a ten-minute watch. Every three minutes would have
-- cost more than the reads it saves. So a pass first reads the feed tables'
-- insert/update/delete counters (pg_stat_user_tables, near free) and compares
-- only when they moved since the last pass, or six hours have gone by.
--
-- Column names and types are the feed's own, read from the live catalogue on
-- 16 Dec 2026, in the feed's order (the sync inserts by position).

SET lock_timeout = '5s';

CREATE SCHEMA IF NOT EXISTS sap_copy;

CREATE TABLE IF NOT EXISTS sap_copy.pp_quality_inspection (
    lot_number                   character varying(20),
    plant                        character varying(6),
    material_no                  character varying(40),
    material_desc                character varying(255),
    lot_quantity                 numeric(18,3),
    lot_qty_unit                 character varying(255),
    qlt_start_date               date,
    inspection_type              character varying(10),
    short_text                   character varying(255),
    created_by                   character varying(255),
    group_name                   character varying(255),
    supplier                     character varying(255),
    batch                        character varying(255),
    storage_location             character varying(255),
    po_no                        character varying(255),
    po_item                      character varying(255),
    document_type                character varying(255),
    mat_doc_year                 character varying(255),
    mat_doc_no                   character varying(12),
    mat_doc_item                 character varying(10),
    posting_date                 date,
    movement_type                character varying(255),
    stock_held_plant             character varying(255),
    lot_stock_st_loc             character varying(255),
    sample_size                  numeric(18,3),
    unrestricted_use_stock       numeric(18,3),
    posted_qty                   numeric(18,3),
    actually_quantity            numeric(18,3),
    actual_lot_quantity          numeric(18,3),
    gl_acc_no                    character varying(255),
    node_number                  character varying(10),
    inspec_char_no               character varying(10),
    short_text_ins_char          character varying(255),
    result                       numeric(18,4),
    msg                          character varying(255),
    row_hash                     text NOT NULL,
    PRIMARY KEY (lot_number, node_number, inspec_char_no)
);
CREATE INDEX IF NOT EXISTS pp_quality_inspection_plant_sloc_date
    ON sap_copy.pp_quality_inspection (plant, storage_location, qlt_start_date);
CREATE INDEX IF NOT EXISTS pp_quality_inspection_batch_plant_sloc
    ON sap_copy.pp_quality_inspection (batch, plant, storage_location);
CREATE INDEX IF NOT EXISTS pp_quality_inspection_date
    ON sap_copy.pp_quality_inspection (qlt_start_date);

CREATE TABLE IF NOT EXISTS sap_copy.zsd_outbound_despatch (
    vehicleno                    text,
    gateindate                   date,
    gateinno                     text,
    salesno                      text,
    gateintime                   text,
    invoiceno                    text,
    netvalue                     bigint,
    taxamount                    bigint,
    invoicedate                  date,
    deliveryno                   text,
    deliverydat                  date,
    dname                        text,
    dlno                         text,
    transporter                  text,
    grossweight                  text,
    tareweight                   text,
    netweight                    text,
    netwghtorig                  bigint,
    pkgweight                    bigint,
    bagweight                    bigint,
    weightunit                   text,
    bagcount                     text,
    bagcode                      text,
    material                     text,
    matdesc                      text,
    routecode                    text,
    routedesc                    text,
    customer                     text,
    lrno                         text,
    gateouttime                  text,
    gateoutdate                  date,
    gateoutno                    text,
    weighbridge                  text,
    wbind                        text,
    zremarks                     text,
    stofla                       text,
    sofla                        text,
    batch                        text,
    rfidno                       text,
    customerno                   text,
    customername                 text,
    row_hash                     text NOT NULL,
    PRIMARY KEY (gateinno, deliveryno, gateoutno)
);
CREATE INDEX IF NOT EXISTS zsd_outbound_despatch_customer_gateout
    ON sap_copy.zsd_outbound_despatch (customerno, gateoutdate);
CREATE INDEX IF NOT EXISTS zsd_outbound_despatch_one_truck
    ON sap_copy.zsd_outbound_despatch (gateindate, gateinno, vehicleno);
CREATE INDEX IF NOT EXISTS zsd_outbound_despatch_gateout
    ON sap_copy.zsd_outbound_despatch (gateoutdate);
CREATE INDEX IF NOT EXISTS zsd_outbound_despatch_batch
    ON sap_copy.zsd_outbound_despatch (batch);

-- One row: when the copy was last brought level with the feed.
CREATE TABLE IF NOT EXISTS sap_copy.sap_copy_sync (
    sync_id       smallint PRIMARY KEY DEFAULT 1 CHECK (sync_id = 1),
    last_run_at   timestamptz,
    last_ok_at    timestamptz,
    last_seconds  numeric(8,2),
    last_changed  jsonb,
    last_error    text,
    last_full_at  timestamptz,       -- last full comparison
    feed_stats    jsonb              -- feed counters as of that comparison
);
INSERT INTO sap_copy.sap_copy_sync (sync_id) VALUES (1) ON CONFLICT DO NOTHING;

GRANT USAGE ON SCHEMA sap_copy TO mines_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA sap_copy TO mines_app;
