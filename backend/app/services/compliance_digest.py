"""The mine's paper position, once a week, where people already look.

Equipment 360 answers this question well and almost nobody asks it: the
screen took 0.6% of the platform's traffic over six weeks. A page that has
to be visited to be useful is a page that reports to whoever already cared.

So the position comes out to meet people instead. The bell is where they
look -- it is on every screen and it already carries the weighbridge -- and
platform_alert already knows how to open an episode, keep it while it is
true, and close it when it stops being true.

WHY WEEKLY AND NOT DAILY. Statutory papers move on the scale of weeks. A
daily note saying the same eleven machines are grounded teaches people to
dismiss it unread, and the thing you have trained them to dismiss is the
thing you most needed them to see the day it changed. Weekly is slow enough
to stay worth opening and fast enough that nothing rots a whole month.

WHAT IT SAYS. Not the list -- the list is on the screen and this is not the
screen. It says the size of the problem, what moved since last week, and the
one number somebody has to act on today. The detail is written to be read
by somebody standing up.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

#: Papers falling due inside this window are worth naming before they lapse.
LOOKAHEAD_DAYS = 30


@dataclass
class Digest:
    """One week's paper position."""
    week_of: date
    blocked_machines: int = 0          # cannot go out today
    blocked_papers: int = 0
    expiring_machines: int = 0         # due inside the lookahead
    lapsed_this_week: int = 0          # went out of date in the last 7 days
    renewed_this_week: int = 0         # somebody filed a new one
    in_hand: int = 0                   # a renewal is under way
    stalled: int = 0                   # in hand, but not moved in a month
    fleet_in_operation: int = 0
    worst: list[dict] = field(default_factory=list)

    @property
    def severity(self) -> str:
        """DOWN once a machine is barred from working; WARN while it is only
        coming. There is no OK episode: nothing to say is not worth a bell."""
        return "DOWN" if self.blocked_machines else "WARN"

    @property
    def anything_to_say(self) -> bool:
        return bool(self.blocked_machines or self.expiring_machines
                    or self.lapsed_this_week or self.renewed_this_week)

    def title(self) -> str:
        if self.blocked_machines:
            n = self.blocked_machines
            return (f"{n} machine{'s' if n != 1 else ''} cannot go out "
                    f"on expired papers")
        if self.expiring_machines:
            n = self.expiring_machines
            return (f"{n} machine{'s' if n != 1 else ''} "
                    f"{'have' if n != 1 else 'has'} papers running out "
                    f"within {LOOKAHEAD_DAYS} days")
        return "Papers are in order this week"

    def detail(self) -> str:
        """Written to be read standing up: the number, then what moved."""
        bits: list[str] = []

        if self.blocked_machines:
            bits.append(
                f"{self.blocked_papers} expired "
                f"{'papers' if self.blocked_papers != 1 else 'paper'} on "
                f"{self.blocked_machines} of {self.fleet_in_operation} working "
                f"machines. Those machines are not legal to send out today.")

        moved: list[str] = []
        if self.lapsed_this_week:
            moved.append(f"{self.lapsed_this_week} lapsed in the last 7 days")
        if self.renewed_this_week:
            moved.append(f"{self.renewed_this_week} renewed")
        if moved:
            bits.append("Since last week: " + ", ".join(moved) + ".")

        if self.in_hand:
            # A renewal somebody applied for in September and never chased is
            # worse than one nobody started, because it looks handled.
            said = f"{self.in_hand} renewal{'s' if self.in_hand != 1 else ''} in hand"
            if self.stalled:
                said += (f", of which {self.stalled} "
                         f"{'have' if self.stalled != 1 else 'has'} not moved "
                         f"in a month")
            bits.append(said + ".")

        if self.expiring_machines and self.blocked_machines:
            bits.append(f"Another {self.expiring_machines} machine"
                        f"{'s' if self.expiring_machines != 1 else ''} "
                        f"run out within {LOOKAHEAD_DAYS} days.")

        if self.worst:
            worst = "; ".join(
                f"{w['fleet_code']} {w['alert_type'].replace('_', ' ').lower()}"
                f" ({abs(w['days_left'])} days)" for w in self.worst[:3])
            bits.append("Longest overdue: " + worst + ".")

        return " ".join(bits) or "Nothing expired and nothing falls due soon."


def build(db: Session, today: date | None = None) -> Digest:
    """Read the week's position out of the alert view.

    Everything here comes from asset_alert, so the digest and the screen can
    never disagree -- a summary derived separately from the list it summarises
    is a summary that will drift from it, quietly, the first time either
    definition changes.
    """
    today = today or date.today()
    d = Digest(week_of=today)

    row = db.execute(text("""
        SELECT
            count(DISTINCT asset_id) FILTER (
                WHERE blocks_operation AND origin = 'CURRENT')   AS blocked_machines,
            count(*) FILTER (
                WHERE blocks_operation AND origin = 'CURRENT')   AS blocked_papers,
            count(DISTINCT asset_id) FILTER (
                WHERE severity = 'DUE')                          AS expiring_machines,
            count(*) FILTER (
                WHERE severity = 'EXPIRED' AND days_left >= -7
                  AND origin = 'CURRENT')                        AS lapsed_this_week,
            count(*) FILTER (WHERE renewal_stage IS NOT NULL)    AS in_hand,
            count(*) FILTER (
                WHERE renewal_stage IS NOT NULL
                  AND renewal_started_on < CURRENT_DATE - 30)    AS stalled
          FROM asset_alert
         WHERE alert_kind = 'COMPLIANCE'
    """)).mappings().first()
    if row:
        for k, v in row.items():
            setattr(d, k, v or 0)

    d.fleet_in_operation = db.execute(text(
        "SELECT count(*) FROM asset_paper_status WHERE in_operation")).scalar() or 0

    # A renewal filed in the last week supersedes the row it replaced, which
    # is the only durable mark that somebody finished something.
    d.renewed_this_week = db.execute(text("""
        SELECT count(*) FROM asset_compliance
         WHERE superseded_at >= now() - interval '7 days'
    """)).scalar() or 0

    d.worst = [dict(r) for r in db.execute(text("""
        SELECT fleet_code, alert_type, days_left
          FROM asset_alert
         WHERE alert_kind = 'COMPLIANCE' AND blocks_operation AND origin = 'CURRENT'
         ORDER BY days_left
         LIMIT 3
    """)).mappings().all()]

    return d


def raise_episode(db: Session, d: Digest) -> str | None:
    """Put the digest in the bell, as this week's episode.

    The key carries the ISO week, so Monday's digest is a new episode rather
    than an edit of last Monday's -- and last week's closes on its own below.
    Somebody who cleared last week's note gets this week's; somebody who did
    not still has only one compliance line in the bell, not seven.

    Returns the key written, or None when there was nothing worth saying.
    """
    if not d.anything_to_say:
        _close_older(db, keep=None)
        return None

    year, week, _ = d.week_of.isocalendar()
    key = f"compliance-{year}W{week:02d}"

    db.execute(text("""
        INSERT INTO platform_alert
               (alert_key, kind, title, detail, severity, since_at, last_seen_at)
        VALUES (:k, 'Compliance', :t, :d, :sev, now(), now())
        ON CONFLICT (alert_key) WHERE resolved_at IS NULL
        DO UPDATE SET last_seen_at = now(),
                      title    = EXCLUDED.title,
                      detail   = EXCLUDED.detail,
                      severity = EXCLUDED.severity
    """), {"k": key, "t": d.title(), "d": d.detail(), "sev": d.severity})

    _close_older(db, keep=key)
    return key


def _close_older(db: Session, keep: str | None) -> None:
    """Last week's digest is answered by this week's, so it stops being open.

    Without this the bell accumulates one compliance line per week for ever,
    each one a frozen picture of a week nobody can do anything about now.
    """
    db.execute(text("""
        UPDATE platform_alert SET resolved_at = now()
         WHERE resolved_at IS NULL
           AND alert_key LIKE 'compliance-%'
           -- Cast explicitly: a bare :keep appears only in IS NULL and an
           -- inequality, which leaves Postgres no way to infer its type and
           -- the statement fails with "could not determine data type".
           AND (CAST(:keep AS text) IS NULL OR alert_key <> CAST(:keep AS text))
    """), {"keep": keep})
