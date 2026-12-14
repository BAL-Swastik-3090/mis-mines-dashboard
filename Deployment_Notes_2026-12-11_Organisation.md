# Deploy note — Organisation / HR structure

**To:** DevOps
**From:** Akash (Mines dashboard)
**Date:** 11 December 2026

## What to deploy

| | |
|---|---|
| Repo | `balasorealloys/Mines-System` |
| Branch | `Daily-Check-In-11-12-2026` |
| Size | 18 commits, 23 files, +5513 / −62 |

**Merge it, do not deploy the sha.** `7df7524` forks from `6f5c8cc` and
production is at `2dcdba5`, which carries two changes my branch does not —
the DSR HSD FILLING column and the check-in note removal. Deploying my sha
would roll both back.

## Correction — the migrations are NOT applied to production

An earlier version of this note said migrations 186–191 were already applied
and there was nothing to run. **That was wrong, and DevOps was right to hold
the deploy.**

I had been working against `192.168.10.30 / devappdb`. Every migration and
every check, including the *"All 217 declared"*, answered for that database
and said nothing about `192.168.10.27 / corpappdb`. The repo's own CLAUDE.md
stated that development and production share one database; they do not, and
that line has been corrected in this commit so the next person does not
repeat it.

**So all six still have to be applied to production, by the DBA, before the
deploy.**

### `deck_head` and `deck_node` are a false alarm

These were reported missing. They are `CREATE TEMP TABLE` inside 187 — one of
them `ON COMMIT DROP` — so they never persist on any database, including dev.
Nothing is wrong there and nothing needs creating.

### Order

Dependencies are real, not just numeric:

| Run | Why |
|---|---|
| **186** first | creates `org_post_vacancy`, which 187, 188 and 192 all write to |
| **187** after 186 | loads the structure deck; raises vacancies into 186's table |
| **188** after 187 | creates the Board and the corporate units, moves posts onto them |
| **192** after 188 | marks the Board a body; it looks up the `BOARD` unit 188 creates |
| **189**, **191** | independent — anywhere after 186 |

Filename order satisfies all of it. Dipesh's `190_dsr_hsd_filling_loss_head`
is unrelated and touches no `org_*` or `party` table, so it can go before or
after.

### Yes, 187 and 188 are meant for production

They are the feature. 187 loads the 8 December structure deck — 80 people into
posts, creating `party` rows for staff who had none. 188 splits corporate from
mine so finance staff sitting at Kaliapani stop appearing in the mine's own
reporting chain.

Both write real data, so both carry guards that `RAISE EXCEPTION` rather than
half-apply: 187 has one, 188 has five — missing corporate units, a mine with
no parent, Barik not landing, Accounts/Finance still under the mine, and more
than one root. If production's base data differs from dev's, they will refuse
and roll back rather than leave a mess. All six set `lock_timeout = '5s'`.

None of the six carries its own transaction control, so each is rehearsable:
run it in a transaction and roll back to see what it would do first.

### Numbering — fixed

`190_a_body_is_not_a_vacant_seat` clashed with Dipesh's `190_dsr_hsd_filling_loss_head`.
**It is now `192_a_body_is_not_a_vacant_seat`.** The dev log row was moved with
it and kept its real `applied_at`, so nothing orphaned. Please take the file
list from the merged branch rather than from this note's earlier version.

## Deploying

Standard stack, nothing special:

```bash
cd <app-root>/mines_dashboard
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Two things that have bitten this project before, both still true:

1. **Replace the tree, do not extract over it.** `tar -xf` into the live
   directory adds and overwrites but never deletes, so a file the commit
   removed stays on disk and Next.js compiles it. That broke a build on
   12 November on an import of a type that no longer existed. Build the new
   tree somewhere clean, carry the untracked files across (`.env`, the
   `.env.bak-*`, `.deployed_commit`, the stray HTML and MD), then swap
   directories.
2. **The directory has to stay `mines_dashboard`** — the compose project name
   comes from it. And keep `docker-compose.override.yml`: it parks the
   bundled nginx in the `disabled` profile so it cannot collide with the host
   nginx serving the other ~20 BAL apps.

Write `.deployed_commit` **after** the build succeeds, not before.

## Verified before handover (on dev, which is the point above)

- `npm run build` — exit 0, TypeScript clean, 3/3 static pages
- Backend imports clean in a fresh process; 23 organisation routes present
- Migration replay order checked across every branch, which is how the
  duplicate 190 was found and fixed
- Working tree clean, everything committed

## Smoke test after deploy

Only two files carry the behaviour: `backend/app/routers/organisation.py` and
`frontend/src/components/sections/OrganisationSection.tsx`.

Open **Organisation** and check:

1. **Chart** draws people, opens on BK Padhi, and the Board sits at the top
2. **Titles** tab lists 132 titles with post counts
3. A department panel shows its posts with Confirm / Change / pencil
4. `GET /api/organisation/chart` returns 134 posts, one root

If the chart shows a single lone card instead of the tree, that is the
disconnected-post case — a post saved with no reporting line. The banner on
the chart names it. It is handled, not a deploy fault.

## 12 December — the 192/191 ordering bug is fixed

DevOps applied the six as 186, 187, 188, 189, **192, 191**, because in
filename order 192's guard fails with *"the board post is not marked as a
body"*. Their diagnosis was exactly right: 191 puts a BEFORE trigger on
`org_post` that takes the title from the title list whenever `title` or
`title_id` is written, so 192's plain `UPDATE ... SET title` was reverted to
`'Board'` — the name 188 gives it. `is_body` did land; only the rename was
lost, and the guard checks both.

It never showed on dev because there the file ran as **190**, before 191
existed. It surfaced on production precisely because the numbering had been
corrected. The renumber was right and so was running them out of order.

**192 now renames through the title list** rather than writing the column, so
the trigger carries the rename instead of fighting it — which is the behaviour
191 was built for, and it leaves the post and the list agreeing rather than
papering over a disagreement. The new block returns early when
`org_post_title` does not exist, so the file is still correct in the order you
actually ran it.

Verified on dev inside a transaction, rolled back: the old file reproduces
your exact error in filename order; the new one renames and marks correctly;
running it twice changes nothing; it is still correct with 191 absent; and no
body carries an open vacancy either way.

**Production needs nothing re-run.** In the order you applied them, 192 set
the title before the list existed, and 191 then seeded `'Board of Directors'`
from that post and pointed `title_id` at it. 191's third guard raises if any
post disagrees with the list it points at — it passed, so they agree. The file
change is for a fresh replay only.

## Still outstanding at my end

- The commits are **not** on `BAL-Swastik-3090/mis-mines-dashboard` — that
  push was blocked here.
- `LCM-merge-19-11-2026` has not been moved, and on your reading it should not
  be until the merge is done.
- Three commits are not pushed: `07c5ccf`, `4a38fe9` and the 192 fix. The
  push to `BAL-Swastik-3090/mis-mines-dashboard` is blocked at my end, and
  that is the repo `LCM-merge-19-11-2026` lives in, so somebody else has to
  land them.

## What this ships

The Organisation module becomes something HR maintains rather than reads.
An Outlook-style chart of people with add / edit / remove on the cards, the
corporate–mine split so finance staff sitting at the mine stop appearing in
the mine's own chain, dotted functional reporting beside solid departmental
reporting, a presentation view, and a title list the whole company picks from
instead of 132 separately typed strings.
