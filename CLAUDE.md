# Working in this repository

## A new table ships with a migration. Always.

If a branch reads or writes a table, `minehub/migrations/` must contain the
`CREATE TABLE` for it, in the same branch. No exceptions, including for a
table you created by hand while building the feature.

**Why this keeps happening.** A table created by hand is immediately visible
to whatever you are developing against, the feature works end to end, every
test passes, and nothing anywhere says the definition was never written down.
There is no symptom until the schema has to exist somewhere else — and then it
only exists in the one place nobody can copy it from.

**There are two databases, and BOTH ARE PRODUCTION. They are not a dev/prod
pair.** This file has now been wrong about them twice, in opposite directions,
and each error cost something:

- Until 11 December 2026 it said "development and production share one
  database". Six migrations went in against one connection, the checker
  answered "All 217 declared" against that connection, and DevOps was told in
  writing there was nothing to run. DevOps looked, found none of the six, and
  held the deploy. They were right to.
- The correction then overshot, and said `.env` points at a development
  database `192.168.10.30` / `devappdb`. **It does not, and it did not.**
  Checked on 16 December 2026 by asking the engine itself.

What is actually there:

| | | |
|---|---|---|
| **Postgres** | `192.168.10.27` / `corpappdb`, schema `minehub` | **production.** Everything. This is the database. |
| **MySQL** | `80.9.2.78` / `balcorpdb` | **production too**, and shared with other applications. One job left — below. |

**MySQL's one remaining job is standing in for the SAP feed.** The mine's own
plans left it in migration 127, and `plan_source.py` refuses to fall back to it
on purpose — minehub holds the plans now and balcorpdb holds a frozen copy that
stops being true the first time somebody files a day. What still reads MySQL is
`sap_source.sap_rows` / `sap_one`: `sap_session(db)` picks the Postgres OData
feed when it is ready and yields the MySQL session when it is not. 54 call
sites across a dozen services hand it that session.

So a router taking `Depends(get_db)` is NOT necessarily dead wiring, and this
is the trap when auditing it: twenty-one modules take the MySQL session and
not one of them calls `.execute()` on it. Measured that way it looks unused.
It is passed straight into `sap_rows(db, ...)`, which is where it is used.
Grep for the helpers, not for `db.execute`, before deleting anything.

**Whatever you are told here, ask the engine before you claim a migration is
applied.** The host is the one fact that decides whether a `--status` answer
means anything:

```bash
backend/venv/Scripts/python.exe -I -c "
import sys; sys.path.insert(0, r'D:\\Mines_Dashboard\\backend')
from app.minehub_db import engine
print(engine.url.host, engine.url.database)"
```

And because the Postgres this points at is production: **applying is the
DBA's, not yours.** Rehearse inside a transaction and roll back — a migration
of inserts can be proved that way without writing anything. It is a separate
step after the push; never assume the deploy carries the schema with it.

**What it has already cost.** Four tables ran for months with no migration
behind them — `desilting_plan` and the three `technoton_*` tables, 4.6
million rows between them. They were finally written down in migration 099.

**On 10 December 2026 the checker reported, for the first time, "All 213
declared".** Do not read that as the permanent answer — read it as what the
checker says, and run it yourself. It got there because three workstreams
each wrote down what they had been building live: nine `dsr_*` and eight
`mines_hourly_*` tables (146-153), and the equipment-alert set including
`asset_tag` and `dsr_setting` (151-162), which had been created against the
live database as an unwritten `migration-157` and `MIGRATION_162` and are now
157 and 162 on disk.

Three more pairs nearly joined them and were caught at review in November
2026 — the equipment excavation plan (migration 096) and the four shifting
tables (098), each written after the fact by reading the live database back.
Nine `dsr_*` and eight `mines_hourly_*` tables did the same through November
and early December, and were declared on 9 December by migrations 146-153.

**Numbers are not yours just because the repo has not used them.** On 9
December 2026 the repo's highest file was 156 while the live database had
already been written to by a `MIGRATION_162`, created at 23:40 that evening.
Three teams were numbering at once, and **thirteen numbers now name more than
one file**: 073, 110, and every number from 146 to 156. **151 names three.**

`apply_migration.py` keys on the full filename, so nothing collides or is
skipped — but within a shared number the files run in ALPHABETICAL order, not
the order anybody intended. Today that is survivable: no file needs a table
that a later-sorting file creates, which was checked rather than assumed. It
is luck, not design. The next collision is one where
`156_an_alert...` has to run after `156_the_shift...` and cannot.

So, before you take a number: check the files, check the log, ask the
database what has already been claimed, leave room above all three, and say
in the team channel which number you are taking.

**And a replay is not proved by the files existing.** Sort them the way
`apply_migration.py` does — by full stem — and check that nothing references
a table a later file creates. A duplicate number is where that breaks, and it
breaks on a new environment, which is the one place nobody is watching.

```bash
ls minehub/migrations/ | tail -5
python minehub/apply_migration.py --status | tail -3
```

**Renaming an applied migration orphans its record, silently.**
`apply_migration.py` keys on the full stem, so the log row keeps pointing at
a filename that no longer exists and the renamed file reads as never applied.

This is the duplicate-number problem wearing a different face, and it had
already happened six times before anybody looked. Six files were shifted up
by three — `104`-`109` became `107`-`112` — after they had been applied and
recorded. On **10 December 2026** `schema_migration` still held all six under
their old names, and all six counted as unrecorded.

Finding them is one query. Run it after any rename, and before you conclude
from `--status` that something was never applied:

```bash
backend/venv/Scripts/python.exe -I -c "
import sys, pathlib; sys.path.insert(0, r'D:\Mines_Dashboard\backend')
from sqlalchemy import text
from app.minehub_db import SessionLocal
files = {p.stem for p in pathlib.Path('minehub/migrations').glob('*.sql')}
db = SessionLocal()
rows = {r[0] for r in db.execute(text('select migration_id from minehub.schema_migration'))}
print('recorded but no file of that name:', sorted(rows - files) or 'none')"
```

When you fix one, **move the old row's `applied_at` onto the correctly-named
row before deleting it**. That timestamp is the only record of when the
migration really ran; the six repaired on 10 December kept their true
November dates that way. A row re-recorded today, saying today, is worse
evidence than the one you threw out.

One orphan is deliberate: `086_the_sap_rows_kept_where_we_can_index_them`.
The `086` on disk is a different migration, not a renaming of that one, so
there is nothing to merge it into. It belongs to the OData set the DBA
applies. Leave it.

**And "the objects exist" is not the test on its own.** A later migration may
remove an earlier one's work on purpose, so an artefact-by-artefact check
reports a false negative and tempts you to re-run something that already ran.

Migration 117 created unique index `availability_event_one_open_per_asset`.
Migration 161 dropped it deliberately, replacing it with
`availability_event_one_open_per_asset_source` — the same guarantee, widened
by `source`. Checked on its own, 117 shows 10 of 11 artefacts present and
looks half-applied. It is fully applied. Read forward through the later files
before believing an absence.

**What the log holds, as of 10 December 2026:** 162 recorded, 14 not. Forty
of those were recorded that day by proving each one against `minehub` —
every table, column, index, constraint, function, trigger, view and
permission code the file creates — not by `--reconcile`.

**Never run `--reconcile`.** It records every unrecorded file at once, and
`142_the_mine_has_one_list_of_places_not_three` is among them: the superseded
Location Master design, which carries a DO-NOT-APPLY banner and genuinely has
not run — not one of its ten artefacts exists. Reconciling would stamp it
applied and the next person would skip it forever. The remaining thirteen are
the DBA's to record, because only he knows the dates.

**Writing one after the fact is not the same thing.** A migration recovered
from a live database is a guess until it is proved. Both 096 and 098 were
verified by building the file into a throwaway schema inside a transaction
and comparing it to `minehub` column by column, then rolling back — and 096's
first draft was three CHECK constraints short. Those three constraints are
what make a history row readable on its own. Nobody would have noticed they
were missing until a row turned up that violated them.

**Check before you open the branch:**

```bash
python minehub/check_migrations.py
```

It names every table that is live but undeclared. Partitions of a declared
parent are not counted.

**Run it from a branch with the full migration set.** It compares the live
database against `minehub/migrations/` as that branch has it, so a branch six
files behind reports 136 undeclared tables and looks broken. That number is
the branch, not the database. Rebase or merge first, then read the result.

**And beware a checker that is lying to you.** A harness that builds a
migration into a scratch schema has to prove the scratch schema actually
gained something before it compares anything. These migrations use unqualified
table names, so rewriting a `minehub.` prefix does not redirect them —
`SET LOCAL search_path` does. Get that wrong and the statements run against
the live schema, do nothing because they are `IF NOT EXISTS`, and the
comparison then passes judgement on an empty scratch schema and returns a
confident PASS that means nothing. Assert the table count went up first.

## `--reload` lies on this machine. Restart the backend yourself.

uvicorn's reloader does not reliably complete a reload on Windows here. It
logs `WatchFiles detected changes ... Reloading...`, the new worker never
finishes starting, **no `Application startup complete` follows** — and the
OLD worker keeps answering requests, with 200s in the log the whole time.
There is no error. The server simply serves yesterday's code while telling
you it reloaded.

This has already cost one round trip: a summary panel was rewritten,
verified in a fresh Python process, and shipped — and the screen still
showed the old figures because the running server had never picked the
change up.

So: start the backend **without** `--reload` and restart it after any
backend edit. And when you verify, check the two startup lines are there
*after* the restart:

```
INFO:     Started server process [...]
INFO:     Application startup complete.
```

A reload line with no startup line after it means nothing was reloaded.

**Verifying in a fresh `python` process is not verifying the server.** It
proves the file is right, not that the process serving the page has it.
Either restart first, or check the response the browser actually received.

## A migration gets `SET lock_timeout` before it gets run

`ALTER TABLE` takes an ACCESS EXCLUSIVE lock. It does not only wait — **a
queued exclusive lock blocks every reader behind it**, so one migration that
cannot get in takes the table down for everyone while it waits.

This has now happened twice on this estate.

On **31 October 2026** an `ALTER TABLE ... ADD COLUMN` on `action_item` ran
against live traffic that was inserting, and held for **17 seconds**. Four of
that day's five deadlocks were a single deployment.

On **10 November 2026** three retries of migrations 105/106 stacked four
queued `ALTER TABLE`s behind a `pg_dump` that had been running for 25 minutes
— and `pg_dump` holds ACCESS SHARE on every table for its whole run, so there
was no window at all. The retries, not the backup, were what held the OEE
tables shut.

So, every time:

```sql
SET lock_timeout = '5s';
```

Five seconds of waiting costs nothing and fails cleanly. Without it the
statement waits on the server's default — 50 seconds here — with every reader
queued behind it.

**Check what is already holding locks before you start**, and retry on a
timer rather than in a loop:

```sql
SELECT pid, application_name, client_addr, state,
       now() - xact_start AS age, left(query, 60)
  FROM pg_stat_activity
 WHERE datname = current_database() AND xact_start IS NOT NULL
 ORDER BY xact_start;
```

A long-running `pg_dump` means wait for it, not retry into it. And cancel
only sessions you started: `pg_cancel_backend` on somebody else's backup is
how a restore goes missing.

## A migration that carries its own COMMIT cannot be rehearsed

The safe way to try a migration is to run it inside a transaction and roll
back. That only works if the file leaves transaction control alone.

**Check before you trust a rehearsal:**

```bash
grep -nE '^\s*(BEGIN|COMMIT|END)\s*;' minehub/migrations/*.sql
```

On 16 November 2026 four of the twelve HOTO migrations — 119, 120, 121 and
122 — carried their own `BEGIN; … COMMIT;`. Run inside an outer transaction,
119's COMMIT ended it, and **114 through 119 became permanent**. The
`rollback()` at the end covered only 123 to 125. The run was reported as
"rehearsed and rolled back, production unchanged". It was a partial live
apply, and the proof it had happened was the next run reading 179 tables
where it expected 167.

Nothing was damaged — the files are idempotent and the set was going in
anyway — but the assurance was false, which is worse than having no
assurance.

So: grep for transaction control first. If a file has it, either rehearse it
on a scratch database rather than in a transaction, or accept that running it
IS applying it and say so.

**And check the end state by what the files actually do**, not by column names
you expect. Four of the "missing" columns in that set were missing only from
the guess: the migration adds `bulk_answered` and `kind`, not
`taken_by_operator_id`. Read the `ADD COLUMN` lines, then look for those.

## Deploying: replace the tree, never extract over it

`tar -xf` into the live directory adds and overwrites. It never DELETES, so a
file the commit removed stays on disk. Next.js compiles everything under
`frontend/src`, so one orphan importing a type the commit deleted fails the
whole build.

This happened on 12 November 2026. `KamLossTreeSection.tsx` and
`useKamLossTree.ts` were deleted by the commit, survived the extract, and
broke `npm run build` on an import of `KamLossNode` — which no longer
existed. The pre-build had passed minutes earlier because it extracted into
an EMPTY directory.

It failed loudly, which was luck. A stale file that still compiles would have
shipped silently and gone on serving a page the commit removed.

So: build the new tree somewhere clean, carry the untracked files over
(`.env`, the `.env.bak-*`, `.deployed_commit`, the stray HTML and MD), then
swap directories. Keep the compose project name — it comes from the directory
name, so the directory has to stay `mines_dashboard`.

And write `.deployed_commit` AFTER the build succeeds, not before. Written
first, it claims a commit that is not running, which is worse than no marker
at all.

## Related

- Migrations are applied by hand by a DBA role, not by the application. The
  app connects as `mines_app`, which can read and write `minehub` and read
  `sap_odata_api`, `balcorpdb` and `public` — and nothing else. See migration
  095.
- An endpoint with `response_model=` drops any field its schema does not
  name, silently. Change a service's output shape and change the schema in
  the same commit, and verify through the response, not the service.
