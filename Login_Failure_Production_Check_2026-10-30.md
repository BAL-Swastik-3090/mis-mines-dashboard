# Mines Dashboard — `AUDITOR5` cannot sign in on production

**Reported** 30 Oct 2026. `AUDITOR5` is refused on the mines dashboard with
*"Invalid Employee ID or Password"*. The same ID and password sign in to the
other intranet applications without trouble, and other users are not affected
on the mines dashboard.

**Investigated** 30 Oct 2026 against `80.9.2.78` / `balcorpdb`. Nothing was
changed. Everything below is read-only.

**Conclusion** — the evidence points to the production mines dashboard reading
a **different database** from the one every other intranet application uses.
One command settles it.

---

## Why that is the conclusion

### 1. The account and the password are both fine

| Checked | Result |
| --- | --- |
| The row | `AUDITOR5` present, `STATUS = 'A'`, 40-character SHA1 stored |
| Access | `viewer` role, granted 12 Sep by 3101 |
| HR record | Chandrakant Goswami, department `EXTERNAL` |
| Last changed | `UPDATE_DATE` 2026-09-16 — the password has **not** been changed recently |
| The credentials themselves | Worked three times on 30 Oct — INTRANET 11:31, IMOS 15:23, and the mines dashboard run from a developer's laptop 15:24 |
| A stale browser password | Ruled out — it also fails in an incognito window |
| The code | `LOGIN_TBL` and the `_sha1` hashing have never been modified (git history) |
| The frontend | Posts the password verbatim; it trims the employee ID only |
| The error text | Genuine — the login screen prints the server's own `detail`, it is not a catch-all |

A **401** means `authenticate()` found no matching row. Had MySQL been
unreachable the request would have failed with a **500** instead.

### 2. In the database we can read, the production dashboard has signed nobody in for two days

Sign-ins recorded in `digital_apps_user_sessions` for `app_source = 'MINES'`:

| Date | from a PC on the network | from `127.0.0.1` (a developer's laptop) |
| --- | --- | --- |
| 26 Oct | 32 | 12 |
| 27 Oct | 46 | 6 |
| 28 Oct | **47** | 6 |
| 29 Oct | **0** | 5 |
| 30 Oct | **0** | 5 |

The last network sign-in began **28 Oct 16:42:53** and went idle at **17:30:07**.

This is not a recording artefact: `_client_ip()` reads `X-Forwarded-For`, so a
real client address would be logged behind nginx, and the docker gateway
`10.230.1.1` would appear if that header were missing. Only loopback appears.

**And nobody can be coasting on an older session** — `IDLE_MINUTES = 30`, so
every session expires after half an hour of inactivity. Over two days, every
user would have had to sign in again.

### 3. Those two facts can only both be true one way

Other users *are* signing in to the mines dashboard. The database we can read
shows *no* mines-dashboard sign-ins at all. Both statements hold only if
**production is writing its sessions somewhere else** — that is, the
`mines_backend` container is not pointed at `80.9.2.78` / `balcorpdb`.

That single difference also explains the part that looked strangest:

- In **that other database**, `AUDITOR5`'s stored password is an older one, so he
  is refused — on the mines dashboard only.
- Every other user's password is the same in both databases, so nobody else
  notices anything.
- IMOS and INTRANET read the database we *can* see, where his current password is
  correct — which is why the same ID and password work there.

It is worth adding that `AUDITOR5`'s password hash is unique among the seven
auditor logins: the other six all share one password, his is his own. An account
whose password was set individually is exactly the one that falls out of step
when two copies of the login table drift apart.

---

## What to run on the production host

Four commands. All read-only.

### 1. Which database is the container pointed at — the decisive one

```bash
docker exec mines_backend env | grep -E "^DB_(HOST|PORT|NAME|USER)="
```

**Expected if everything is correct:**

```
DB_HOST=80.9.2.78
DB_PORT=3306
DB_NAME=balcorpdb
```

**If `DB_HOST` or `DB_NAME` is anything else, that is the cause** and no further
diagnosis is needed.

> The password is deliberately left out of that `grep`. Please do not run it
> without the filter, and do not paste any password into a chat or a ticket.

### 2. What that database actually holds

```bash
docker exec mines_backend python -c "import os;from sqlalchemy import create_engine,text;e=create_engine(f\"mysql+mysqlconnector://{os.environ['DB_USER']}:{os.environ['DB_PASSWORD']}@{os.environ['DB_HOST']}:{os.environ.get('DB_PORT','3306')}/{os.environ['DB_NAME']}\");c=e.connect();print('database :',c.execute(text('SELECT DATABASE(),@@hostname')).fetchone());print('logins   :',c.execute(text('SELECT count(*) FROM intranet_user_login')).scalar());print('auditor5 :',c.execute(text(\"SELECT EMPID,STATUS,UPDATE_DATE FROM intranet_user_login WHERE EMPID='AUDITOR5'\")).fetchone())"
```

**Expected if it is on the right database:**

```
database : ('balcorpdb', 'WIN-1G77JJA338G')
logins   : 897
auditor5 : ('AUDITOR5', 'A', datetime.date(2026, 9, 16))
```

A different hostname, a row count away from 897, or an `UPDATE_DATE` other than
**2026-09-16** all point to a second, drifted copy of the login table.

### 3. When was the container last rebuilt or restarted

```bash
docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Image}}\t{{.CreatedAt}}"
```

If `mines_backend`'s uptime begins on or near **28 October**, that dates the
change precisely.

### 4. What the backend says during a failed attempt

```bash
docker logs --since 3h mines_backend | tail -80
```

Best run while somebody attempts the sign-in.

---

## How to read the results

| What you see | What it means | What to do |
| --- | --- | --- |
| `DB_HOST` / `DB_NAME` differ from above | Production is on another database — the cause | Correct `.env` on the server, then `docker compose up -d --force-recreate backend` |
| Env correct, but `@@hostname` or the row count differ | Right settings, wrong server behind them | Check DNS / the host entry for `80.9.2.78` |
| `auditor5` shows an `UPDATE_DATE` other than 2026-09-16 | A second, stale copy of the login table | Reconcile the two, or point production at the live one |
| Everything matches and he still cannot sign in | The database is not the cause | Send the image ID and created date from step 3, plus the logs from step 4 |
| `1040 Too many connections` in the log | A known recurring problem on this shared MySQL, unrelated to the account | A restart clears it; it will recur |

---

## Please send back

1. The output of steps 1, 2 and 3 — **with the password excluded**.
2. The last 80 log lines from step 4, captured around a failed sign-in.
3. Which branch or image was deployed on 28 October, if that is known.

---

## One separate point, worth acting on regardless

`AUDITOR5` was used from **three different addresses on 30 October alone** —
192.168.16.236, 192.168.16.193, and a developer laptop. If more than one person
shares that login, the session log attributes everything to a single name and
there is no way to tell who looked at what. Separate accounts would fix that.
