# Deploy note — Organisation / HR structure

**To:** DevOps
**From:** Akash (Mines dashboard)
**Date:** 11 December 2026

## What to deploy

| | |
|---|---|
| Repo | `balasorealloys/Mines-System` |
| Branch | `Daily-Check-In-11-12-2026` |
| Commit | `7df752438eb576f05b08c6cf38e9fa1569ee5734` (`7df7524`) |
| Moved from | `6f5c8cc` — clean fast-forward, nothing dropped |
| Size | 18 commits, 23 files, +5513 / −62 |

Deploy that **exact sha**, not the branch tip. Several people work this branch
and the tip may have moved by the time you read this.

## Run no migrations

Migrations **186 to 191** are in the commit and are **already applied** to the
shared database — all six on 11 December. `check_migrations.py` reports
*"All 217 declared"*. There is nothing for you to run, and re-running is not
needed.

This matters less than it sounds: every change is additive — `org_unit.scope`
(default `MINE`), `org_post.is_body` (default `false`),
`org_post.functional_reports_to_post_id` and `org_post.title_id` (both
nullable), plus one new table `org_post_title`. Production's **current** code
has been running against this schema all afternoon without noticing, which is
also why there is no rush and no ordering problem between the database and
the deploy.

191 adds two triggers on `org_post`. Both no-op when `title_id` is null, which
is what the old code writes, so the running build is unaffected either way.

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

## Verified before handover

- `npm run build` — exit 0, TypeScript clean, 3/3 static pages
- Backend imports clean in a fresh process; 23 organisation routes present
- Migration replay order checked: no duplicate numbers in 186–191, and none
  references a table a later file creates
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

## One gap

The same commits are **not** on the dev remote
(`BAL-Swastik-3090/mis-mines-dashboard`) — that push was blocked at my end.
`LCM-merge-19-11-2026` has not been moved. Both are outstanding; say if you
want them before you deploy rather than after.

## What this ships

The Organisation module becomes something HR maintains rather than reads.
An Outlook-style chart of people with add / edit / remove on the cards, the
corporate–mine split so finance staff sitting at the mine stop appearing in
the mine's own chain, dotted functional reporting beside solid departmental
reporting, a presentation view, and a title list the whole company picks from
instead of 132 separately typed strings.
