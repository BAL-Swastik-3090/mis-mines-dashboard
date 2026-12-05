-- ===========================================================================
-- Despatch gate table: reversed / duplicated SAP documents
-- Run against PostgreSQL corpappdb.  Schema: sap_odata_api
--
-- Background: the gate table zsd_outbound_despatch is loaded append-only.
-- A row is inserted once and never updated or deleted -- 0 of 65,398
-- documents have ever received a second sync.  So when a delivery is
-- reversed or deleted in SAP, the row STAYS HERE FOREVER.
--
-- The delivery header sd_outbound_delivery is refreshed instead, so a
-- deleted document does eventually disappear from it.  Comparing the two
-- is what makes a dead document visible.
--
-- Two gotchas, both handled below:
--   * netweight is stored as TEXT         -> cast before summing
--   * delivery_no in the header is zero-padded ('0830057630')
--                                         -> LTRIM(...,'0') on both sides
-- ===========================================================================


-- ---------------------------------------------------------------------------
-- 1.  Is a given document still live in SAP, or deleted but still sitting
--     in the gate table?   Edit the IN-list to check any document.
-- ---------------------------------------------------------------------------
SELECT  d.gateindate,
        d.gateinno,
        d.vehicleno,
        TRIM(d.deliveryno)                                   AS delivery_no,
        CAST(NULLIF(TRIM(d.netweight),'') AS numeric)        AS net_mt,
        d.batch,
        CASE WHEN s.delivery_no IS NULL
             THEN 'DELETED IN SAP - still in gate table'
             ELSE 'live in SAP'
        END                                                  AS sap_status
  FROM  sap_odata_api.zsd_outbound_despatch d
  LEFT JOIN sap_odata_api.sd_outbound_delivery s
         ON LTRIM(TRIM(s.delivery_no),'0') = LTRIM(TRIM(COALESCE(d.deliveryno,'')),'0')
        AND s.delivery_item = '000010'
 WHERE  TRIM(d.deliveryno) IN
        ('830005730','830007030','830048258','830051029','830057630','830057670')
 ORDER BY d.gateindate, delivery_no;


-- ---------------------------------------------------------------------------
-- 2.  REVERSED AND RE-POSTED  (the 24 Nov 2026 case)
--     One truck = one (gateindate, gateinno).  Two rows under one gate-in
--     means the document was reversed and entered again.  The verdict column
--     shows which row the de-duplication rule keeps.
-- ---------------------------------------------------------------------------
WITH ranked AS (
  SELECT d.gateindate, d.gateinno, d.vehicleno, d.gateintime,
         TRIM(d.deliveryno)                            AS delivery_no,
         CAST(NULLIF(TRIM(d.netweight),'') AS numeric) AS net_mt,
         d.batch,
         COUNT(*)      OVER (PARTITION BY d.gateindate, d.gateinno) AS rows_for_this_truck,
         ROW_NUMBER()  OVER (PARTITION BY d.gateindate, d.gateinno
                             ORDER BY CASE WHEN COALESCE(TRIM(d.deliveryno),'') IN ('','0')
                                           THEN -1
                                           ELSE CAST(TRIM(d.deliveryno) AS numeric) END DESC) AS rn
    FROM sap_odata_api.zsd_outbound_despatch d
)
SELECT gateindate, gateinno, vehicleno, gateintime, delivery_no, net_mt, batch,
       CASE WHEN rn = 1 THEN 'KEEP  (latest document)'
            ELSE            'DROP  (reversed/superseded)' END AS verdict
  FROM ranked
 WHERE rows_for_this_truck > 1
 ORDER BY gateindate, gateinno, rn;


-- ---------------------------------------------------------------------------
-- 3.  DELETED IN SAP, NEVER RE-POSTED  (the 15 Jul 2024 case)
--     A lone row -- nothing to de-duplicate against -- whose delivery no
--     longer exists in SAP.  rows_for_this_truck = 1 is the dangerous kind:
--     a phantom truck no rule can catch from the gate table alone.
--
--     NOTE: the seven rows dated 2024-03-31 are NOT deletions.  The delivery
--     header's history simply starts later, so they have nothing to match.
--     Never filter despatch figures on this query -- it reports, it does not
--     decide.  The 30-day window keeps recent reversals out, because the
--     header lags behind the gate table by some days.
-- ---------------------------------------------------------------------------
SELECT  d.gateindate,
        d.gateinno,
        d.vehicleno,
        TRIM(d.deliveryno)                            AS delivery_no,
        CAST(NULLIF(TRIM(d.netweight),'') AS numeric) AS net_mt,
        d.batch,
        (SELECT COUNT(*) FROM sap_odata_api.zsd_outbound_despatch e
          WHERE e.gateindate = d.gateindate AND e.gateinno = d.gateinno) AS rows_for_this_truck
  FROM  sap_odata_api.zsd_outbound_despatch d
 WHERE  COALESCE(TRIM(d.deliveryno),'') NOT IN ('','0')
   AND  CAST(NULLIF(TRIM(d.netweight),'') AS numeric) > 0
   AND  d.gateindate < CURRENT_DATE - INTERVAL '30 days'
   AND  NOT EXISTS (SELECT 1 FROM sap_odata_api.sd_outbound_delivery s
                     WHERE LTRIM(TRIM(s.delivery_no),'0')
                         = LTRIM(TRIM(d.deliveryno),'0'))
 ORDER BY d.gateindate;


-- ---------------------------------------------------------------------------
-- 4.  What a batch looks like before and after de-duplication.
--     Edit the batch below.  K263004428 is 24 Nov 2026.
-- ---------------------------------------------------------------------------
WITH ranked AS (
  SELECT d.*,
         ROW_NUMBER() OVER (PARTITION BY d.gateindate, d.gateinno
                            ORDER BY CASE WHEN COALESCE(TRIM(d.deliveryno),'') IN ('','0')
                                          THEN -1
                                          ELSE CAST(TRIM(d.deliveryno) AS numeric) END DESC) AS rn
    FROM sap_odata_api.zsd_outbound_despatch d
   WHERE TRIM(d.batch) = 'K263004428'
)
SELECT 'as the feed gives it'  AS view,
       COUNT(*)                                                   AS trips,
       ROUND(SUM(CAST(NULLIF(TRIM(netweight),'') AS numeric)),2)   AS net_mt
  FROM ranked
UNION ALL
SELECT 'one row per truck',
       COUNT(*),
       ROUND(SUM(CAST(NULLIF(TRIM(netweight),'') AS numeric)),2)
  FROM ranked WHERE rn = 1;
