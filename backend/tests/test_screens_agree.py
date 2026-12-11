"""The Executive Summary and the MIS Dashboard must report the same figure.

    backend/venv/Scripts/python.exe tests/test_screens_agree.py

Exits 0 when every screen agrees, 1 when any pair does not. Reads only, and
runs against the live databases like every other test in this folder (pytest
is not installed here, so this is a plain script, as they are).

── WHY THIS TEST EXISTS ─────────────────────────────────────────────────────
On 11 December 2026 the two screens disagreed on every production figure for
1-10 December, and management saw both side by side:

    ORE   Executive Summary 6,829 MT    MIS Dashboard 5,578 MT
    OB    Executive Summary 10,326 CuM  MIS Dashboard 8,208 CuM
    COB   Executive Summary 621 MT      MIS Dashboard 560 MT

None of it was arithmetic. SAP posts production in arrears, and the Executive
Summary stands the mine's own typed figure in for a day SAP has not reached
while the MIS Dashboard had no such rule at all -- so the whole difference was
the 10th, a day one screen counted and the other left blank. De-silting agreed,
and only because the same bug had been fixed there the day before.

── WHAT IT ASSERTS, AND WHAT IT DELIBERATELY DOES NOT ───────────────────────
It asserts the two screens AGREE. It does not assert any particular number:
the figures change every day, and a test pinned to 6,829 would be deleted the
first time it went red for an honest reason. Agreement is the property that
must hold whatever the data says, so agreement is what is checked.
"""
import sys
from datetime import date, timedelta

sys.path.insert(0, r"D:\Mines_Dashboard\backend")

from app.database import SessionLocal                   # noqa: E402
from app.services import cob as cob_svc                 # noqa: E402
from app.services import ob as ob_svc                   # noqa: E402
from app.services import production as prod_svc         # noqa: E402
from app.services.executive_summary import (            # noqa: E402
    get_executive_summary,
)
from app.services.report_window import (                # noqa: E402
    report_day, stock_as_on,
)

#: Two pennies. Every figure here is a rounded quantity, so exact equality
#: would fail on a difference no reader could ever see.
TOL = 0.02

ok = True


def check(label: str, a, b) -> None:
    global ok
    if a is None and b is None:
        print(f"   --   {label}: both blank")
        return
    out = abs((a or 0) - (b or 0))
    good = out <= TOL
    ok = ok and good
    fmt = lambda v: f"{v:,.2f}" if isinstance(v, (int, float)) else str(v)  # noqa: E731
    print(f"   {'PASS' if good else 'FAIL'} {label}: "
          f"{fmt(a)} vs {fmt(b)}" + ("" if good else f"   OUT BY {out:,.2f}"))


def windows() -> list[tuple[date, date]]:
    """The windows worth checking, as the dashboard itself computes them.

    THE CURRENT MONTH IS THE ONE THAT MATTERS, and it must not be dropped when
    the month has just turned: on the 1st, month-to-date is a single day and
    the last complete day belongs to the month before. Both are checked, so
    this keeps its teeth on every day of the year.
    """
    today = date.today()
    rd = report_day(today, today)
    prev_end = today.replace(day=1) - timedelta(days=1)
    return [(rd.replace(day=1), rd), (prev_end.replace(day=1), prev_end)]


db = SessionLocal()

for fd, td in windows():
    print(f"\n{fd} .. {td}")
    es = get_executive_summary(db, td, stock_as_on(td, date.today()))
    mtd = es["mtd"]
    exc = {r["key"]: r for r in mtd["excavation"]}

    daywise = prod_svc.get_production_daywise(db, fd, td)
    total = lambda k: sum(r.get(k) or 0 for r in daywise)       # noqa: E731
    obs = ob_svc.get_ob_summary(db, fd, td)
    cbs = cob_svc.get_cob_summary(db, fd, td)

    check("ORE  day-wise vs Exec Summary", total("ore_actual"),
          mtd["production_total"]["qty"])
    check("OB   day-wise vs Exec Summary", total("ob_actual"),
          exc["ob"]["actual"])
    check("COB  day-wise vs Exec Summary", total("cob_actual"),
          mtd["cob_total"]["qty"])
    check("OB   card     vs Exec Summary", obs["mtd_bal_actual"],
          exc["ob"]["actual"])
    check("OB   plan     vs Exec Summary", obs["mtd_ob_plan"],
          exc["ob"]["plan"])
    check("COB  card     vs Exec Summary", cbs["mtd_cob_actual"],
          mtd["cob_total"]["qty"])
    # De-silting reports nothing rather than nought for a day nobody has
    # filed, so it is compared only where the Executive Summary has a figure.
    if exc["desilt"]["actual"] is not None:
        check("SILT day-wise vs Exec Summary", total("silt_actual"),
              exc["desilt"]["actual"])

    # A FILLED DAY MUST SAY SO. The figure agreeing is only half of it: a
    # reader comparing the mine's book against the dashboard has to see WHICH
    # days are the mine's own, because the estimate and the posting differ by
    # 37% on the average day (see est_actual).
    unlabelled = [f"{r['date']} {k}" for r in daywise for k in ("ore", "ob", "cob")
                  if r.get(f"{k}_actual") is not None
                  and r.get(f"{k}_source") not in ("sap", "manual")]
    if unlabelled:
        ok = False
        print(f"   FAIL a figure with no source against it: {unlabelled[:6]}")
    else:
        print(f"   PASS every figure carries its source "
              f"({sum(1 for r in daywise for k in ('ore','ob','cob') if r.get(f'{k}_source') == 'manual')}"
              f" day-figures stood in by the mine)")


# ── The TD column, not just the month ───────────────────────────────────────
# The Executive Summary prints a single completed day beside its month, and
# the day-wise table prints a row for that same day. Totalling the month is
# not enough to catch them drifting: two columns can sum alike while
# individual days are wrong in opposite directions. The last few days are
# where the stand-in actually operates, so those are the ones checked.
print("\nthe TD column, day by day")
_today = date.today()
_rd = report_day(_today, _today)
for _n in range(5):
    _d = _rd - timedelta(days=_n)
    _td = get_executive_summary(db, _d, stock_as_on(_d, _today))["td"]
    _e = {r["key"]: r for r in _td["excavation"]}
    _row = next((r for r in prod_svc.get_production_daywise(db, _d, _d)
                 if r["date"] == _d), {})
    check(f"{_d} ORE", _row.get("ore_actual"), _td["production_total"]["qty"])
    check(f"{_d} OB ", _row.get("ob_actual"), _e["ob"]["actual"])
    check(f"{_d} COB", _row.get("cob_actual"), _td["cob_total"]["qty"])


# ── One payload must not contradict itself ──────────────────────────────────
# /production/daywise returns the rows AND the month's totals. They came from
# different places, and for 1-10 December 2026 the rows summed to 13,956 CuM
# of overburden while mtd_ob_actual beside them said 8,208.
print("\nthe day-wise payload against its own totals")
for _f, _t in windows():
    _rows = prod_svc.get_production_daywise(db, _f, _t)
    _m = prod_svc.get_mtd_totals(db, _f, _t)
    for _k in ("ore", "ob", "cob"):
        check(f"{_f.strftime('%b')} {_k} rows vs mtd field",
              sum(r.get(f"{_k}_actual") or 0 for r in _rows), _m[f"{_k}_actual"])


# ── The settlement rule, on the days that defined it ────────────────────────
# Each material now answers for itself, which is what lets a day SAP posted
# ore for still take the mine's overburden figure. On its own that would
# refill a day SAP has finished with, for ever -- so est_actual.SETTLE_DAYS
# closes a day the feed has had long enough for. These are the real days that
# shaped both halves of the rule; they are settled history, so they stay put.
#
# Each case asserts the SOURCE, never a quantity: if SAP ever back-posts one
# of these days the figure changes and the test should still pass, because
# what matters is that the mine's figure is not standing in where SAP has
# spoken or where SAP has gone quiet for good.
print("\nthe settlement rule, on the days that defined it")


def source_on(d: date, f: date, t: date, key: str):
    for r in prod_svc.get_production_daywise(db, f, t):
        if r["date"] == d:
            return r.get(f"{key}_source"), r.get(f"{key}_actual")
    return "NO ROW", None


def expect(label: str, got, want_not: str) -> None:
    global ok
    src, qty = got
    good = src != want_not
    ok = ok and good
    print(f"   {'PASS' if good else 'FAIL'} {label}: source={src} qty={qty}")


# SAP posted overburden on 16 Nov 2026 and no ore, and a month later still
# shows none -- it has closed that day at nought ore. The mine typed 242 MT.
# Filling it would never settle, because nothing is coming to replace it.
expect("16 Nov ore is not stood in for (SAP settled it)",
       source_on(date(2026, 11, 16), date(2026, 11, 1), date(2026, 11, 30), "ore"),
       "manual")
# The same in the other material: 600 CuM typed, no SAP row, 79 days old.
expect("23 Sep overburden is not stood in for (SAP settled it)",
       source_on(date(2026, 9, 23), date(2026, 9, 1), date(2026, 9, 30), "ob"),
       "manual")
# 20 Nov 2026 is a confirmed no-production day. Nobody typed a figure and SAP
# posted none, so the cell must stay BLANK -- never a confident 0.00, which
# would read as a day the mine worked and achieved nothing.
src, qty = source_on(date(2026, 11, 20), date(2026, 11, 1), date(2026, 11, 30), "ob")
blank = qty is None and src is None
ok = ok and blank
print(f"   {'PASS' if blank else 'FAIL'} 20 Nov (no production) stays blank: "
      f"source={src} qty={qty}")

db.close()
print()
print("ALL SCREENS AGREE" if ok else "SCREENS DISAGREE — see the FAIL lines above")
sys.exit(0 if ok else 1)
