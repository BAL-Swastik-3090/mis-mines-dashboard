# Migration 149 on production — what to check, and what to do

**Written 14 December 2026.** Everything below was established on
development (`192.168.10.30` / `devappdb`). **Production has not been
checked** — that is what this note is asking for.

---

## In one line

Two different migrations are both numbered **149**, the log on development
was wrong about **both of them in opposite directions**, and one of the two
is the reason **filing the excavation plan fails with a 500**. Production
needs checking against its own schema, not against its log.

---

## Do this

```
psql -h 192.168.10.27 -d corpappdb -f minehub/ops/149_production_check.sql
```

It is **read-only**. It writes nothing, takes no locks beyond catalogue
reads, and is safe at any time of day. It prints one line per artefact with
`ok` or `ACTION NEEDED`.

Then, for anything marked `ACTION NEEDED`:

```
psql -h 192.168.10.27 -d corpappdb -f minehub/ops/149_production_fix.sql
```

Every section of the fix is guarded, so running one that has already been
applied changes nothing. Each statement in it is byte-identical to the
migration file it comes from — the only additions are `BEGIN`/`COMMIT`,
`SET lock_timeout = '5s'` and `SET LOCAL search_path`.

**The log repair at the bottom of the fix file is commented out on
purpose.** It needs a real date, and only you have it.

---

## Why the log cannot answer this

`minehub/migrations/` contains two files numbered 149:

```
149_hourly_production_column_identity.sql
149_the_history_table_admits_the_excavation_plan.sql
```

On development they were wrong in **opposite** directions:

| file | log says | reality |
|---|---|---|
| `149_the_history_table_admits_the_excavation_plan` | applied 2026-12-08 11:31:36 | **had never run** |
| `149_hourly_production_column_identity` | not recorded | **had run** (table and columns present) |

So "is 149 applied?" has two different answers depending on which file you
mean, and the log is wrong about each of them. Checking the schema artefact
by artefact is the only thing that settles it — which is what the check
script does. It reports the log too, but only as context, never as the
verdict.

### How this most likely happened

A migration recorded as applied without having run is what
`--reconcile` does: it stamps every unrecorded file at once. `CLAUDE.md`
says never to run it, for exactly this reason.

But the duplicate number is the more likely trap here. Proving "149" against
the database finds the **hourly** one's artefacts present — table, columns,
everything — and concludes 149 is applied. If the stem recorded at that
moment is the **history** one, you get precisely the state development was
in: the wrong file marked applied, the right one left unrecorded, and both
answers wrong.

This is the duplicate-number hazard `CLAUDE.md` warns about, with real
consequences rather than theoretical ones. **Thirteen numbers name more than
one file** (073, 110, and 146–156; 151 names three). 149 is the first one
known to have actually gone wrong.

---

## What is at stake

`plan_entry_hist` was built by migration 127 for the two plans that existed
then:

```sql
plan_kind varchar(16) NOT NULL CHECK (plan_kind IN ('DESPATCH', 'COBP'))
```

Migration 128 added a **third** plan — excavation — and did not widen it.
`routers/plan_entry.py` writes one history row per changed figure with
`plan_kind` taken from the plan itself, so filing a month of excavation
sends `'EXCAVATION'` into a column that permits two words and not that one.

**The history INSERT shares the transaction with the figures**, so the
constraint violation takes the whole save down. The month does not land.
Nobody gets a partial save to notice — they get a 500 and nothing on file.

On development, `plan_entry_hist` held **zero rows of any kind**: not one
month of any of the three plans had ever been filed through that screen
since 127. That was the evidence it had never worked.

The check script reports that row count for production too. **If it comes
back zero there as well, nobody has successfully filed a plan through that
screen on production either.**

---

## One more gap, found while writing this

`ck_mines_hourly_point_not_self` — part of the *hourly* 149 — is **missing
on development** too, even though the rest of that migration had run. No
later migration drops it (189 drops `org_post_functional_not_self`, which is
a different constraint on a different table).

Nothing blocks adding it: `mines_hourly_point` holds 43 rows, 0 merged, 0
that would violate it. It is **Section 2** of the fix script.

**Development still needs this one applied** — I did not apply it there.

---

## Two things that are not yours, but belong in the same conversation

**1. The fuel stock GROUP BY, still live.** `backend/app/services/fuel_sync.py`
line 111 on `LCM-merge-19-11-2026` (`2e1a5ed`) still reads:

```sql
GROUP BY report_date, CAST(plant AS CHAR), TRIM(LEADING '0' FROM material)
```

Postgres raises `function pg_catalog.ltrim(bigint, unknown) does not exist`
on that, every 15 minutes, so the stock mirror has stopped. A previous author
diagnosed it correctly in a comment and fixed the SELECT list but missed the
GROUP BY two lines below. There is a second, latent bug in the same line:
`CAST(plant AS CHAR)` is `char(1)` in Postgres, which would have folded
1100, 1110 and 1200 together under `'1'`.

This is a **code** fix and needs a deploy, not a migration. It is fixed on
`Business-Plan-13-12-2026` and verified: a full pass returns 2405 stock rows
and 102 order lines with plants `'1100'`, `'1110'`, `'1200'` intact.

**2. Migration 196.** DevOps reported it as present in the production log
with no code behind it. The check script prints what the log holds for 196
so it can be looked at in the same pass. Opposite direction to 149 — logged
without the code having arrived — but the same class of problem.

---

## What not to do

- **Do not run `--reconcile`.** Besides being how a file gets marked applied
  without running,
  `142_the_mine_has_one_list_of_places_not_three` carries a DO-NOT-APPLY
  banner and genuinely has not run. Reconciling would stamp it applied and
  the next person would skip it forever.
- **Do not record a migration as of today** when it ran in November. The
  timestamp is the only record of when it really ran; a row that says today
  is worse evidence than the one you replaced.
- **Do not retry a timed-out ALTER in a loop.** A queued exclusive lock
  blocks every reader behind it. Find what is holding the table first — a
  `pg_dump` holds ACCESS SHARE on everything for its whole run — and come
  back when it is done.

---

## Files

| file | what it is |
|---|---|
| `minehub/ops/149_production_check.sql` | read-only; run first |
| `minehub/ops/149_production_fix.sql` | guarded repair; run only what the check flags |
| `minehub/ops/149_WHAT_TO_DO.md` | this note |
