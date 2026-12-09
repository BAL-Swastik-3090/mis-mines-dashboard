-- 148 · A face answers to more than one spelling
-- ===========================================================================
--
-- The mine's monthly plan arrives as a spreadsheet whose columns are headed
-- with the name of a working face. Nobody types that name the same way twice.
-- Across the thirteen months already filed, SEVENTEEN faces have been written
-- SEVENTY different ways:
--
--   face #3, "West ore&ob", has been filed as West ob, West side OB,
--   West ore, West(120-144Mrl), West orer&ob, Wesdt ore&ob, West olre&ob,
--   West ore& ob, West ob &ore, West Bench OB 82 to 94 MRL, and six more.
--
-- Until now the only place a spelling was recorded was excavation_plan.
-- face_desc, the free text beside the foreign key. That is a note about one
-- filed row; it is not a statement that the wording MEANS that face, and it
-- cannot be read by the next upload. So every month the same five headings
-- are resolved again, by hand, from memory.
--
-- This table is that statement, written once and kept.
--
-- ── WHY face_desc COULD NOT BE PROMOTED INTO IT ─────────────────────────────
-- The obvious move is to seed the alias list from the 70 spellings already
-- filed. It is wrong, and the data says why: TWELVE of those spellings have
-- been filed against MORE THAN ONE face, over 2,222 rows.
--
--   north ob  → faces 8 and 9          west ob   → faces 3, 4 and 5
--   south ob  → faces 5, 6, 9 and 10   pbe ore   → faces 2, 3 and 15
--   east ob   → faces 1, 2 and 9       west ore  → faces 3, 11 and 13
--
-- Faces 3 and 4 are both ACTIVE, and so are 2 and 3. These are not historical
-- oddities that retirement has made safe: "west ob" is a shorthand that has
-- genuinely meant two faces the mine is working today. An alias row saying it
-- means one of them would be an invention, and every later upload would
-- inherit it silently.
--
-- So the ambiguous twelve are NOT seeded. They stay what they are: history,
-- readable on the rows that carry them, resolvable by a person if anyone ever
-- needs to. Only spellings proved by a month of filed rows are seeded below.
--
-- ── WHAT THIS TABLE IS NOT ──────────────────────────────────────────────────
-- It is not a second face list. mine_face is the master, 17 rows, and every
-- name in it is distinct even after normalising. This table only records the
-- OTHER words that reach the same row -- it has no name, kind, bench or
-- status of its own, and nothing joins to it but the upload.
--
-- It is also not a fuzzy index. Matching a misspelling to a face is done in
-- Python, at upload time, and its answer is always a SUGGESTION a person
-- confirms. It is never stored here until they do. The reason is measured:
-- "Pit Bottom East" and "Pit Bottom West" -- two different faces -- are 93.3%
-- similar, while the real typo "West orer&ob" is 96.8% similar to its own
-- face. No similarity threshold separates them. The rule that does is
-- word-aware and refuses any difference in a compass word, and even that is
-- only ever allowed to suggest.
--
-- ── alias_norm, AND WHY THE KEY IS NOT THE RAW TEXT ─────────────────────────
-- The stored key is the normalised form: lower case, '&' spelled 'and',
-- punctuation reduced to single spaces, trimmed. "North-West OB", "North West
-- OB" and "north west  ob" are one key, so the mine does not have to be
-- consistent about hyphens for the alias to hold. The raw wording is kept
-- beside it, because what somebody actually typed is worth seeing on the
-- screen that offers to remember it.
--
-- Normalisation lives in services/mine_face_resolve.py and is applied by the
-- application before it reads or writes this table. It is NOT a generated
-- column: Postgres would need its own copy of the rule, the two would drift,
-- and the drift would be silent.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

-- ── the other words that mean a face ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS mine_face_alias (

    -- The normalised spelling. PRIMARY KEY, so one wording can never resolve
    -- to two faces -- the exact failure the twelve ambiguous spellings above
    -- would otherwise reintroduce.
    alias_norm  varchar(80) PRIMARY KEY
                CHECK (btrim(alias_norm) <> ''),

    -- What was actually typed, the first time this alias was confirmed.
    alias_text  varchar(80) NOT NULL
                CHECK (btrim(alias_text) <> ''),

    face_no     integer     NOT NULL
                REFERENCES mine_face (face_no) ON DELETE CASCADE,

    -- CONFIRMED: a person chose this face for this wording.
    -- SEEDED:    proved by rows already filed against that face.
    -- Kept apart so a seeded guess can be reviewed, and so nobody later reads
    -- the whole table as having been agreed by somebody.
    origin      varchar(10) NOT NULL DEFAULT 'CONFIRMED'
                CHECK (origin IN ('CONFIRMED', 'SEEDED')),

    entry_id    varchar(32) NOT NULL,
    entry_date  timestamptz NOT NULL DEFAULT now(),
    updated_by  varchar(32),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE mine_face_alias IS
  'The other spellings that mean a face. Read by the excavation plan upload '
  'to turn a spreadsheet column heading into mine_face.face_no without '
  'asking twice. One row per normalised wording -- an alias can never mean '
  'two faces. Seeded only from spellings a filed month proves; the twelve '
  'that history shows meaning several faces are deliberately absent.';

COMMENT ON COLUMN mine_face_alias.alias_norm IS
  'Lower case, & as and, punctuation to single spaces, trimmed. Computed by '
  'services/mine_face_resolve.py, NOT by the database -- one copy of the '
  'rule, so it cannot drift.';

COMMENT ON COLUMN mine_face_alias.origin IS
  'CONFIRMED: a person chose it. SEEDED: proved by filed rows at migration '
  'time and never reviewed.';

-- The upload resolves every heading in one pass and then lists them by face.
CREATE INDEX IF NOT EXISTS idx_mine_face_alias_face
    ON mine_face_alias (face_no);


-- ── the five the December sheet proves ─────────────────────────────────────
-- KCM_Plan_Dec26_Shiftwise.xlsx heads its columns with these, and all 403
-- December rows are already filed against the face named here. Four of the
-- five differ from the master only in case or a hyphen and would resolve
-- without an alias; they are written down anyway, so the record of what the
-- mine's own sheet says does not depend on a matching rule staying as it is.
--
-- The fifth, "West side OB", is the one that needs this table: it resolves to
-- face #3, whose master name is "West ore&ob", and no rule in the world gets
-- there from the text.
INSERT INTO mine_face_alias (alias_norm, alias_text, face_no, origin, entry_id)
VALUES
    ('pit bottom east', 'Pit bottom East',  2, 'SEEDED', 'migration-148'),
    ('pit bottom west', 'Pit bottom West',  4, 'SEEDED', 'migration-148'),
    ('north ob',        'North OB',         8, 'SEEDED', 'migration-148'),
    ('north west ob',   'North-West OB',   25, 'SEEDED', 'migration-148'),
    ('west side ob',    'West side OB',     3, 'SEEDED', 'migration-148')
ON CONFLICT (alias_norm) DO NOTHING;


-- ── permissions ────────────────────────────────────────────────────────────
-- mines_app reads the aliases on every upload and writes one when somebody
-- confirms a heading. Migration 095 is the statement of what that role may
-- touch; this follows the same shape as the entry tables it already writes.
GRANT SELECT, INSERT, UPDATE, DELETE ON mine_face_alias TO mines_app;
