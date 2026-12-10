-- 157: a machine can be labelled more than one way.
--
-- ── WHY ─────────────────────────────────────────────────────────────────────
-- The register answers what a machine IS -- its class, its make, who owns it,
-- what it is rated at. It has nowhere to put what the mine CALLS it, and the
-- mine calls machines a great many things the schema will never have a column
-- for.
--
-- The daily pre-deployment sheet shows exactly which things. "SANY 480
-- (EXCAVATOR) (NEW)". "Excavator Zaxis-220-8 (Crusher)". "Excavator Long Boom
-- 450-1(EDDY PUMP)". "Tata Hitachi 490-Geocore". "TATA HITACHI 210 (EXCAVATOR
-- -BRAKER)". Every one of those brackets is a label somebody needed and had
-- nowhere to put, so it went into the machine's name -- where it cannot be
-- filtered, cannot be counted, and has to be retyped identically by every
-- person who makes a list.
--
-- ── WHY A CATALOGUE AND NOT FREE TEXT ──────────────────────────────────────
-- Free text on each machine gives you NEW, new, New and "NEW " inside a
-- month, and a filter that finds a quarter of what it should. A catalogue
-- means the label is chosen, not retyped, and renaming it corrects every
-- machine carrying it at once.
--
-- The cost is a second step the first time a label is needed. That is paid
-- once per label, not once per machine.
--
-- ── WHY A LINK TABLE AND NOT A COLUMN ──────────────────────────────────────
-- A machine is new AND hired AND carries a breaker. Any single column forces
-- a choice between those, and the choice is always wrong for somebody.
--
-- ── WHAT THIS DELIBERATELY DOES NOT REPLACE ────────────────────────────────
-- Ownership, propulsion and class stay columns. They are facts with one
-- answer that the platform reasons about -- hire rates, EV counts, the paper
-- norms of migration 154 all read them. A tag is what people say about a
-- machine, not what the system computes from it, and the moment a tag starts
-- driving a calculation it should become a column.

SET lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS asset_tag (
    asset_tag_id bigserial PRIMARY KEY,
    --: Upper case and stable: this is the thing a filter matches and an
    --: export carries. The label is what a reader sees and may be changed
    --: freely; the code is the identity and should not be.
    code text NOT NULL
        CHECK (code = upper(btrim(code))
               AND length(btrim(code)) BETWEEN 2 AND 24),
    label text NOT NULL CHECK (length(btrim(label)) BETWEEN 1 AND 40),
    --: Which of the interface's colours it wears. Named rather than a hex
    --: value so a tag cannot be given a colour that reads as an alert or
    --: disappears against the row behind it.
    tone text NOT NULL DEFAULT 'slate'
        CHECK (tone IN ('navy', 'gold', 'violet', 'indigo', 'teal', 'rose',
                        'amber', 'sky', 'emerald', 'slate')),
    --: What it is for. A tag whose meaning lives only in the head of the
    --: person who made it is one nobody else applies correctly.
    note text,
    --: Retired rather than deleted. Deleting a tag would silently strip it
    --: from every machine carrying it, and the mine would discover that by
    --: noticing a list had got shorter.
    is_active boolean NOT NULL DEFAULT TRUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by text,
    CONSTRAINT uq_asset_tag_code UNIQUE (code)
);

COMMENT ON TABLE asset_tag IS
    'The labels the mine puts on machines -- new, old, hired, the attachment '
    'it is carrying, who it came from. Chosen from a catalogue rather than '
    'typed, so a filter finds all of them. Migration 157.';

CREATE TABLE IF NOT EXISTS asset_tag_link (
    asset_id bigint NOT NULL REFERENCES asset (asset_id) ON DELETE CASCADE,
    asset_tag_id bigint NOT NULL
        REFERENCES asset_tag (asset_tag_id) ON DELETE CASCADE,
    tagged_at timestamptz NOT NULL DEFAULT now(),
    tagged_by text,
    PRIMARY KEY (asset_id, asset_tag_id)
);

COMMENT ON TABLE asset_tag_link IS
    'Which machines carry which labels. A machine may carry several -- new '
    'AND hired AND fitted with a breaker are all true at once. Migration 157.';

-- "Which machines are tagged NEW", which is the filter.
CREATE INDEX IF NOT EXISTS asset_tag_link_by_tag
    ON asset_tag_link (asset_tag_id, asset_id);

-- ── a starting vocabulary, read off the mine's own sheet ────────────────────
-- Not invented here. Every one of these is a bracket already being typed into
-- a machine name on the daily pre-deployment status, which is the evidence
-- that somebody needs it. The mine renames, re-colours or retires any of them
-- without a migration; this only means the screen does not open empty, which
-- is how a tagging feature gets used once and abandoned.
INSERT INTO asset_tag (code, label, tone, note, created_by) VALUES
    ('NEW',       'New',        'emerald',
     'Recently taken on. The pre-deployment sheet marks these by hand.', 'migration-157'),
    ('OLD',       'Old',        'slate',
     'Long in service — watched more closely, replaced sooner.', 'migration-157'),
    ('GEOCORE',   'Geocore',    'violet',
     'Came from Geocore. Written into machine names today.', 'migration-157'),
    ('EDDY_PUMP', 'Eddy pump',  'sky',
     'Fitted with an eddy pump attachment for silt evacuation.', 'migration-157'),
    ('CRUSHER',   'Crusher',    'amber',
     'Bucket crusher attachment rather than a plain bucket.', 'migration-157'),
    ('BREAKER',   'Breaker',    'amber',
     'Hydraulic breaker attachment.', 'migration-157'),
    ('LONG_BOOM', 'Long boom',  'indigo',
     'Long boom configuration.', 'migration-157')
ON CONFLICT (code) DO NOTHING;

-- ── ownership, for the reason 151, 153 and 154 all needed it ───────────────
DO $$
DECLARE established_owner text; t text;
BEGIN
    SELECT pg_get_userbyid(c.relowner) INTO established_owner
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'minehub' AND c.relname = 'asset';

    FOREACH t IN ARRAY ARRAY['asset_tag', 'asset_tag_link'] LOOP
        IF established_owner IS NOT NULL THEN
            EXECUTE format('ALTER TABLE minehub.%I OWNER TO %I', t, established_owner);
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mines_app') THEN
            EXECUTE format(
                'GRANT SELECT, INSERT, UPDATE, DELETE ON minehub.%I TO mines_app', t);
        END IF;
    END LOOP;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mines_app') THEN
        EXECUTE 'GRANT USAGE, SELECT ON SEQUENCE '
                'minehub.asset_tag_asset_tag_id_seq TO mines_app';
    END IF;
END $$;
