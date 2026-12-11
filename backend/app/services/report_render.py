"""Produce the exported Executive Summary without anybody pressing the button.

WHY A BROWSER AND NOT A TEMPLATE. The file the Export button writes is not a
report rendered from data — it is the live page, photographed, with the Plant
Output chart left alive. `downloadDashboard` resolves every `@media` rule
against the real window with `window.matchMedia`, inlines the computed CSS,
and writes `buildPlantOutputModel.toString()` and `buildPlantOutputOption`
into the file beside a copy of ECharts, so the saved copy filters with no
network. A server-side template would have to reimplement all of that, and
the chart would arrive dead. Driving the real page costs a browser and gets
every one of those properties for free, and for ever: a change to the export
is picked up here with no second implementation to keep in step.

WHY IT CLICKS THE BUTTON. The same reason. Calling an internal function would
be a second code path that could drift from the one people use. The renderer
presses the control a person presses, and catches the download the browser
starts — so if the button breaks, this breaks, which is correct.

HOW IT GETS IN, AND WHOSE EYES IT USES. Not a stored password; there is no
bot account and no credential on disk. It writes ONE session row directly,
mints the same cookie the login endpoint mints, and ends that session the
moment the render is done. The session is opened for the person who last
turned the schedule on — so the mail can never contain more than that person
could see on their own screen. A report rendered with god rights would be a
way to read the whole dashboard by being added to a mailing list.

It deliberately does NOT call auth.create_session: that supersedes the
employee's other sessions, and a 10:30 render would sign them out of the
screen they were working in.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings

logger = logging.getLogger(__name__)

# The whole render, start to finish. A page that has not produced a file by
# now is not going to; failing here writes a 'failed' run row, which is the
# outcome somebody can see, rather than a worker wedged until the container
# is restarted.
RENDER_TIMEOUT_MS = 180_000

# A file smaller than this did not come from a real export. The inlined ECharts
# copy alone is ~664 KB, so anything under a few hundred kilobytes is a render
# that produced a shell — an empty page, an error boundary, a login screen.
# Checked BEFORE the mail goes out: a plausible-looking email carrying a blank
# report is worse than a failure nobody can miss.
MIN_BYTES = 200_000

# A MARKER THAT ONLY A FILE WITH A WORKING CHART CARRIES.
#
# downloadDashboard writes the live player into the export only when it has at
# least one registered region AND it managed to inline ECharts; if either fails
# it sets `liveRoots.length = 0` and the chart ships as a photograph. Both
# failures produce a FILE, well over MIN_BYTES, that looks complete and whose
# controls do nothing. The size alone cannot tell them apart -- a degraded
# export is still 330 KB of real report.
#
# This happened on 10 December 2026: run 6 mailed a 333,299-byte file while a
# re-render a minute later gave 1,152,079. The difference was the whole live
# runtime. Nothing failed, nothing logged, and the mail went out.
LIVE_MARKER = b"playPlantOutputTrend"

# PLACEHOLDERS THAT MEAN A SECTION NEVER FINISHED LOADING.
#
# The export button tracks ONE query -- the summary. Several blocks run their
# own: the KAM loss matrix and the KAM ratings both hang off
# useExecLossStructure, which the button knows nothing about. Click while they
# are in flight and the file photographs their loading text, and the mail
# carries two empty tables under full headings.
#
# That is what reached the circulation on 10 December. The waits below are the
# real fix; this list is the proof, checked against the bytes that were
# actually downloaded. It is a sampler, not an inventory -- a new section with
# new wording needs adding here.
STALL_MARKERS = [
    "Reading the loss matrix",
    "Scoring against the loss matrix",
]

# The window it renders in. Wide enough that the report's grids lay out the way
# they do on a desk monitor rather than collapsing to the phone breakpoint —
# `downloadDashboard` resolves media queries against THIS window, so the width
# here is the width the file is frozen at.
VIEWPORT = {"width": 1680, "height": 1200}


class RenderFailed(RuntimeError):
    """The browser ran but produced nothing usable."""


@dataclass
class Rendered:
    html: bytes
    filename: str
    rendered_as: str          # the emp_id whose eyes it used


def _session_table() -> str:
    from app.services.auth import SESS_TBL
    return SESS_TBL


def open_session(emp_id: str) -> str:
    """One session row for this render, written directly. Returns its id.

    app_source MUST be the platform's own value. get_session filters on it --
    deliberately, so a cookie minted by another intranet app is not accepted
    here -- and a row written under any other name is invisible to the very
    check it exists to pass. The render is marked by its user_agent and
    device_type instead, which is what a reader of the sign-in history sees.
    """
    from app.services.auth import APP_SOURCE, _auth_db

    sid = secrets.token_hex(32)
    with _auth_db() as s_:
        name = s_.execute(text(
            "SELECT emp_name FROM " + _session_table() +
            " WHERE emp_id = :e ORDER BY login_at DESC LIMIT 1"),
            {"e": emp_id}).scalar()
        s_.execute(text(
            f"""INSERT INTO {_session_table()}
                  (session_id, emp_id, emp_name, login_at, last_active_at,
                   is_active, app_source, ip_address, user_agent, device_type,
                   browser, os)
                VALUES (:sid, :e, :nm, NOW(), NOW(), TRUE, :app, NULL,
                        'Kaliapani scheduled report renderer', 'Server',
                        'Headless Chromium', 'Container')"""),
            {"sid": sid, "e": emp_id, "nm": name or emp_id,
             "app": APP_SOURCE})
        s_.commit()
    return sid


def close_session(sid: str) -> None:
    """End the render's session. Called even when the render failed."""
    try:
        from app.services import auth as auth_svc
        auth_svc.end_session(None, sid, reason="RENDER_DONE")
    except Exception:
        logger.warning("could not close the render session cleanly", exc_info=True)


def renderer_identity(pg: Session, schedule: dict) -> str:
    """Whose permissions the render runs with.

    The person who last changed the schedule, falling back to whoever created
    it. Overridable with REPORT_BOT_EMP_ID when the mine would rather name a
    service account. Not a superuser in any case — see this module's header.
    """
    override = (get_settings().report_bot_emp_id or "").strip()
    if override:
        return override
    who = (schedule.get("updated_by") or schedule.get("created_by") or "").strip()
    if not who or who == "unknown":
        raise RenderFailed(
            "There is nobody to render the report as. Open Access Control → "
            "Email Access and save the schedule once, or set REPORT_BOT_EMP_ID.")
    return who


async def _render(url: str, cookie: dict, root: str, stem: str,
                  view: dict) -> Rendered:
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser = await p.chromium.launch(args=[
            # The container has a small /dev/shm; Chromium writes its renderer
            # heap there and dies silently when it fills. The usual symptom is
            # a blank page, which would otherwise be caught only by MIN_BYTES.
            "--disable-dev-shm-usage",
            "--no-sandbox",
        ])
        try:
            ctx = await browser.new_context(viewport=VIEWPORT,
                                            accept_downloads=True)
            await ctx.add_cookies([cookie])

            # WHICH SCREEN IT LANDS ON. The dashboard is one page; the section
            # is held in a zustand store persisted to localStorage under
            # "kaliapani-app-page". A fresh context has no localStorage, so the
            # store's own default ("executive-summary") would be taken -- but
            # relying on somebody else's default is how this breaks the day the
            # landing screen changes. Written explicitly, before any script of
            # the page runs.
            await ctx.add_init_script(
                "try{localStorage.setItem('kaliapani-app-page',"
                "JSON.stringify({state:{page:'executive-summary'},version:0}))}"
                "catch(e){}")

            page = await ctx.new_page()
            problems: list[str] = []
            page.on("pageerror", lambda e: problems.append(str(e)))

            # The exporter WARNS when it drops back to a static chart, naming
            # the reason. Without this the two failure modes are
            # indistinguishable after the fact -- which is why run 6 could not
            # be diagnosed from its own record.
            def _console(msg):
                if msg.type in ("warning", "error") and "downloadDashboard" in msg.text:
                    logger.warning("exporter said: %s", msg.text[:300])
                    problems.append(msg.text[:300])
            page.on("console", _console)

            await page.goto(url, wait_until="domcontentloaded",
                            timeout=RENDER_TIMEOUT_MS)

            # The section itself, not just the shell around it. A login screen
            # or an error boundary never produces this node.
            await page.wait_for_selector(root, timeout=RENDER_TIMEOUT_MS)

            # FINDING THE BUTTON: the attribute first, its words second.
            #
            # data-export-trigger is the stable hook and is what this should
            # match. But the renderer has to work against a build made BEFORE
            # that attribute existed too -- otherwise the first deployment is a
            # flag day where the report stops until the frontend is rebuilt.
            # The fallback is the button's own accessible name, which is what a
            # person reads. Both are checked; whichever is found is used, and
            # the one that was used is logged so a silent fall back to the
            # fragile locator is visible in the container's output.
            btn = page.locator("[data-export-trigger='executive-summary']").first
            how = "attribute"
            if not await btn.count():
                btn = page.get_by_role("button", name="Export to HTML").first
                how = "button text (this build predates data-export-trigger)"
            await btn.wait_for(state="visible", timeout=RENDER_TIMEOUT_MS)
            logger.info("export button found by %s", how)

            # THE BUTTON SAYS WHEN THE REPORT IS READY. It is disabled while
            # the summary is loading, and the component already knows the
            # difference -- so this waits on the page's own judgement rather
            # than on a sleep that is too short on a slow morning and wasted on
            # a fast one. `enabled` covers both builds: the newer one also
            # carries data-export-state, but being enabled is the same fact.
            await btn.wait_for(state="attached", timeout=RENDER_TIMEOUT_MS)
            for _ in range(int(RENDER_TIMEOUT_MS / 1000)):
                if await btn.is_enabled():
                    break
                await page.wait_for_timeout(1000)
            else:
                raise RenderFailed(
                    "the export button never became enabled -- the summary "
                    "did not finish loading")

            # AND THE CHART SAYS WHEN *IT* IS READY. The button tracks the
            # SUMMARY query; the Plant Output chart mounts and registers
            # itself separately, and the export only embeds what is in the
            # register at the moment of the click. Click between the two and
            # the file is a photograph -- which is exactly what shipped on
            # 10 December. Waiting for a drawn canvas inside the live region
            # proves the region mounted, ECharts loaded and the chart ran.
            try:
                await page.wait_for_function(
                    """() => {
                        const r = document.querySelector('[data-export-live]');
                        if (!r) return false;
                        const c = r.querySelector('canvas');
                        return !!c && c.width > 0 && c.height > 0;
                    }""",
                    timeout=60_000)
                logger.info("live chart is drawn — safe to export")
            except Exception:
                # Not fatal here: the export is still worth taking, and the
                # check after the download decides whether it may be sent.
                logger.warning(
                    "no drawn live region after 60s — the export may fall "
                    "back to a static chart")

            # THE OPENING VIEW. Set on the live chart's own controls before the
            # export is taken, because the export writes "the state the
            # exporter was looking at". With nobody looking, this is what the
            # mine said it should be -- all locations, all furnaces, Cr%.
            await _set_opening_view(page, view)

            # AND NOW LET EVERY OTHER QUERY FINISH. The button speaks for the
            # summary alone; the KAM loss matrix and the ratings run their own
            # fetches and are still in flight when it goes green. Waiting for
            # the network to fall quiet covers all of them at once, including
            # any section added later that nobody remembers to special-case.
            try:
                await page.wait_for_load_state("networkidle", timeout=90_000)
                logger.info("all sections have loaded — safe to export")
            except Exception:
                logger.warning(
                    "the page was still fetching after 90s — some sections "
                    "may export as placeholders")

            async with page.expect_download(timeout=RENDER_TIMEOUT_MS) as got:
                await btn.click()
            download = await got.value

            path = await download.path()
            if path is None:
                raise RenderFailed("the browser started a download but kept no file")
            with open(path, "rb") as fh:
                html = fh.read()

            if len(html) < MIN_BYTES:
                raise RenderFailed(
                    f"the export produced only {len(html):,} bytes -- that is a "
                    f"shell, not a report"
                    + (f" (first page error: {problems[0]})" if problems else ""))

            # A REPORT WHOSE CHART IS DEAD IS NOT THE REPORT WE PROMISED.
            # The whole reason this is rendered in a browser rather than
            # built on the server is that the chart stays live in the file.
            # Mailing a photograph instead, silently, is the one failure the
            # recipient cannot see and cannot report -- the controls are
            # there, they just do nothing.
            if LIVE_MARKER not in html:
                raise RenderFailed(
                    f"the export came out at {len(html):,} bytes with no live "
                    f"chart runtime in it — the Plant Output chart would be a "
                    f"dead picture. The page registered no live region, or "
                    f"/export/echarts.min.js could not be fetched"
                    + (f" (page said: {problems[0]})" if problems else ""))

            # A SECTION THAT EXPORTED ITS LOADING TEXT IS A BLANK TABLE IN
            # THE MAIL. Under a full heading, with a caption explaining what
            # it would have shown -- which reads as a broken report rather
            # than a missing one.
            text = html.decode("utf-8", "replace")
            stalled = [m for m in STALL_MARKERS if m in text]
            if stalled:
                raise RenderFailed(
                    "the export was taken before these sections finished "
                    "loading, so they would arrive blank: "
                    + "; ".join(stalled))

            return Rendered(html=html,
                            filename=download.suggested_filename or f"{stem}.html",
                            rendered_as="")
        finally:
            await browser.close()


async def _set_opening_view(page, view: dict) -> None:
    """Park the Plant Output chart's controls where the schedule says.

    Best effort, and deliberately so. If the chart is not on the page, or its
    controls have been restyled, the report still goes out -- it simply opens
    on the component's own defaults, which are the same All/All/Cr%. A report
    that failed to send because a dropdown moved would be the worse outcome.
    """
    po = (view or {}).get("plant_output") or {}
    try:
        sel = page.locator("[data-export-live='plant-output-trend']").first
        if not await sel.count():
            return
        loc = po.get("loc") or "ALL"
        if loc != "ALL":
            drop = sel.locator("select").first
            if await drop.count():
                await drop.select_option(loc)
        param = (po.get("param") or "cr").lower()
        if param != "cr":
            label = {"si": "Si%", "c": "C%", "p": "P%", "s": "S%"}.get(param)
            if label:
                chip = sel.get_by_role("button", name=label, exact=True).first
                if await chip.count():
                    await chip.click()
        for key in po.get("picked") or []:
            furnace = str(key).split(":")[-1]
            chip = sel.get_by_role("button", name=furnace, exact=True).first
            if await chip.count():
                await chip.click()
        await page.wait_for_timeout(400)      # let the chart settle
    except Exception:
        logger.warning("could not set the opening view; the report opens on "
                       "the chart's own defaults", exc_info=True)


def render(pg: Session, schedule: dict, report: dict,
           from_date: str, to_date: str) -> Rendered:
    """Produce the file, exactly as the Export button produces it."""
    emp_id = renderer_identity(pg, schedule)
    sid = open_session(emp_id)
    from app.services import jwt_auth
    token = jwt_auth.issue(sid, emp_id, minutes=30)

    base = (get_settings().report_dashboard_url or "").rstrip("/")
    if not base:
        raise RenderFailed(
            "REPORT_DASHBOARD_URL is not set, so the renderer does not know "
            "which address to open the dashboard at.")

    # COOKIE BY URL, NOT BY HOST. Splitting a host off the URL by hand breaks
    # on an IPv6 literal -- "http://[::1]:3333" is not a host and a colon-split
    # produces nonsense that Chromium rejects outright. Playwright derives the
    # domain, the path and the secure flag from the url itself, which is right
    # for every form this address can take: a container name on the compose
    # network, localhost, or [::1] on this machine, where the dashboard answers
    # on IPv6 and something else holds the IPv4 port.
    cookie = {"name": "mines_session", "value": token, "url": base}

    # THE DASHBOARD IS ONE PAGE. There is no /executive-summary route -- the
    # section is chosen by a store, seeded in the browser context above. And no
    # date parameters: the summary asks the server for one end date and the
    # SERVER cuts it back to the last day that has ended, so loading the page
    # as it stands already gives "month to date, ending on the last completed
    # day". Passing dates here would be a second opinion about a window the
    # server is the authority on. See `window_for` in report_email.py, which
    # exists to put the same span in the subject line.
    url = base + "/"

    try:
        out = asyncio.run(_render(url, cookie, report["root"],
                                  report["stem"],
                                  (schedule.get("view_state") or {})))
        out.rendered_as = emp_id
        return out
    finally:
        close_session(sid)
