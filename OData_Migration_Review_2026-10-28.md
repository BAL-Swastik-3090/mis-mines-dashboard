# OData migration review — commit `a289123`

**Branch** `pg-odata-source-28-10-2026` · **Author** Akash Yadav, 27 Oct 2026 16:07 IST
**Reviewed** 28 Oct 2026, against the live balcorpdb (MySQL) and the live MineHub (Postgres)

**Verdict** — the code is correct and faster. **Two migrations have not been applied, and one
behavioural conflict must be resolved before this merges.** Neither is a defect in the commit.

---

## How this was tested

The commit was checked out into a throwaway git worktree, so the running dev server was never
touched. Every service was then called twice through the same code path — once with the OData
feed live, once with `sap_source._ready()` forced to `False`, which is exactly the path a cold
feed takes in production — and the two results compared leaf by leaf.

| script | what it checks |
| --- | --- |
| `t2_compare.py` | service output, feed vs balcorpdb |
| `t3_edges.py` | fallback, search_path leakage, missing rows |
| `t4_rest.py` | row-count gaps, connection pool |
| `t7_dedup.py` | Rehandling after the service's own DISTINCT |
| `t9_qgap.py` | the quality-feed gap, by month |

---

## PASSED — verified, no action needed

### 1. The numbers do not move

Nine comparisons, roughly 1,400 leaf values, all identical.

| service | window | feed | balcorpdb | result |
| --- | --- | --- | --- | --- |
| `production.get_daily_actuals` | Sep | 1,451 ms | 2,556 ms | 210 values identical |
| `production.get_mtd_totals` | Sep | 522 ms | 1,603 ms | 12 values identical |
| `oee.get_oee_per_machine` | Sep | 760 ms | 890 ms | 346 values identical |
| `production.get_daily_actuals` | Oct | **313 ms** | 1,406 ms | 189 values identical |
| `production.get_mtd_totals` | Oct | **523 ms** | 1,511 ms | 12 values identical |
| `oee.get_oee_per_machine` | Oct | **651 ms** | 844 ms | 408 values identical |
| `production.get_daily_actuals` | Jul–Oct | **319 ms** | 1,377 ms | 819 values identical |
| `production.get_mtd_totals` | Jul–Oct | **539 ms** | 1,329 ms | 12 values identical |
| `oee.get_oee_per_machine` | Jul–Oct | **714 ms** | 855 ms | 408 values identical |

`get_daily_actuals` over Jul–Oct goes from 1,377 ms to 319 ms — a 4.3× improvement on the
slowest read behind the Production screen.

### 2. Every failure path behaves

| what was simulated | result |
| --- | --- |
| normal read | unqualified `pp_production` resolves to `sap_odata_api`, **not** the stale mirror |
| six consecutive SAP reads, then a fresh session | resolves to `minehub` — **`SET LOCAL` does not leak into the pool** |
| second call inside the 60 s readiness cache | still reverses the path correctly |
| Postgres unreachable (`SessionLocal` raising) | falls back to balcorpdb, returned 398,294 rows, no exception |
| feed present but empty | falls back to balcorpdb |
| connection cost of one dashboard page | pool 5 + 10 overflow; checked-out count unchanged after three SAP reads, nothing leaked |

The cached-readiness case was the one worth doubting. `SET LOCAL` needs an open transaction,
and a cached `_ready()` skips the SELECT that would normally open one. SQLAlchemy's autobegin
opens it on the `SET LOCAL` itself, so it holds — verified, not assumed.

### 3. Every row-count difference is accounted for

| table | feed | balcorpdb | finding |
| --- | --- | --- | --- |
| `pp_production` | 397,860 | 397,860 | identical |
| `zpm_iw29_notifications` | 54,350 | 54,361 | the 11 extra are plants 1100/1110, type M7 — **none are the mine's breakdowns**, B/D Hrs unaffected |
| `pp_prod_order_confirmation` | 53,511 | 30,775 | feed has 347 more MINE_EXV rows, but they are duplicates — after the service's own `DISTINCT`, October Rehandling is **62,271.33 m³ from either source** |
| `mm_plant_maint_calibration` | 45,457 | 45,489 | 979 distinct equipment on both sides |

### 4. Migration 088 cannot drop the wrong tables

088 issues unqualified `DROP TABLE IF EXISTS pp_production` and four more. That is only safe if
`sap_odata_api` is *not* on the search path when it runs. Checked: `minehub/migrate.py` line 101
sets `SET search_path TO "minehub", public` on the shared connection before any file runs, so
the DROPs can only reach the mirror. **Safe as written.**

---

## MUST FIX BEFORE MIGRATION

### Issue 1 — migrations 082 to 088 have not been applied *(blocker)*

`python minehub/migrate.py --status` shows the applied set stopping at **081**. Pending on this
branch: **082, 083, 084, 086, 087, 088** (there is no 085).

Current state of the database:

```
minehub.pp_production                 STILL THERE   <- mirror not dropped
minehub.zpm_iw29_notifications        STILL THERE
minehub.mm_plant_maint_calibration    STILL THERE
minehub.pp_prod_order_confirmation    STILL THERE
sap_odata_api.pp_quality_inspection   VIEW ABSENT
```

Two separate consequences.

**(a) The `SET LOCAL` guard is currently load-bearing, not defensive.** The mirror is still
first on the search path, so that one line is the only thing standing between the platform and
the wrong numbers Akash measured — 0 MT of ore for 26 October against 1,422, and 482 breakdown
hours for TATA-470(2) against 62. It works, as verified above, but there is no second line of
defence. 088 removes the trap rather than stepping around it.

**(b) `sap_source.AVAILABLE` lists a relation that cannot be resolved.** The underlying data
*is* in Postgres — `sap_odata_api.quality_inspect`, 424,004 rows, 2023-12-23 to 2026-10-27.
What is missing is the **view** 087 creates over it. The two tables hold the same 35 fields
spelled differently, and not one of the 29 non-trivial names matches:

| balcorpdb | feed |
| --- | --- |
| `LOT_NUMBER` | `lotnumber` |
| `QLT_START_DATE` | `qltstartdate` |
| `INSPEC_CHAR_NO` | `inspeccharno` |
| `POSTED_QTY` | `postedqty` |
| `ACTUALLY_QUANTITY` | `actuallyquantity` |

Fourteen query sites select from this table, several naming most of the 35 columns. 087's view
aliases every column back to the underscored spelling so those queries resolve unchanged.

Nothing reads quality through `sap_session` today, so **nothing is broken right now**. But the
first person to wrap a quality read gets `relation "pp_quality_inspection" does not exist`
rather than a fallback to balcorpdb, because `_ready()` probes only `pp_production`.

**Correction required**

```bash
python minehub/migrate.py --status
python minehub/migrate.py --dry-run
python minehub/migrate.py
```

Then confirm:

```sql
SELECT count(*) FROM sap_odata_api.pp_quality_inspection;      -- expect ~424,000
SELECT count(*) FROM information_schema.tables
 WHERE table_schema = 'minehub' AND table_name = 'pp_production';   -- expect 0
```

---

### Issue 2 — the breakdown rule on this branch is the superseded one *(blocker)*

This branch's history contains `d902e79 "breakdown counted to the range it was raised in"`, and
its `backend/app/services/breakdown.py` still selects:

```sql
AND MALFUNCTION_START BETWEEN :bd_from_d AND :bd_to_d
```

That is the 26 October start-date rule. **The mine reversed it on 27 October.** Under it, a
breakdown carried over a month boundary disappears the moment the month turns — TATA-470(7) and
TATA-370(4) read 0.00 breakdown hours and 99% available while both were in fact down.

The replacement is on branch **`Breakdown-Hr-Logic-Fix-27-10-2026`**, commit **`fcc1855`**:

```sql
MALFUNCTION_START IS NOT NULL
AND MALFUNCTION_START <= :bd_to_d
AND (MALFUNCTION_END IS NULL OR MALFUNCTION_END >= :bd_from_d)
```

Overlap selection, then clipping to the window. Verified 16 of 16 across all six positions a
fault can take. Worked example: notification 20002435 (EX-7, raised 10 Sep 16:11, closed 24 Oct
15:17) contributes 487.82 h to September and 567.29 h to October, summing exactly to the fault's
whole 1,055.11 h.

**Correction required.** `breakdown.py` is modified by *both* branches and will conflict. The
merge must keep **both** changes:

- from `a289123` — the dialect split, so `TIMESTAMP(date, time)` becomes date + time on
  Postgres, and `db_now()` returns naive from either database;
- from `fcc1855` — the overlap `WHERE` clause above, replacing the `BETWEEN`.

Taking either side wholesale is wrong. Resolving in favour of `a289123` silently restores the
rule the mine rejected, and the screens will look fine while under-reporting downtime.

Suggested order: merge `Breakdown-Hr-Logic-Fix-27-10-2026` first, then rebase
`pg-odata-source-28-10-2026` on top of it and resolve `breakdown.py` by hand.

**Post-merge check**, against live data for October 2026:

```
TATA-470(7)   availability must NOT read ~99% while the machine is down
20002435      September 487.82 h, October 567.29 h, summing to 1,055.11 h
```

---

## For the business, before the review meeting

Migration 087's header warns that Cr₂O₃ and Cr-Fe on the Executive Summary **will move**, since
they were computed from an incomplete table — 218 inspection characteristics in September that
the MySQL sync never received.

Measured on the mine's own slice, plant 1200 and storage location ROM1, **they will not**:

```
2026-07   feed 23   mysql 23   +0
2026-08   feed 21   mysql 21   +0
2026-09   feed 24   mysql 24   +0
2026-10   feed 80   mysql 80   +0
```

The 111,272-row gap across the whole table is other plants and pre-2024 history. Recent
Executive Summary grades should be unchanged. Worth saying plainly, because the migration note
reads as though they will shift.

---

## Not a defect — for the record

A `401 Unauthorized` on `GET /api/auth/me` immediately after backend startup is the login check
working, not an error. The frontend calls it on load to ask whether a session exists; with no
cookie the server answers 401 and the login screen is shown
(`backend/app/routers/auth.py:91`). Worth investigating only if it is a 500, or if it persists
*after* signing in.

---

## Summary

| | |
| --- | --- |
| Service comparisons | **9 of 9 agree** |
| Failure-path tests | **6 of 6 pass** |
| Row-count gaps | **4 of 4 explained, none affect a mine figure** |
| Performance | up to **4.3× faster** |
| Blockers | **2** — migrations 082 to 088 unapplied; breakdown rule conflict |
| Defects found in `a289123` itself | **none** |
