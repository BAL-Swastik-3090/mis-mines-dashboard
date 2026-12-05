# Deployment Notes — Mines Dashboard

**Branch:** `Weigh-Bridge-Quality-Security-02-11-2026`
**Repository:** `BAL-Swastik-3090/mis-mines-dashboard`
**Prepared:** 2026-11-03

---

## ⚠️ Read this first

**The backend will not start in production until `JWT_SECRET` is set.** This is
deliberate, not a bug. Session cookies are now cryptographically signed, and the
application refuses to boot rather than sign them with a placeholder key that is
visible in the source history.

Set the key (Step 1) **before** restarting the backend, or the container will
exit immediately.

**Every user is signed out once when this deploys.** Existing cookies hold a raw
session ID, which the new code rejects. One re-login, then normal. Worth a
heads-up to the mine before you restart.

---

## What is in this release

Five commits. No database migrations. No schema changes. No new frontend
environment variables.

| Commit | What it does |
|---|---|
| `9bb2462` | Weighbridge "Report from SAP" — new sidebar page reading `sap_odata_api.mines_weighbridge3` |
| `d158ab8` | Executive Summary: Total Despatch vs plan, Plant Output Quality Trend chart, plant renamed Jabamoyee → Sukinda |
| `c25aa54` | Session security: 20-minute idle timeout, one session per employee, login screen states the reason |
| `778aae7` | **JWT-signed session cookie** (needs `JWT_SECRET`) |
| `06258f5` | Weighbridge SAP: column "Ticket" renamed "Transaction ID" |

---

## Step 1 — Set `JWT_SECRET` (required, do this first)

On the production server, in the **repo root** — the same `.env` that already
holds the database credentials.

Both load paths read that file: `docker-compose.yml` passes it to the backend
container via `env_file`, and `backend/app/config.py` reads it directly if the
backend runs outside Docker.

Generate and append without the value ever appearing on screen or in shell
history:

```bash
cd /path/to/Mines_Dashboard
printf '\nJWT_SECRET=%s\n' "$(openssl rand -hex 32)" >> .env
```

Confirm it landed, still without printing it:

```bash
grep -c '^JWT_SECRET=' .env
awk -F= '/^JWT_SECRET=/{print "length:", length($2)}' .env
```

Expected: `1` and `length: 64`.

**Requirements for the key**

- At least 32 characters. 64 hex characters (the command above) is what we use.
- Must not be `change-this-secret` or any other placeholder — the code rejects
  those explicitly.
- Do **not** reuse `SECRET_KEY` if it is still the default.
- `.env` is gitignored. Do not commit this value, and do not send it over chat
  or email.

If your team keeps production secrets elsewhere — a vault, or a systemd
`EnvironmentFile` — put it there instead. Real environment variables take
precedence over the file.

---

## Step 2 — Deploy

```bash
cd /path/to/Mines_Dashboard
git fetch origin
git checkout Weigh-Bridge-Quality-Security-02-11-2026
git pull

docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

`env_file` is read at container start, so a running backend will not pick up the
new key without a restart. If you only need to restart the backend:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  up -d --force-recreate backend
```

---

## Step 3 — Verify

**a) The key was picked up.** This should print nothing:

```bash
docker compose logs backend 2>&1 | grep -i "JWT_SECRET not configured"
```

**b) The backend is actually up** (not crash-looping):

```bash
docker compose ps backend
docker compose logs --tail=40 backend
```

If the container exited, read the last log line. `RuntimeError: JWT_SECRET is
missing...` means Step 1 did not take effect — check you edited the `.env` next
to `docker-compose.yml`.

**c) Unauthenticated requests are refused with the new wording:**

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://<your-domain>/api/plant-output
curl -s https://<your-domain>/api/auth/me
```

Expected: `401`, and `{"detail":"Please sign in to continue."}` — **not**
`Not authenticated.` If you still see `Not authenticated.`, the old backend is
still running.

**d) A forged cookie is rejected:**

```bash
curl -s -o /dev/null -w '%{http_code}\n' \
  -H 'Cookie: mines_session=not-a-real-token' \
  https://<your-domain>/api/auth/me
```

Expected: `401`.

---

## Step 4 — Functional checks in the browser

| # | Check | Expected |
|---|---|---|
| 1 | Sign in normally | Works; lands on Executive Summary |
| 2 | Stay active for 25+ minutes, clicking around | **Still signed in.** This is a fix — the cookie previously expired a fixed 20 min after login regardless of activity |
| 3 | Go idle 20+ minutes, then click | Login screen: *"Session timed out. You were inactive for 20 minutes…"* |
| 4 | Sign in as the same employee in **a different browser** (or incognito) | The first browser is signed out: *"Signed in elsewhere…"* within ~15 seconds |
| 5 | Open a **second tab** in the same browser | Both tabs keep working — this is correct, see note below |
| 6 | Weighbridge → Report from SAP | Page loads; last column reads **Transaction ID** |
| 7 | Executive Summary | Total Despatch block above the two destination blocks; Plant Output Quality Trend chart at the bottom |

**On check 5:** two tabs of one browser share a single cookie, so they are one
session, not two. The one-session rule is about credentials being used in two
places, not about tabs — someone opening three tabs to compare dashboards is
doing normal work. To test the rule properly, use check 4.

**Confirming the rule is live**, directly on Postgres — no employee should have
more than one active row:

```sql
SELECT emp_id, count(*)
  FROM mines_user_session
 WHERE is_active AND app_source = 'MINES'
 GROUP BY emp_id HAVING count(*) > 1;
```

Expected: zero rows. Before this change, one employee had three.

---

## Rollback

No migrations were run, so rollback is just the previous image:

```bash
git checkout <previous-branch-or-tag>
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

`JWT_SECRET` can stay in `.env` — older code ignores it. Rolling back signs
everyone out once more, for the same cookie-format reason.

---

## Useful to know

**Rotating `JWT_SECRET` signs everyone out instantly.** Change it, restart the
backend, and every outstanding cookie dies. That is the fastest lever available
if a session is ever suspected compromised — worth adding to the runbook.

**What was tested.** 87 automated checks pass: 31 on the token itself (including
`alg=none`, a foreign signing key, an edited payload, a wrong issuer and a bare
session ID — all refused), 9 through the running app over HTTP, 23 on the
one-session rule, 12 on the wording, and 21 validating the new chart's figures
against SAP. The three live-Postgres checks for the session table passed on
2026-11-02 (`end_reason` is `varchar(40)`, wide enough — no DDL needed).

**What was not tested.** Nothing was visually verified in a running browser —
the dev server here serves a pre-built bundle, so checks 1–7 above are genuinely
the first run. And the one-session rule has never executed against production
traffic, because none of this has been deployed before now.

**Not addressed by this release.** Intranet passwords in the shared
`intranet_user_login` table are unsalted SHA-1, and 854 of 1,012 accounts have
not changed in over a year. That is a larger exposure than anything here, but it
is not this application's table — it needs whoever owns intranet credentials.

---

## If something goes wrong

Collect this before changing anything:

```bash
docker compose logs --tail=100 backend > /tmp/backend.log
docker compose ps
grep -c '^JWT_SECRET=' .env
```

The most likely failure is the backend exiting on startup, and the cause is
almost always `JWT_SECRET` not reaching the container — wrong `.env` location,
or the container not recreated after editing it.
