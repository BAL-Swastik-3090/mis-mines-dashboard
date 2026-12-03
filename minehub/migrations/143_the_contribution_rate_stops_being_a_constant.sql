-- 143 · The contribution rate stops being a constant
-- ===========================================================================
--
-- AMIRA values every tonne of lost chromium through the ferro-chrome it would
-- have become:
--
--     chromium lost (MT)
--       / 0.60            -> MT of HC FeCr not produced (FeCr is 60% Cr)
--       x Rs 45,000/MT    -> contribution forgone (NSR 1,15,000 - var 70,000)
--       / 100,000         -> Rs. Lacs
--
-- All three of those numbers were hard-coded in services/amira.py, at the
-- mine's instruction, with a comment saying NSR "will eventually want a source
-- of its own, the way the IBM rate got one in services/ibm_rates.py". This is
-- that source.
--
-- ── WHY EFFECTIVE-DATED AND NOT ONE CURRENT VALUE ──────────────────────────
-- AMIRA is always run over a window, and NSR in June is not NSR in December.
-- A single editable value would mean typing December's price silently rewrote
-- every report ever run -- including last June's, which somebody quoted in a
-- meeting and can now never reproduce.
--
-- So a rate is a PERIOD, not a setting. A report uses the latest period
-- effective on or before the month it ends in, which is exactly the rule
-- ibm_rates.py already applies to the IBM bulletin: a November report takes
-- November's rates the day they land and October's until then, and a report
-- re-run over a past month keeps that month's rates however long ago it was.
-- You change a rate by adding a period, not by overwriting one.
--
-- ── WHY CHROMIUM'S OWN CHEMISTRY IS NOT IN HERE ────────────────────────────
-- Net Chromium multiplies by 104/152 -- the molecular weight of chromium over
-- chromium oxide. That is stoichiometry, not policy, and it stays a constant
-- in amira.py. Putting it on a form invites somebody to "correct" it, and
-- every Net Chromium figure on the screen would move with no sign that
-- anything had been edited. The three numbers here are a market price, a
-- cost, and a product spec. Those are the ones that move.
--
-- ── FeCr Cr CONTENT IS HERE, THOUGH IT LOOKS LIKE CHEMISTRY ────────────────
-- 0.60 is not a constant of nature; it is what grade of ferro-chrome the
-- plant makes. If the plant moves to a different grade the divisor moves with
-- it, and every rupee figure on the AMIRA screen is wrong until it does.
--
-- ── WHY NSR IS NOT CONSTRAINED TO EXCEED VARIABLE COST ─────────────────────
-- It is tempting, and it would be wrong. A period where variable cost exceeds
-- NSR is a real thing -- it is what a bad market looks like -- and the
-- arithmetic handles it: contribution goes negative and the screen prints it
-- in brackets, the same way it already prints a negative chromium loss. A
-- CHECK here would refuse to record the very month somebody most needs to
-- look back at. The form warns; the table does not refuse.
--
-- The three CHECKs that ARE here make a row readable on its own, which is the
-- lesson of 096: a rate of zero or a chromium content above 1 is not a bad
-- market, it is a typo, and it would produce an infinite or nonsensical
-- figure rather than a surprising one.
--
-- ── WHO MAY CHANGE IT ──────────────────────────────────────────────────────
-- A view/edit pair and a role, following 137/138/139 exactly. The role joins
-- the DAILY_DATA_ENTRY group, so it appears in People & Access as one more
-- chip in the picker that is already there rather than a tenth card beside
-- Management and Access Manager.
--
-- NOBODY IS PUT IN THE ROLE. Who sets a contribution rate at Kaliapani is the
-- mine's answer, not a migration's. The trigger on permission grants both new
-- codes to SUPERADMIN on insert and to nobody else, and MANAGEMENT is granted
-- them below so that it can in turn grant the role -- set_user_roles refuses
-- to let anybody hand out more than they hold, so without that the role would
-- be permanently ungrantable by the people who do the granting.
--
-- This is commercial data, not production data. The mine should expect a much
-- shorter list of names on this chip than on the other ten.
--
-- ── WHAT HAPPENS THE DAY THIS IS APPLIED ───────────────────────────────────
-- Nothing visible. The seed row below carries the three values that are in
-- amira.py today, effective 1 April 2026 -- the start of the financial year,
-- and comfortably before any data the dashboard holds. So every existing
-- AMIRA report reads EXACTLY as it reads now, to the paisa, until somebody
-- deliberately adds a second period. That is the point: this change is
-- invisible until it is used.

SET lock_timeout = '5s';
SET LOCAL search_path = minehub, public;

-- ── the periods ────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS mines_fecr_contribution_rate (
    rate_id              bigserial    PRIMARY KEY,

    -- The first day this set applies. UNIQUE because two sets effective the
    -- same day is not a richer history, it is an unanswerable question: the
    -- read picks "the latest period on or before this month" and two rows
    -- tied for latest would resolve by whichever the planner returned first.
    effective_from       date         NOT NULL UNIQUE,

    nsr_per_mt           numeric(12,2) NOT NULL,
    variable_cost_per_mt numeric(12,2) NOT NULL,

    -- Stored as a fraction (0.6000), not a percentage, because that is how
    -- the formula divides by it. A column holding 60 would need every reader
    -- to remember to divide by 100, and the one that forgot would be out by
    -- a factor of a hundred with no error anywhere.
    fecr_cr_content      numeric(5,4)  NOT NULL,

    -- Where the number came from -- a price circular, a costing review, a
    -- budget. Free text and optional, but it is the difference between a
    -- figure somebody can defend in a meeting and a figure somebody typed.
    note                 text,

    entered_by           text         NOT NULL,
    entered_at           timestamptz  NOT NULL DEFAULT now(),
    updated_by           text,
    updated_at           timestamptz,

    CONSTRAINT chk_fecr_rate_nsr_positive
        CHECK (nsr_per_mt > 0),
    CONSTRAINT chk_fecr_rate_var_cost_not_negative
        CHECK (variable_cost_per_mt >= 0),
    -- Above zero and at most pure chromium. 0.60 is HC FeCr; the band is
    -- wide on purpose, because this is the plant's business and not this
    -- table's -- it refuses impossibilities, not unusual choices.
    CONSTRAINT chk_fecr_rate_cr_content
        CHECK (fecr_cr_content > 0 AND fecr_cr_content <= 1)
);

COMMENT ON TABLE mines_fecr_contribution_rate IS
    'Effective-dated NSR, variable cost and FeCr chromium content that AMIRA '
    'values lost chromium at. A report uses the latest period effective on or '
    'before the month it ends in, so a past month reproduces. Read through '
    'services/fecr_rates.py; never read directly.';

COMMENT ON COLUMN mines_fecr_contribution_rate.effective_from IS
    'First day this set applies. Change a rate by adding a period, not by '
    'editing one -- editing is for correcting a figure that was typed wrong.';

COMMENT ON COLUMN mines_fecr_contribution_rate.fecr_cr_content IS
    'Chromium content of the ferro-chrome, as a FRACTION (0.6000 = 60%). The '
    'divisor in (chromium lost / this) = FeCr not produced.';

-- The read is "newest effective_from <= the month end", every page load.
CREATE INDEX IF NOT EXISTS idx_fecr_rate_effective
    ON mines_fecr_contribution_rate (effective_from DESC);

-- ── the period that is already in force ────────────────────────────────────
-- These three values are what services/amira.py has carried as constants.
-- Seeded from 1 April 2026 so that nothing on any existing report moves.
INSERT INTO mines_fecr_contribution_rate
       (effective_from, nsr_per_mt, variable_cost_per_mt, fecr_cr_content,
        note, entered_by)
VALUES ('2026-04-01', 115000.00, 70000.00, 0.6000,
        'Opening period. The values AMIRA carried as constants in '
        'services/amira.py before migration 143 gave them a source of their '
        'own; seeded from the start of FY 2026-27 so no existing report '
        'moves. Replace by adding a period, not by editing this row.',
        'migration-143')
ON CONFLICT (effective_from) DO NOTHING;

-- ── who may look, who may change ───────────────────────────────────────────
INSERT INTO permission (code, module, name, description, is_sensitive, sort_order)
VALUES
  ('fecrrate.view', 'Operations', 'Read the FeCr contribution rates',
   'See the NSR, variable cost and ferro-chrome chromium content that AMIRA '
   'values lost chromium at, period by period.', FALSE, 514),
  -- Sensitive. It is not a production figure: it is a market price and a
  -- cost, and every rupee figure on the AMIRA screen moves with it.
  ('fecrrate.edit', 'Operations', 'Set the FeCr contribution rates',
   'Add or correct a contribution-rate period. Every Contribution Loss '
   'figure on AMIRA for the months a period covers is calculated from it.',
   TRUE, 515)
ON CONFLICT (code) DO NOTHING;

-- ── the role, in the group the other ten entry roles are in ────────────────
INSERT INTO role (code, name, description, is_system, status, created_by,
                  group_code)
VALUES
  ('ENTRY_FECR_RATE', 'Entry · Contribution Rate',
   'Set the NSR, variable cost and ferro-chrome chromium content AMIRA '
   'values lost chromium at. Opens that one tab of the Daily Entry Hub. '
   'Commercial, not production -- a much shorter list than the other ten.',
   FALSE, 'ACTIVE', 'migration-143', 'DAILY_DATA_ENTRY')
ON CONFLICT (code) DO NOTHING;

INSERT INTO role_permission (role_id, permission_id, granted_by)
SELECT r.role_id, p.permission_id, 'migration-143'
  FROM role r
  JOIN permission p ON p.code IN ('fecrrate.view', 'fecrrate.edit')
 WHERE r.code = 'ENTRY_FECR_RATE'
ON CONFLICT DO NOTHING;

-- ── Management: so it can set a rate, and so it can grant the role ─────────
INSERT INTO role_permission (role_id, permission_id, granted_by)
SELECT r.role_id, p.permission_id, 'migration-143'
  FROM role r, permission p
 WHERE r.code = 'MANAGEMENT'
   AND p.code IN ('fecrrate.view', 'fecrrate.edit')
ON CONFLICT DO NOTHING;
