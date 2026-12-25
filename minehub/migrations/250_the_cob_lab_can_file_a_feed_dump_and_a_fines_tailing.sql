-- 250: The COB lab's two occasional streams become enterable, and the day's
--      completeness counter stops counting them.
--
-- WHAT WAS MISSING. Migration 235 seeded three streams because that is what
-- the mine asked for, and said in writing that "a fourth is an INSERT". It
-- also measured the source at 2,855 rows. The source table actually carries
-- FIVE Sampling_Type values, and the seed silently dropped two of them:
--
--     Feed dump       98 rows   29 Dec 2025 .. 28 Nov 2026
--     Fines tailing    2 rows    5 Jan 2026,    8 Dec 2026
--
-- 100 readings the lab filed have no home in minehub. That is the whole of
-- the 2,878 (MySQL) vs 2,769 (minehub) gap, and it is why 99 date+shift
-- pairs read three readings here and four there.
--
-- WHY THEY ARE OPTIONAL, AND WHY THAT NEEDED A COLUMN. Feed dump ran for
-- eleven months and stopped; Fines tailing has been filed twice in a year.
-- A day is COMPLETE at nine readings -- 3 shifts x 3 core streams -- and the
-- screen says so ("0 of 9 readings filed for this day"). Counting these two
-- would make every day in the table's history, and every ordinary day from
-- now on, read short. So the stream table gains is_optional: the stream is
-- offered on the form and stored when filed, and ignored by the counter.
--
-- WHAT EACH ONE TAKES, FROM WHAT THE LAB ACTUALLY RECORDS.
--
--   Feed dump     is dumped feed, and reads like feed: Cr2O3 9.90-31.21
--                 (avg 22.11) and FeO 27.30-41.82 (avg 32.93) on 97 of its
--                 98 rows. Moisture has never been recorded on it -- 95 rows
--                 hold a literal '0' and three hold 'NA'. The field is
--                 OFFERED but NOT REQUIRED: it is a feed stream, and if the
--                 lab starts measuring it the form must take it without a
--                 release. Every historic row seeds with moisture blank.
--
--   Fines tailing mirrors C.tailing exactly, which is what its two rows show:
--                 Cr2O3 7.99 and 9.90, FeO '0' on both, moisture '0' on both.
--                 Neither FeO nor moisture, same as the stream it is a
--                 variant of. If that ever changes it is an UPDATE here, not
--                 a release -- which is the point of this table.
--
-- A NOTE FOR WHOEVER READS THE TAILINGS GRADE. Five C.tailing rows in the
-- source carry a real FeO and a Cr2O3 of 20-29% (18 Feb, 15 Mar, 30 Mar,
-- 11 Apr, 30 May 2026). Tailings run 5-12%; those five read like Feed dump
-- rows filed against the wrong stream. They are NOT reclassified here --
-- that is the mine's call, not a migration's -- but their Cr2O3 is in
-- cob._get_tailings_cr on those five days and is lifting it.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;


-- ── A stream can be offered without being expected ──────────────────────────
-- DEFAULT false, so the three streams already there keep counting and no
-- past day changes its completeness.
ALTER TABLE cobp_sample_stream
    ADD COLUMN IF NOT EXISTS is_optional boolean NOT NULL DEFAULT false;

COMMENT ON COLUMN cobp_sample_stream.is_optional IS
    'The stream is offered on the entry form but is not counted toward a '
    'day''s nine readings. For streams the plant samples occasionally.';


-- ── The two streams the 235 seed left behind ────────────────────────────────
INSERT INTO cobp_sample_stream
    (stream_code, label, sort_order, takes_feo, takes_moisture,
     moisture_required, is_optional, created_by)
VALUES
    ('FEED_DUMP',     'Feed dump',     40, true,  true,  false, true, 'migration-250'),
    ('FINES_TAILING', 'Fines tailing', 50, false, false, false, true, 'migration-250')
ON CONFLICT (stream_code) DO NOTHING;
