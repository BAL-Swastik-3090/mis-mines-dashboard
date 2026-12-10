# Request to DevOps: HOTO security release to production

**Subject:** HOTO tablet security fixes: merge `hoto-mineapp-10-12-2026` into production

Dear DevOps Team,

Please move the HOTO security release to production. This is the set of fixes asked for before the VAPT of the HOTO tablet app.

## What to deploy

| | |
|---|---|
| Repository | BAL-Swastik-3090/mis-mines-dashboard (origin) |
| Branch | `hoto-mineapp-10-12-2026`, its tip |
| Based on | `LCM-merge-19-11-2026` @ 36ca314, what production runs today |
| Merge | Fast-forward: nothing on the production branch is lost |

**What it changes:**
- **HOTO tablet API (backend):** device sign-in, handover and photo checks, rate limits and input validation.
- **Dashboard sign-in, small change:** the cookie is now signed with PyJWT instead of python-jose. The tokens are the same standard HS256, so **nobody is signed out** by the deploy.
- **Backend libraries** (`backend/requirements.txt`):
  - fastapi 0.115.5 → 0.120.4
  - starlette → 0.49.3 (fixes CVE-2025-54121 and CVE-2025-62727)
  - python-jose → PyJWT 2.15.1
  - Pillow 12.3.0 pinned
- **Frontend:** no change.
- **Other modules:** nothing outside HOTO changes, apart from the sign-in file and the libraries above. The library upgrade was checked by loading the whole backend on the old and new versions: the route table and API document were identical, and uploads, downloads, cookies and database sessions behaved the same.

## Steps, in this order

**1. Database: three migrations, by the DBA role, on corpappdb, in this order:**

```
python minehub/apply_migration.py minehub/migrations/170_one_handover_sheet_for_every_vehicle.sql
python minehub/apply_migration.py minehub/migrations/171_a_tablet_key_is_found_by_its_hash_and_an_uncollected_one_lapses.sql
python minehub/apply_migration.py minehub/migrations/172_a_photo_keeps_the_hash_it_arrived_with.sql
```

- **172 must be applied before the new backend starts.** Without it, tablet photo uploads fail until it is applied. The tablets retry, so nothing is lost.
- **What they do:**
  - 170 publishes the mine's handover check sheet for every vehicle type except Drill.
  - 171 adds an index on tablet keys and clears approvals that were never collected.
  - 172 adds one nullable column to hoto_photo.
- **171 and 172 are safe with the backend running today**, so they can go in ahead of the code.
- **Apply 170 in the same window as the code.** On today's backend, a tablet that had not synced since 170 would have its handover refused; the new backend accepts it.
- **Locks:** each file starts with `SET lock_timeout = '5s'`. If one times out, wait and retry later rather than in a loop. Check `pg_stat_activity` for a running pg_dump first.
- **Rehearsal:** no file contains BEGIN or COMMIT, so each can be rehearsed in a transaction and rolled back first if you prefer.
- **Numbering:** 170 to 172 are not used on any other branch.

**2. Code:**
- Fast-forward the production branch to `hoto-mineapp-10-12-2026`.
- Deploy as usual: **replace the tree, do not extract over it** (see CLAUDE.md).
- **Rebuild the backend image**, because requirements.txt changed.
- Write `.deployed_commit` after the build succeeds.

**3. Checks after the restart:**
- `/api/health` returns 200.
- Dashboard sign-in works, and someone already signed in stays signed in.
- The HOTO pages on the dashboard open: Register, Devices, App.
- `POST /api/hoto/device/hello` with no device key returns 401 with a JSON message, not 500.

## Not for DevOps (Mines IT is handling these)
- **nginx entry for the tablet address:** the updated file is `deploy/nginx/mineapp.balasorealloys.in`, installed with sudo on 192.168.10.29.
- **Separating the public sites from the internal ones:** IT's plan, keeping 443 (a second internal IP on the web server that serves only the public sites). An earlier "443 to 8443" request is withdrawn.
- **Tablet app 0.4.0:** built and published from the dashboard's HOTO > App page after this deploy.

## Rolling back
- **Code:** redeploy 36ca314 and rebuild the backend image.
- **Migrations:** they can stay. The old code runs with all three; only the refusal described under 170 comes back, for tablets that have not synced since.

## Please note
- **VAPT:** tablets will **not** go into real use on the public address until the VAPT is done and cleared, as the security team asked. This deploy puts the fixes in place for that test.

Please tell us when it is live, so we can check the tablet side.

Regards,
Mines IT
