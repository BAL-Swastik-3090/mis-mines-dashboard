from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from contextlib import asynccontextmanager
import asyncio
import logging
import sys
from datetime import datetime, time, timedelta, date

from app.config import get_settings
from app.database import test_connection, idle_connection_reaper, engine, pool_status

settings = get_settings()

# ── THE LOG MUST NOT CARE WHAT THE CONSOLE'S CODE PAGE IS ──────────────────
# Several log lines carry a tick or a warning sign. On a Windows console
# running cp1252 -- which is every developer machine here -- writing one
# raises UnicodeEncodeError inside the logging handler, and the first thing
# any run printed was a traceback for "Database connected" having succeeded.
#
# It is noise, but noise at start-up is expensive: it sat in the log for
# days being dismissed as cosmetic, and while it was there nobody read the
# start-up lines closely enough to notice a reload that had announced
# itself and never finished. Make the stream UTF-8 and the question does
# not arise. errors="replace" so an exotic character still never costs a
# log line. In the container stdout is already UTF-8 and this changes
# nothing.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError, OSError):
        pass

# ── THE SERVICE'S OWN LOG HAS TO REACH THE CONTAINER LOG ───────────────────
# There was no logging configuration at all, so the root logger kept its
# default of WARNING with no handler and every logger.info in this application
# was discarded. "Database connected", the sync results, the clock check below
# -- none of it ever appeared in `docker compose logs`, which is where anybody
# diagnosing a problem at 7am is going to look. Only gunicorn's own output was
# visible, which is why the service looked quiet rather than silent.
#
# Configured on this logger alone rather than through basicConfig, so gunicorn
# and uvicorn keep their own handlers and nothing is logged twice.
logger = logging.getLogger("mines_dashboard")
if not logger.handlers:
    _h = logging.StreamHandler(sys.stdout)
    _h.setFormatter(logging.Formatter(
        "[%(asctime)s %(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S%z"))
    logger.addHandler(_h)
    logger.setLevel(logging.INFO)
    logger.propagate = False


async def _daily_insights_digest():
    """
    Enhancement #6: Pre-generate AI Insights at 07:00 AM daily so the GM's
    8 AM review sees an instant result instead of a 25-second LLM wait.
    """
    from app.database import SessionLocal
    from app.minehub_db import SessionLocal as MinehubSession
    from app.services.insights import generate_insights

    while True:
        now  = datetime.now()
        next_7am = datetime.combine(
            now.date() if now.hour < 7 else (now + timedelta(days=1)).date(),
            time(7, 0),
        )
        wait_secs = (next_7am - now).total_seconds()
        logger.info(f"Insights digest scheduler: next run at {next_7am.strftime('%Y-%m-%d 07:00')}")
        await asyncio.sleep(wait_secs)

        try:
            today = date.today()
            # Context manager rather than try/finally: the previous form assigned
            # db inside the try, so a failure in SessionLocal() left db undefined
            # and the cleanup raised NameError instead of releasing anything.
            # Two sessions since 3 December 2026: most of the prompt is built
            # from the shared MySQL, the excavator sensor count from minehub.
            # Both in the same `with`, so neither leaks if the other raises.
            from app.services.job_lock import exclusive
            # Both API workers wake at 07:00; one makes the model call.
            with exclusive("insights_digest") as mine, \
                    SessionLocal() as db, MinehubSession() as mh:
                if not mine:
                    logger.info("7AM digest: the other worker is generating it")
                    continue
                result = await generate_insights(
                    db, mh,
                    today.replace(day=1),
                    today,
                    use_cache=False,  # always regenerate at 7 AM
                )
            logger.info(f"✅ 7AM digest generated for {today} (model: {result.model_used})")
        except Exception as exc:
            logger.error(f"❌ 7AM digest failed: {exc}")


async def _weekly_compliance_digest():
    """Put the mine's paper position in the bell every Monday at 07:00.

    Its own loop rather than a branch inside the 07:00 insights digest, which
    sits on a 25-second LLM call that can and does fail. Folding this into it
    would mean a bad week for the model is also a week nobody hears that
    eleven machines are grounded. They share the hour, not the failure.

    Monday because the week's first shift is when somebody can still do
    something about a paper that went out over the weekend.
    """
    from app.minehub_db import SessionLocal as MinehubSession
    from app.services import compliance_digest

    while True:
        now = datetime.now()
        # The next Monday 07:00 that has not already passed.
        days_ahead = (0 - now.weekday()) % 7
        nxt = datetime.combine((now + timedelta(days=days_ahead)).date(), time(7, 5))
        if nxt <= now:
            nxt = datetime.combine((now + timedelta(days=days_ahead + 7)).date(),
                                   time(7, 5))
        logger.info(f"Compliance digest: next run at {nxt:%Y-%m-%d %H:%M} (Monday)")
        await asyncio.sleep((nxt - now).total_seconds())

        try:
            if MinehubSession is None:
                logger.error("Compliance digest skipped: no minehub connection.")
                continue
            from app.services.job_lock import exclusive
            with exclusive("compliance_digest") as mine:
                if not mine:
                    continue
                with MinehubSession() as mh:
                    d = compliance_digest.build(mh)
                    key = compliance_digest.raise_episode(mh, d)
                    mh.commit()
            if key:
                logger.info(f"Compliance digest raised as {key}: {d.title()}")
            else:
                logger.info("Compliance digest: nothing worth a bell this week.")
        except Exception as exc:
            logger.error(f"Compliance digest failed: {exc}")


async def _market_collector():
    """Fetch prices and news on each source's own schedule.

    Every hour it asks which sources are due and runs those; the cadence
    belongs to the source row, so changing how often IBM is checked is an
    UPDATE rather than a release. A failing source is recorded against itself
    and never stops the others — government sites go down, and three working
    collectors are better than none.

    The first pass waits two minutes so startup is not competing with it.
    """
    from app.minehub_db import SessionLocal as MineHubSession
    from app.services import market as market_svc
    await asyncio.sleep(120)
    while True:
        try:
            from app.services.job_lock import exclusive
            if MineHubSession is not None:
                with exclusive("market_collector") as mine:
                    if mine:
                        db = MineHubSession()
                        try:
                            ran = market_svc.run_all(db)
                            if ran:
                                ok = sum(1 for r in ran if r.get("ok"))
                                logger.info("market collectors: %d of %d answered", ok, len(ran))
                        finally:
                            db.close()
        except Exception as exc:
            logger.warning("market collector pass failed: %s", exc)
        await asyncio.sleep(3600)


async def _flush_activity():
    """Push the activity noted by requests into the session table.

    Runs for the life of the process. Every pass is wrapped, because a
    background task that dies takes the idle timeout with it: sessions would
    stop being marked active and everybody would be signed out on the hour.

    The write itself runs in a worker thread — it is a blocking database call
    and may sit on a lock for a few seconds, which on the event loop would
    block every request in this process for exactly as long.
    """
    from app.database import SessionLocal
    from app.services import auth as auth_svc

    while True:
        await asyncio.sleep(auth_svc.FLUSH_SECONDS)
        try:
            # No MySQL session: flush_touches opens the Postgres one the
            # session table actually lives in.
            def go() -> int:
                # Retire what the idle rule has already expired, in the same
                # pass. Without it is_active only ever means "never signed
                # out", and anything that reads the flag -- the Usage page
                # did -- reports stale sessions as people who are here now.
                auth_svc.end_idle_sessions()
                return auth_svc.flush_touches()
            n = await run_in_threadpool(go)
            if n:
                logger.debug("activity flushed for %d sessions", n)
        except asyncio.CancelledError:
            raise
        except Exception:                               # noqa: BLE001
            logger.warning("activity flush pass failed", exc_info=True)


async def _usage_mirror():
    """Keep the usage screen's copy of the sign-in log current.

    The screen reads usage_session and usage_page_view in minehub, which are
    indexed on (app_source, date) because that is the shape of every question
    it asks. This fills them from mines_user_session and mines_page_view --
    the tables auth.py writes on every sign-in and every page opened.

    IT NO LONGER TOUCHES MySQL. The mirror was built because the screen used
    to read the shared company log in balcorpdb, scanning everybody's rows to
    find ours. Sign-in moved to Postgres and that log stopped carrying us --
    the last MINES row it took was 23 November 2026 -- so the two MySQL reads
    were removed on 28 November. Both tables are now in one database, which
    is why no MySQL session is opened here any more.

    Every pass is wrapped. A mirror that stops is a screen quietly showing
    last week, so a failed pass is logged loudly and the next one still runs;
    the screen reads how old the copy is and says so.

    The work is blocking database I/O, so it runs in a worker thread rather
    than on the event loop.
    """
    from app.minehub_db import SessionLocal as MineHubSession
    from app.services import usage_sync

    await asyncio.sleep(20)     # let startup finish first
    while True:
        try:
            def go() -> dict:
                from app.services.job_lock import exclusive
                if MineHubSession is None:
                    return {"errors": ["minehub is not configured"]}
                # One worker per pass. Two copying at once queued on each
                # other's row locks -- inserts seen waiting up to 299 s.
                with exclusive("usage_mirror") as mine:
                    if not mine:
                        return {}
                    with MineHubSession() as pg:
                        return usage_sync.run_once(pg)
            out = await run_in_threadpool(go)
            if out.get("errors"):
                logger.warning("usage mirror: %s", "; ".join(out["errors"]))
            elif out.get("sessions") or out.get("page_views"):
                logger.debug("usage mirror: %d sessions, %d page views",
                             out["sessions"], out["page_views"])
        except asyncio.CancelledError:
            raise
        except Exception:                               # noqa: BLE001
            logger.warning("usage mirror pass failed", exc_info=True)
        await asyncio.sleep(usage_sync.SYNC_SECONDS)


async def _fuel_mirror():
    """Keep our copy of the SAP fuel rows current.

    The fuel screen read scm_zmm_stock_mb5b directly: 4,130,084 rows of every
    material at every plant, of which 2,068 are fuel at ours. Its index does
    not carry matgroup, so a thirty-day window read 635,937 rows to find a few
    dozen, and the screen took eight and a half seconds.

    The rows are mirrored into minehub instead, where they are indexed for the
    four questions this screen asks. SAP posts one snapshot a day, so a pass
    every fifteen minutes is about how soon a new day appears rather than how
    fresh any figure is.
    """
    from app.database import SessionLocal
    from app.minehub_db import SessionLocal as MineHubSession
    from app.services import fuel_sync

    await asyncio.sleep(40)     # after the usage mirror, not against it
    while True:
        try:
            def go() -> dict:
                from app.services.job_lock import exclusive
                if MineHubSession is None:
                    return {"errors": ["minehub is not configured"]}
                with exclusive("fuel_mirror") as mine:
                    if not mine:
                        return {}
                    with SessionLocal() as db, MineHubSession() as pg:
                        return fuel_sync.run_once(db, pg)
            out = await run_in_threadpool(go)
            if out.get("errors"):
                logger.warning("fuel mirror: %s", "; ".join(out["errors"]))
            elif out.get("stock") or out.get("orders"):
                logger.debug("fuel mirror: %d stock rows, %d order lines",
                             out["stock"], out["orders"])
        except asyncio.CancelledError:
            raise
        except Exception:                               # noqa: BLE001
            logger.warning("fuel mirror pass failed", exc_info=True)
        await asyncio.sleep(fuel_sync.SYNC_SECONDS)


async def _punch_copy():
    """Keep our copy of the gate readers' punches current (migration 215).

    The Activity tab read the readers' SQL Server live and took 10-25 s a load,
    because the column that decides a punch's day is not in their index. The
    copy is indexed here; see app/services/punch_sync.py for how it is kept
    exact. Both API workers run this loop; an advisory lock lets one copy at a
    time and the other skip its turn.
    """
    from app.services import punch_sync

    await asyncio.sleep(55)     # after the fuel mirror, not against it
    while True:
        try:
            out = await run_in_threadpool(punch_sync.run_once)
            if out.get("error"):
                logger.warning("punch copy: %s", out["error"])
            elif out.get("backfilled") or out.get("added") or out.get("removed"):
                logger.info("punch copy: %s", out)
        except asyncio.CancelledError:
            raise
        except Exception:                               # noqa: BLE001
            logger.warning("punch copy pass failed", exc_info=True)
        await asyncio.sleep(punch_sync.SYNC_SECONDS)


async def _sap_copy():
    """Keep the indexed copy of SAP quality and despatch level with the feed.

    Migration 225 and app/services/sap_copy.py. SAP reads use the copy only
    while this keeps it fresh; if this loop stops, they go back to the feed by
    themselves within FRESH_MINUTES. One worker at a time (job_lock).
    """
    from app.services import sap_copy

    await asyncio.sleep(85)     # clear of the usage, fuel and punch passes
    while True:
        try:
            out = await run_in_threadpool(sap_copy.run_once)
            if out and out.get("error"):
                logger.warning("sap copy: %s", out["error"])
            elif out and any(v.get("added") or v.get("removed")
                             for v in out["changed"].values()):
                logger.info("sap copy: %s", out)
        except asyncio.CancelledError:
            raise
        except Exception:                               # noqa: BLE001
            logger.warning("sap copy pass failed", exc_info=True)
        await asyncio.sleep(sap_copy.SYNC_SECONDS)


# How far apart the two clocks may be before it is worth saying something.
# Hosts drift by seconds against NTP; this is looking for whole hours.
CLOCK_TOLERANCE = timedelta(minutes=5)


def _check_clock_against_database() -> None:
    """Confirm this process agrees with the database about what time it is.

    THE CLOCK IS SET IN THE IMAGE, not here. backend/Dockerfile sets
    TZ=Asia/Kolkata with tzdata installed, and docker-compose.yml states it
    again so it can be overridden per host. That is the ordinary way to give a
    container a timezone, and it is right from PID 1 -- no window during which
    the process is on one clock and its data on another.

    This function exists because that setting is one forgotten line away from
    being absent on a new host, and the failure is silent: nothing errors, the
    figures are simply wrong by the offset. It happened. The production
    container ran UTC against databases at +05:30, so every open breakdown was
    cut short by five and a half hours, date.today() returned yesterday until
    05:30, and the 07:00 digest fired at 12:30.

    So the agreement is verified against the database on every start and said
    out loud either way. If they disagree the process clock is corrected rather
    than left wrong -- a dashboard quietly reporting the wrong day is worse
    than one that fixes itself and complains -- but that path is a fallback,
    and the log says plainly that the image is misconfigured.

    Correctness-critical code does not rely on any of this: services/breakdown.py
    takes its "now" from the database directly, because that is the clock the
    timestamps are on.
    """
    import os
    import time as _time

    from sqlalchemy import text
    from app.database import SessionLocal

    try:
        with SessionLocal() as db:
            db_now = db.execute(text("SELECT NOW()")).scalar()
        if db_now is None:
            logger.warning("Clock: database returned no time; skipping the check")
            return

        drift = datetime.now() - db_now
        if abs(drift) <= CLOCK_TOLERANCE:
            logger.info("Clock agrees with the database (%s, off by %+ds)",
                        _time.tzname[0], int(drift.total_seconds()))
            return

        logger.error(
            "CLOCK MISMATCH: this process says %s, the database says %s "
            "(%+.1f hours). TZ is %s. The image should set TZ=Asia/Kolkata "
            "-- see backend/Dockerfile. Correcting this process now.",
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            db_now.strftime("%Y-%m-%d %H:%M:%S"),
            drift.total_seconds() / 3600.0,
            os.environ.get("TZ", "(unset)"))

        if not hasattr(_time, "tzset"):
            logger.error("Clock: cannot correct on this platform (no tzset)")
            return

        with SessionLocal() as db:
            offset = db.execute(
                text("SELECT TIMEDIFF(NOW(), UTC_TIMESTAMP())")).scalar()
        minutes = int(offset.total_seconds() // 60)
        # POSIX writes the offset as what you ADD to local time to reach UTC,
        # so +05:30 is "-5:30". The abbreviation must be at least three
        # characters or glibc ignores the whole string without a word -- "DB"
        # left the process on UTC and reported nothing at all.
        sign = "-" if minutes >= 0 else "+"
        hh, mm = divmod(abs(minutes), 60)
        os.environ["TZ"] = f"DBT{sign}{hh}:{mm:02d}"
        _time.tzset()

        with SessionLocal() as db:
            db_now = db.execute(text("SELECT NOW()")).scalar()
        drift = datetime.now() - db_now
        if abs(drift) <= CLOCK_TOLERANCE:
            logger.warning("Clock corrected to %s; now agrees with the database",
                           os.environ["TZ"])
        else:
            logger.error("Clock still %+.1f hours out after correction",
                         drift.total_seconds() / 3600.0)
    except Exception as exc:                                   # noqa: BLE001
        # A dashboard that starts on an unverified clock beats one that does
        # not start.
        logger.warning("Clock: could not check against the database (%s)", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # ── Startup — retry up to 5 times for transient errors (e.g. too many connections) ──
    db_status = {"status": "error"}
    # (the clock is aligned once the connection below is known to work --
    #  it needs the database to ask, so it cannot come before the retry loop)
    for attempt in range(1, 6):
        db_status = test_connection()
        if db_status["status"] == "connected":
            logger.info(f"✅ Database connected: {db_status['db']} @ {db_status['host']}")
            break
        logger.warning(f"⚠️  DB connect attempt {attempt}/5 failed: {db_status.get('detail')} — retrying in 5s")
        await asyncio.sleep(5)
    else:
        logger.critical(f"❌ Database connection failed after 5 attempts — aborting startup")
        sys.exit(1)

    # Before any background task reads a clock: the digest scheduler below
    # computes its next 07:00 from datetime.now(), and on a UTC process that
    # is 12:30 at the mine.
    _check_clock_against_database()

    # Write down who has been active, once a minute, from one place.
    #
    # It used to happen inline on every request and almost never landed: the
    # UPDATE raced ev_sync_digital_apps_crm — every minute, in the shared
    # balcorpdb, same two indexes, opposite order — and lost. A user clicking
    # through five screens over half an hour kept a last_active_at from the
    # minute they signed in, and was turned out at exactly thirty minutes for
    # being idle.
    activity_task = asyncio.create_task(_flush_activity())

    # Start 7AM digest scheduler as a background task
    digest_task = asyncio.create_task(_daily_insights_digest())
    # Separate from the 07:00 insights digest on purpose: that one is a
    # 25-second LLM call, and a bad week for the model should not also be a
    # week nobody hears that machines are grounded.
    compliance_task = asyncio.create_task(_weekly_compliance_digest())
    market_task = asyncio.create_task(_market_collector())
    # Our own copy of the sign-in log, so the usage screen never reads a
    # table twenty-five other applications are writing to.
    usage_task = asyncio.create_task(_usage_mirror())
    # The SAP fuel rows, for the same reason: 2,068 rows we were reading four
    # million to find.
    fuel_task = asyncio.create_task(_fuel_mirror())
    # The gate readers' punches, so Manpower > Activity reads its own copy
    # instead of waiting 10-25 s on the readers' database.
    punch_task = asyncio.create_task(_punch_copy())
    sap_copy_task = asyncio.create_task(_sap_copy())
    # Release pooled connections when the app goes quiet. The MySQL instance is
    # shared and has been refusing connections, so holding idle ones costs
    # somebody else their connection.
    reaper_task = asyncio.create_task(idle_connection_reaper())

    yield

    # ── Shutdown ─────────────────────────────────────────────
    activity_task.cancel()
    digest_task.cancel()
    compliance_task.cancel()
    market_task.cancel()
    usage_task.cancel()
    fuel_task.cancel()
    punch_task.cancel()
    sap_copy_task.cancel()
    reaper_task.cancel()
    # Close every pooled connection rather than leaving the server to time them
    # out eight hours later.
    engine.dispose()
    logger.info("Shutting down Mines Dashboard API — connection pool disposed")


app = FastAPI(
    title="Kaliapani Mines — Operational Dashboard API",
    description="Backend API for Balasore Alloys Limited — Kaliapani Chromite Mines Dashboard",
    version="1.0.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)

# ── Middleware ────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=1000)


# ── Authentication gate ───────────────────────────────────────
# Every /api route requires a valid intranet session except the handshake itself,
# the health probe and the API docs. This is the only thing standing between the
# data and anyone who can reach the host, so it is enforced here rather than per
# router — a new router is protected the moment it is added.
_AUTH_EXEMPT = ("/api/auth/", "/api/health", "/api/docs", "/api/redoc", "/api/openapi.json",
                # The weighbridge agent is a program on the weighbridge PC, not a
                # person, and carries a token instead of a session. Only this one
                # path is open: the rest of /api/weighbridge is for signed-in
                # people and stays behind the middleware. The handler authenticates
                # the token itself and can do nothing but add readings to the one
                # bridge that token names.
                "/api/weighbridge/readings",
                # A HOTO tablet is the same case. It carries a device token, not a
                # session: the session JWT idles out in twenty minutes and the
                # platform allows one per employee, so two tablets enrolled against
                # one person would evict each other mid-shift. Every handler under
                # this prefix authenticates the device token itself, and the prefix
                # carries only what a device does -- pull masters, file handovers,
                # upload photos. The register, the board, the defect queue and the
                # template editor are NOT here and stay behind the session check,
                # so a stolen tablet token cannot read the operator register or
                # change a checklist.
                "/api/hoto/device/")

# The permission a path prefix requires. Permissions rather than role names, so
# a new role created in the UI can be given exactly these without any code
# change — which is the whole point of roles being data.
#
# Page access is separate and data-driven: a page maps to a dashboard.* code,
# resolved through PREFIX_PAGE in services/auth.py.
# A rule may list more than one code, and any of them opens the path.
#
# Usage is why. It was gated on access.users.view, which is the Access Control
# screen — so the only way to let a department head read the usage figures was
# to hand them the user list and the role grid. It has its own permission now,
# and the old one is still accepted so nobody who could read it this morning
# finds it gone this afternoon.
_PERMISSION_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("/api/access",  ("access.users.view",)),  # finer checks are inside the router
    # Who used what, and what they changed. Names individuals, so it is its own
    # permission rather than a corner of somebody else's.
    ("/api/usage",   ("usage.view", "access.users.view")),
    ("/api/roles",   ("access.users.manage",)),
    # Data Health matched NO rule here and no page in page_for_path, so any
    # signed-in person could read it whether or not the rail offered it. It is
    # Management's screen now (migration 210); the rail entry is the
    # convenience and this line is the enforcement.
    ("/api/data-health", ("platform.datahealth.view",)),
    ("/api/minehub", ("platform.registry.view",)),
    # The three plans the mine files. Reading needs plan.view; which of
    # the two departments may WRITE which plan is checked inside the
    # router, because PPIC files despatch and COB while Geology files
    # excavation and neither should reach the other by accident.
    ("/api/plan-entry", ("plan.view",)),

    # The competency dimensions and handover checks. Reading them is reading
    # the platform's vocabulary, which migration 038 established every register
    # needs — an operator registrar cannot assess anybody without it. Changing
    # them is gated per kind inside the router.
    ("/api/checklists", ("platform.registry.view",)),
    # The attendance register reads the gate readers and joins them to the
    # manpower register, so it needs what the manpower register needs. Nothing
    # here writes anything.
    # Reading the attendance register needs what the manpower register needs.
    # Raising and approving corrections are checked per action inside the
    # router, because they are held by different people on purpose.
    ("/api/attendance", ("platform.operators.view",)),
    # Operator profiles hold dates of birth, medical expiry and photographs, so
    # the view permission is deliberately not part of a dashboard role.
    ("/api/operators", ("platform.operators.view",)),
    # The shift board shows who is on which machine, so it sits behind its own
    # permission rather than inside a dashboard role.
    ("/api/ops", ("ops.shift.view",)),
    # The roster says where people will be on days they have not worked yet, so
    # it sits behind its own permission rather than the shift board's.
    ("/api/workforce", ("ops.roster.view",)),
    # Capacity reads the roster's machines and faces, and says what the fleet
    # can move. Same audience as the roster, so the same permission.
    ("/api/productivity", ("ops.roster.view",)),
    # Notes are readable by anybody who can open the platform at all — writing
    # is what carries a permission, checked inside the router.

    # ── THE DAILY ENTRY FORMS ──────────────────────────────────────────────
    # Each form's own pair, from migration 137. These are the outer door that
    # PREFIX_PAGE used to be: seven of these paths were gated on dashboard.mis
    # and two on nothing at all, so a person granted one entry role — and
    # nothing else, which is the whole point of those roles — was refused
    # before the router that checks their permission ever ran.
    #
    # Listed here rather than as pages because a page resolves to exactly ONE
    # code and a form needs either of its two: somebody who may only read a
    # form still has to be able to open it. The routers check the same codes
    # again per route, and that is where the view/edit distinction is made —
    # this rule only asks whether the person has any business on the path.
    ("/api/prev-day-actual", ("prevday.view", "prevday.edit",
                              # ...and the MIS dashboard, which draws the
                              # Plan vs Actual variance from this endpoint.
                              # See the note in routers/prev_day_actual.py.
                              "dashboard.mis")),
    ("/api/stock-entry", ("stock.view", "stock.edit")),
    ("/api/resource-reserve", ("reserve.view", "reserve.edit",
                               # ...and the MIS dashboard, for the remaining
                               # reserve on the Executive Summary. The router
                               # allows it on the position read only.
                               "dashboard.mis")),
    # romstack.* is here because the ROM STACK form reads and extends this
    # router's location list -- the two forms share one. The door opens for a
    # stack editor; /rom-entry/day still refuses them, because the lock is in
    # the router. See the note on STACK_VIEW in routers/rom_entry.py.
    ("/api/rom-entry", ("rom.view", "rom.edit", "rom.block.edit",
                        "romstack.view", "romstack.edit")),
    ("/api/rom-stack", ("romstack.view", "romstack.edit")),
    # The contribution rate. Its own pair rather than a dashboard's, because
    # what it sets is commercial: NSR, variable cost and the ferro-chrome
    # grade every rupee figure on AMIRA is calculated through. dashboard.amira
    # is deliberately NOT here -- reading what the loss was worth is a
    # different right from deciding what it is worth.
    ("/api/fecr-rates", ("fecrrate.view", "fecrrate.edit")),
    ("/api/desilting-plan", ("desilting.view", "desilting.edit")),
    ("/api/equipment-plan", ("oeemaster.view", "oeemaster.edit")),
    ("/api/shifting", ("shifting.view", "shifting.edit")),
    ("/api/dewatering-entry", ("dewatering.view", "dewatering.edit")),
    ("/api/hourly-production", ("hourly.view", "hourly.edit", "hourly.manage")),
    ("/api/daily-shift-report", ("dsr.view", "dsr.edit", "dsr.manage")),
    # Six Sigma Analysis: its own permission (migration 150), not dashboard.mis.
    ("/api/six-sigma", ("dashboard.sixsigma",)),
    # Hourly Production MIS: its own permission (migration 151) -- the KAM
    # scorecard rates named people, so not everyone who types the sheet.
    ("/api/hourly-mis", ("dashboard.hourly",)),

    # The day-wise SAP figures the Est Actual form compares against. The MIS
    # dashboard's own right comes first and is unchanged; the two entry codes
    # are what let somebody who files that one form see what they are filing
    # against. Nothing else under /api/production or /api/despatch moves --
    # both keep their dashboard.mis page gate. See the note in
    # services/auth.py, which must keep these two prefixes above the broader
    # ones for this rule to be reached at all.
    ("/api/production/daywise", ("dashboard.mis", "prevday.view", "prevday.edit")),
    ("/api/despatch/daywise", ("dashboard.mis", "prevday.view", "prevday.edit")),
)

# A page is reachable with the matching dashboard permission.
_PAGE_PERMISSION = {
    "mis": "dashboard.mis",
    # AMIRA used to answer to dashboard.mis, which meant all 38 people who can
    # read the MIS dashboard could also read the chromium balance. It has its
    # own permission now (migration 082) so the two audiences can differ.
    "amira": "dashboard.amira",
    "oee": "dashboard.oee",
    "intelligence": "dashboard.intelligence",
    "fuel-management": "dashboard.fuel",
    "ev-tracking": "dashboard.ev",
}
# The session-touch throttle now lives in services/auth.py (touch_due), keyed on
# when we last wrote rather than on the cached row's last_active_at — which is
# frozen at the moment it was cached and would make the throttle fire every time.


def _check_auth(sid: str | None, path: str) -> tuple[dict | None, str | None, set | None]:
    """Session + permission check. Returns (session, denial_reason).

    Both databases are remote — MySQL about 100ms away, Postgres about 50ms —
    so the cost here is dominated by round trips, not by work. The common case
    is therefore answered entirely from cache with no connection opened at all.
    Before that, every API call re-asked a question whose answer cannot change
    between two requests made milliseconds apart, and one dashboard page firing
    fifteen calls paid for it fifteen times.
    """
    from app.database import SessionLocal
    from app.services import access as access_svc
    from app.services import auth as auth_svc

    s = auth_svc.peek_session(sid)
    perms = access_svc.peek_permissions(s["emp_id"]) if s else None

    if s is None or perms is None:
        # Cold: ask the database, and cache the answers for the next caller.
        #
        # NO MySQL SESSION IS OPENED HERE ANY MORE. This runs on every single
        # api request, and it used to check out a MySQL connection to pass to
        # functions that now read Postgres and ignore it -- a connection from
        # a pool of eight, taken on every request, for nothing.
        s = auth_svc.get_session(None, sid)
        if not s:
            return None, None, None
        perms = access_svc.permissions_for(None, s["emp_id"])
        if auth_svc.touch_due(sid):
            auth_svc.touch(None, sid)
    elif auth_svc.touch_due(sid):
        # Warm, but the activity timestamp is stale enough to be worth a write.
        # Without this an active user would idle out while still working.
        auth_svc.touch(None, sid)

    # Invite-only, checked on every request rather than only at login, so
    # revoking someone takes effect at once instead of when their session
    # eventually expires. No permissions at all means no access.
    if not perms:
        return s, "revoked", perms

    need = next((codes for pre, codes in _PERMISSION_RULES
                 if path.startswith(pre)), None)
    # Any one of them is enough. A path that can be reached two legitimate ways
    # should not need the person to hold both.
    if need and not (set(need) & perms):
        return s, need[0], perms

    # Page access, enforced on the API prefix behind each page — hiding the
    # sidebar entry alone would leave the data reachable to anyone who knows
    # the URL.
    page = auth_svc.page_for_path(path)
    if page and _PAGE_PERMISSION.get(page) not in perms:
        return s, f"page:{page}", perms
    return s, None, perms


@app.middleware("http")
async def require_auth(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api") and not any(path.startswith(e) for e in _AUTH_EXEMPT):
        from app.services import jwt_auth
        raw_cookie = request.cookies.get("mines_session")
        # SIGNATURE FIRST, DATABASE SECOND. Verifying the token costs no round
        # trip and throws out anything forged, truncated or expired before a
        # connection is opened. What survives is an id this server signed —
        # which still proves nothing about whether the session is allowed, so
        # the row is checked below exactly as before.
        sid, _tok_status = jwt_auth.read(raw_cookie)
        # The check is blocking DB I/O over the WAN. Run it off the event loop so
        # it cannot stall every other in-flight request behind it.
        session, role_error, perms = await run_in_threadpool(_check_auth, sid, path)
        if not session:
            # WHY it is no longer valid, not just that it is not. One extra
            # query, on a request that has already been refused — and it is
            # the difference between telling somebody they were idle and
            # telling them their ID was used to sign in somewhere else, which
            # is the one thing here worth waking up for.
            # THE SERVER WRITES THE SENTENCE, including the number of minutes.
            # The browser used to compose "timed out after 30 minutes" from a
            # constant of its own, which went stale the moment the policy moved
            # to 20 — and a security control that announces the wrong figure is
            # one nobody can audit from the screen. The extra query runs only
            # on a request that has already been refused.
            from app.services import auth as auth_svc_
            # An expired token still names its session, and only that row can
            # say whether this was an idle timeout or an ID used elsewhere.
            # Signature still verified; expiry waived for the message alone.
            msg_sid = sid or jwt_auth.sid_unverified(raw_cookie)
            detail, code = await run_in_threadpool(auth_svc_.denied_detail, msg_sid)
            body: dict = {"detail": detail}
            if code:
                body["code"] = code
            return JSONResponse(body, status_code=401)
        if role_error:
            if role_error == "revoked":
                detail = ("Your access to the Mines Dashboard has been removed. "
                          "Please contact Mr. Sudip Hajra (PPIC) if this is unexpected.")
            elif role_error.startswith("page:"):
                detail = f"You do not have access to the {role_error[5:]} page."
            else:
                detail = ("You do not have permission for this "
                          f"({role_error}). Ask an Access Manager to add it to your role.")
            # code lets the frontend distinguish "you have been removed" (sign
            # out) from "you cannot open that page" (stay signed in).
            body = {"detail": detail}
            if role_error == "revoked":
                body["code"] = "access_revoked"
            return JSONResponse(body, status_code=403)
        request.state.emp_id = session["emp_id"]
        # Routers that make finer distinctions than a path prefix can read these
        # rather than asking the database a question already answered here.
        request.state.permissions = perms or set()

        # SLIDING EXPIRY. The cookie used to be minted once at login with a
        # fixed max-age and never touched again, so the browser dropped it
        # that many minutes after LOGIN however hard somebody was working —
        # the idle policy was always meant to run from last activity, and the
        # cookie never did. Re-minted past half its life, which an active
        # session always reaches and an idle one never does.
        if jwt_auth.needs_refresh(raw_cookie, auth_minutes()):
            response = await call_next(request)
            _refresh_cookie(response, sid, session["emp_id"])
            return response
    return await call_next(request)


def auth_minutes() -> int:
    from app.services import auth as auth_svc_
    return auth_svc_.IDLE_MINUTES


def _refresh_cookie(response, sid: str, emp_id: str) -> None:
    """Re-set the session cookie with a newly signed token."""
    from app.config import get_settings
    from app.services import auth as auth_svc_
    from app.services import jwt_auth as jwt_
    response.set_cookie(
        "mines_session", jwt_.issue(sid, emp_id, auth_svc_.IDLE_MINUTES),
        httponly=True, samesite="lax",
        secure=get_settings().app_env.lower() == "production",
        max_age=auth_svc_.IDLE_MINUTES * 60, path="/",
    )


# REGISTERED AFTER require_auth ON PURPOSE. Starlette runs the
# LAST-registered http middleware OUTERMOST, so this has to come after
# the auth gate to wrap it. Registered before it, require_auth's early
# 401 returned from outside this one and went out bare -- which is how
# /api/no-such-route came back with 0 of 5 headers while an
# authenticated route had all 5.

# ── SECURITY HEADERS ON THE API's OWN RESPONSES ─────────────────────────────
# In production the host nginx routes /api/* STRAIGHT to this process on 8006,
# bypassing the Next.js server entirely -- so the headers set in
# frontend/next.config.ts never touch an API response. Without this, every
# /api/* URL is still bare, and those are the ones that return the mine's data.
#
# No Content-Security-Policy here on purpose: CSP governs what a DOCUMENT may
# load, and these responses are JSON. frame-options and nosniff still earn
# their place -- an API response rendered directly in a tab is exactly where
# MIME sniffing and framing tricks are used.
#
# Deliberately NOT also set in nginx; see the note in next.config.ts about two
# CSP headers being enforced separately rather than merged.
_SECURITY_HEADERS = {
    "Strict-Transport-Security": "max-age=63072000; includeSubDomains",
    "X-Frame-Options": "SAMEORIGIN",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


# ── Request timing ────────────────────────────────────────────
# Until 16 Dec 2026 the only way to find a slow screen was from the database
# side (pg_stat_statements), which cannot see time spent in MySQL, the gate
# readers, SAP or Python. Every response now carries Server-Timing (visible in
# the browser's network panel), and anything at or over SLOW_REQUEST_MS is
# logged as one line: method, path, status, milliseconds. The path only --
# never the query string, which can carry employee numbers.
SLOW_REQUEST_MS = 1000


@app.middleware("http")
async def request_timing(request: Request, call_next):
    import time as _t
    started = _t.perf_counter()
    response = await call_next(request)
    ms = (_t.perf_counter() - started) * 1000.0
    response.headers["Server-Timing"] = f"app;dur={ms:.0f}"
    if ms >= SLOW_REQUEST_MS and request.url.path.startswith("/api"):
        logger.warning("slow request %s %s %s %.0fms", request.method,
                       request.url.path, response.status_code, ms)
    return response


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """Set on the way out, so error responses carry them too.

    setdefault rather than assignment: if a route has already decided on one
    of these -- a download endpoint relaxing X-Frame-Options, say -- it keeps
    what it set rather than having it quietly overwritten here.
    """
    response = await call_next(request)
    for name, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


# ── Global exception handler (prevents raw tracebacks leaking) ──
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unhandled exception on {request.method} {request.url.path}", exc_info=exc)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error. Please try again later."},
    )


# ── Health Check ─────────────────────────────────────────────
@app.get("/api/health", tags=["System"])
def health_check():
    db_status = test_connection()
    return {
        "status": "ok",
        "app": "Mines Dashboard API",
        "version": "1.0.0",
        "environment": settings.app_env,
        "database": db_status,
        # Live pool state. checked_in is what this process is holding idle; it
        # should fall to 0 a few minutes after the last request.
        "pool": pool_status(),
    }


# ── Routers ───────────────────────────────────────────────────
from app.routers import attendance as attendance_router
from app.routers import attendance_corrections
from app.routers import market
from app.routers import organisation
from app.routers import weighbridge
from app.routers import weighbridge_sap
from app.routers import fields
from app.routers import checklists, operators_analytics
from app.routers import prev_day_actual
from app.routers import stock_entry
from app.routers import resource_reserve
from app.routers import rom_entry
from app.routers import rom_stack
from app.routers import fecr_rates
from app.routers import desilting_plan
from app.routers import plan_entry
from app.routers import location_master
from app.routers import shifting
from app.routers import dewatering_entry
from app.routers import hourly_production  # noqa: E402
from app.routers import equipment_plan
from app.routers import pr_po
from app.routers import oee_settings
from app.routers import hoto
from app.routers import hoto_device
from app.routers import quality_e2e
from app.routers import amira
from app.routers import executive_summary
from app.routers import data_health
from app.routers import plant_output
from app.routers import alerts as live_alerts
from app.routers import usage
from app.routers import ev_vehicle
from app.routers import cost_plan
from app.routers import costing
from app.routers import production, stock, cob, plant, ob, despatch, equipment, dewatering, insights, live_tracking, fuel_management, fuel_control, ev_tracking, auth, oee, roles, minehub, checkin, access, operators, operations, workforce, productivity, comments
app.include_router(production.router,      prefix="/api/production",    tags=["Production"])
app.include_router(stock.router,           prefix="/api/stock",         tags=["Stock"])
app.include_router(cob.router,             prefix="/api/cob",           tags=["COB Plant"])
app.include_router(plant.router,           prefix="/api/plant",         tags=["Plant Performance"])
app.include_router(ob.router,              prefix="/api/ob",            tags=["OB Excavation"])
app.include_router(despatch.router,        prefix="/api/despatch",      tags=["Despatch"])
app.include_router(equipment.router,       prefix="/api/equipment",     tags=["Equipment"])
app.include_router(dewatering.router,      prefix="/api/dewatering",    tags=["Dewatering"])
app.include_router(insights.router,        prefix="/api/insights",      tags=["Insights"])
app.include_router(live_tracking.router)
app.include_router(fuel_management.router)
app.include_router(fuel_control.router)
app.include_router(ev_tracking.router)
app.include_router(auth.router)
app.include_router(oee.router)
# Before operators.router, whose "/{operator_id}" would otherwise match
# "/analytics" and fail trying to read it as a number.
# Before attendance_router: nothing clashes today, but "/corrections"
# living in a second module is exactly how a path collision appears later.
app.include_router(attendance_corrections.router)
app.include_router(market.router)
app.include_router(organisation.router)
app.include_router(weighbridge.router)
app.include_router(weighbridge_sap.router)
app.include_router(fields.router)
app.include_router(attendance_router.router)
app.include_router(checklists.router)
app.include_router(operators_analytics.router)
app.include_router(operators.router)
app.include_router(operations.router)
app.include_router(workforce.router)
app.include_router(productivity.router)
app.include_router(comments.router)
app.include_router(roles.router)
app.include_router(minehub.router)
app.include_router(checkin.router)
app.include_router(prev_day_actual.router)
app.include_router(stock_entry.router)
app.include_router(resource_reserve.router)
app.include_router(rom_entry.router)
app.include_router(rom_stack.router)
app.include_router(fecr_rates.router)
app.include_router(desilting_plan.router)
app.include_router(plan_entry.router)
app.include_router(location_master.router)
app.include_router(shifting.router)
app.include_router(dewatering_entry.router)
app.include_router(hourly_production.router)   # Daily Entry Hub: hourly production (migration 146)
app.include_router(equipment_plan.router)
app.include_router(pr_po.router)
app.include_router(oee_settings.router)
app.include_router(hoto.router)
app.include_router(hoto_device.router)
app.include_router(quality_e2e.router)
app.include_router(amira.router)
app.include_router(executive_summary.router)
app.include_router(data_health.router)
app.include_router(plant_output.router)
app.include_router(usage.router)
app.include_router(live_alerts.router)
app.include_router(access.router)
# Email Access — the Access Control tab that decides who is mailed the
# exported Executive Summary. Self-prefixed: /api/report-email
from app.routers import report_email          # noqa: E402
app.include_router(report_email.router)
app.include_router(ev_vehicle.router)      # self-prefixed: /api/ev
app.include_router(cost_plan.router)       # self-prefixed: /api/cost-plan
app.include_router(costing.router,       prefix="/api/costing", tags=["Product Costing"])
from app.routers import six_sigma  # noqa: E402
app.include_router(six_sigma.router)       # self-prefixed: /api/six-sigma
from app.routers import hourly_mis  # noqa: E402
app.include_router(hourly_mis.router)      # self-prefixed: /api/hourly-mis (migration 151)
from app.routers import daily_shift_report  # noqa: E402
app.include_router(daily_shift_report.router)  # Daily Entry Hub: daily shift report (migration 152)
