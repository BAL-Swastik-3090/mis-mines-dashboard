"""Hourly Production MIS — shift, day and KAM performance from the hourly form.

READ-ONLY. Every figure is computed from what the Daily Entry Hub's Hourly
Production form stores in minehub (migrations 146-149):

    mines_hourly_trip   trips per working point per slot per day
    mines_hourly_note   the remark and the KAM against each slot
    mines_hourly_slot   the slots, and which shift each belongs to
    mines_hourly_point  the working points and the material they move

Built from the IMS department's static "KCM Hourly Production MIS" report,
which was computed once by hand for 01-20 Nov 2026. Here it runs for
whatever period is asked.

── WHAT IS READ FROM ELSEWHERE, AND WHY ────────────────────────────────────
  * The rupee loss is the LCM's, not computed here ("LCM matched", the IMS
    department's revision of Dec 2026). For the same window:
      total     the LCM Total Loss Value (lcm.get_lcm -- ore deviation x the
                plan-weighted IBM rate), COB excluded as the LCM excludes it;
      split     controllable / non-controllable, two ways: the LCM page's
                headline cards (lcm.get_lcm totals) or its loss-head rows
                (lcm.get_loss_structure, the KAM structure);
      weather   the LCM head "Rain & slippery problem" (loss column
                rain_slippery) from the loss-head rows.
    The hourly form only DIVIDES that total: each hour's trip shortfall against
    the rain-excluded shift benchmark decides its share (see _loss). An LCM that
    cannot be read leaves the rupee figures blank and says why.

── THE METHOD (the IMS report's, kept as it was) ───────────────────────────
  * Weather hours are removed before anyone is rated. "R" removes rain hours;
    "RW" also removes wet-ground hours. Both are computed; the page toggles.
  * Benchmark = the mine's average trips per evaluated hour for that shift
    (A/B/C), so night shifts are compared with night shifts.
  * KAM index = KAM trips / benchmark trips for the same hours (1.00 = mine
    average). Consistency = share of rated shifts (>= MIN_RATED_HOURS
    evaluated hours) with index >= 0.90. Idle = zero-trip evaluated hours.
    Reason logged = share of hours below half the benchmark that carry a
    remark.  Score = 50 x min(index/1.2, 1) + 20 x consistency
                     + 15 x (1 - idle) + 15 x reason logged.
  * The cause of an hour is read from its remark by the rules in CAUSES,
    first match wins. The rules are written out on the page.
  * Mid-day relay slots (shift_group MID) count in the mine's totals but are
    attributed to no KAM, as the sheet does.
  * The weather toggle changes the KAM rating only (benchmark, rate, profile,
    index, score). Rain-hours lost, controllable idle hours, the causes of lost
    trips and the money are always on the rain-excluded basis, so the two views
    never disagree about what was lost.
"""
from __future__ import annotations

import logging
import math
import re
import time
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

SHIFTS = ("A", "B", "C")

# Shift rating: a KAM's shift is rated only when it had this many evaluated
# (non-weather) hours; fewer is "weather-washed" and not held against them.
MIN_RATED_HOURS = 4
# Index bands for the consistency bar (the IMS report's).
ABOVE, BELOW = 1.10, 0.90
# A "low" hour, for the reason-logged measure: below half the benchmark.
LOW_FRACTION = 0.5
# Best KAM per shift needs at least two shifts' worth of evaluated hours.
BEST_MIN_HOURS = 16
# The trend columns of the consistency table.
WEEK_DAYS = 7
# Weekly change that counts as a move, not noise.
TREND_EPS = 0.03

# ── causes, read from the remark ────────────────────────────────────────────
# Order matters: first match wins. Weather comes first so a weather hour is
# never charged to anyone; wet ground before the road rules so "slippery haul
# road" is ground, not road. Each rule is shown on the page as written here.
CAUSES: list[dict[str, Any]] = [
    {"key": "Rain", "weather": "R", "lcm": "weather", "owner": "Non-controllable",
     "desc": "Rain, storm or heavy wind",
     "pattern": r"\brain|\bstorm|\bstrom\b|heavy wind"},
    {"key": "Wet ground", "weather": "RW", "lcm": "weather", "owner": "Mine planning",
     "desc": "Slippery / muddy ground after rain",
     "pattern": r"slipp|mudd|\bdew\b|\bwet\b|water ?logg"},
    {"key": "Illumination", "owner": "Electrical",
     "desc": "Poor lighting at faces and dumps",
     "pattern": r"illuminat|lighting|poor light"},
    {"key": "Equipment B/D", "owner": "Maintenance",
     "desc": "Excavator / tipper / dozer breakdown, HSD",
     "pattern": r"b/ ?d\b|break ?d|breackdown|take air|\bstuck\b|\bhsd\b|starting problem"},
    {"key": "Fleet / Manpower", "owner": "Contractor management",
     "desc": "Tipper, LMV, operator or driver shortage; late start",
     "pattern": (r"tipper short|shortage of tipper|tippers? (?:un)?availab|tipper unavailab|\blmv\b|"
                 r"operator|driver|\bstaff|absent|strike|late (?:com|arriv|report|start)|"
                 r"not avail|not avaliab|unavailab|job allocation|manpower (?:deploy|mobili)|changeover|"
                 r"only \d+ man tipper|prima (?:start|stop)|tippers? (?:started|idle)")},
    {"key": "Dump / Haul road", "owner": "Mine planning",
     "desc": "Dump jam / congestion, long reverse, narrow or blocked road",
     "pattern": r"dump|\bjam|congest|long reverse|haul ?road|narrow|road (?:clean|mainten)|unloading"},
    {"key": "Planned break", "lcm": "non_controllable", "owner": "KAM - shift management",
     "desc": "Tiffin, snacks, tea break",
     "pattern": r"tiffin|tiffine|snack|sancks|\btea\b|break\b"},
]
OTHER = {"key": "Other", "owner": "-", "desc": "A remark that names none of the above"}
UNREPORTED = {"key": "Unreported", "owner": "KAM - reporting", "desc": "Below benchmark with no remark recorded"}
_COMPILED = [(c, re.compile(c["pattern"], re.I)) for c in CAUSES]
# How each cause is valued against the LCM. "weather" shares the LCM head
# "Rain & slippery problem"; "non_controllable" shares the LCM's other
# non-controllable heads (tiffin, safety talk, PM, blasting, restriction);
# everything else -- Other and Unreported included -- is controllable.
LCM_CLASS = {c["key"]: c.get("lcm", "controllable") for c in CAUSES}
# The LCM loss column whose value is the weather loss.
LCM_WEATHER_COLUMN = "rain_slippery"


def classify(remark: str | None) -> str:
    """The cause an hour's remark names, or '' for no remark."""
    r = (remark or "").strip()
    if not r:
        return ""
    for c, rx in _COMPILED:
        if rx.search(r):
            return c["key"]
    return OTHER["key"]


def _is_weather(cause: str, mode: str) -> bool:
    if cause == "Rain":
        return True
    return mode == "RW" and cause == "Wet ground"


def _kam_name(raw: str | None) -> str | None:
    """'SIBA  MOHANTA' and 'Siba Mohanta' are one person."""
    s = re.sub(r"\s+", " ", (raw or "")).strip(" .,-")
    if not s:
        return None
    return " ".join(w[:1].upper() + w[1:].lower() if not re.search(r"\d", w) else w for w in s.split(" "))


# ── reading ─────────────────────────────────────────────────────────────────
def _rows(pg: Session, sql: str, params: dict | None = None) -> list[dict]:
    return [dict(r._mapping) for r in pg.execute(text(sql), params or {})]


def _slots(pg: Session) -> list[dict]:
    return _rows(pg, """
        SELECT slot_code, label, start_time, end_time, shift_group, sort_order
          FROM minehub.mines_hourly_slot WHERE is_active ORDER BY sort_order""")


def data_range(pg: Session) -> dict:
    r = _rows(pg, """
        SELECT min(d) AS first, max(d) AS last FROM (
            SELECT report_date AS d FROM minehub.mines_hourly_trip
            UNION ALL SELECT report_date FROM minehub.mines_hourly_note) x""")[0]
    return {"first": r["first"].isoformat() if r["first"] else None,
            "last": r["last"].isoformat() if r["last"] else None}


_LCM_CACHE: dict[tuple, tuple[float, dict]] = {}
# The LCM reads the shift logs, the plan and SAP for the window (~10 s), and
# moves only as those are filed, so it is held for half an hour.
_LCM_TTL = 30 * 60


def _lakh(rupees: float | None) -> float | None:
    return None if rupees is None else round(float(rupees) / 1e5, 2)


def _lcm_figures(db: Session | None, fd: date, td: date) -> dict:
    """The LCM's own loss figures for the window, in rupees lakh.

    Read through the LCM service itself, so this page and the LCM page answer
    one window with one number. Nothing here is computed from trips.
    """
    key = (fd, td)
    hit = _LCM_CACHE.get(key)
    if hit and time.time() - hit[0] < _LCM_TTL:
        return hit[1]
    try:
        from app.services import lcm
        if db is None:
            raise RuntimeError("the planning database is not configured")
        base = lcm.get_lcm(db, fd, td)
        struct = lcm.get_loss_structure(db, fd, td)
        t, root, c = base["totals"], struct["root"], base["costing"]
        if c.get("weighted_rate") is None or t.get("loss_amount") is None:
            raise RuntimeError(f"the LCM has no IBM rate for this period ({c.get('status') or 'no rate'})")
        heads = [{"label": h["loss_description"], "type": h["loss_type"], "column": h["column"],
                  "value": h["value_lacs"]}
                 for h in root["loss_heads"] if h.get("column") and h.get("value_lacs")]
        weather = next((h for h in heads if h["column"] == LCM_WEATHER_COLUMN), None)
        out = {
            "status": "ok", "error": None,
            "total": _lakh(t["loss_amount"]),
            "ore_loss_mt": base["basis"]["ore_deviation"],
            "rate": c.get("weighted_rate"), "rate_source": c.get("source"),
            "rate_period": c.get("rate_period"), "rate_stale": c.get("rate_is_stale"),
            "weather": weather["value"] if weather else 0.0,
            "weather_head": weather["label"] if weather else None,
            "cob": (root.get("cob") or {}).get("value_lacs"),
            "bases": {
                "cards": {"label": "LCM headline cards",
                          "c": _lakh(t["controllable_loss_amount"]),
                          "n": _lakh(t["non_controllable_loss_amount"])},
                "matrix": {"label": "LCM loss-head rows",
                           "c": root["controllable"]["value_lacs"],
                           "n": root["non_controllable"]["value_lacs"]},
            },
            "heads": heads,
        }
    except Exception as e:   # an LCM that cannot be read leaves rupees blank, never invented
        logger.warning("hourly MIS: LCM unavailable: %s", e)
        out = {"status": "unavailable", "error": str(e), "total": None, "bases": {}, "heads": [],
               "weather": None, "weather_head": None, "cob": None, "ore_loss_mt": None,
               "rate": None, "rate_source": None, "rate_period": None, "rate_stale": None}
    # A failed read is not held: the rupees come back on the next load after the LCM does.
    if out["status"] == "ok":
        _LCM_CACHE[key] = (time.time(), out)
    return out


def _load(pg: Session, fd: date, td: date):
    trips = _rows(pg, """
        SELECT t.report_date AS d, t.slot_code, t.trips,
               mc.material_category_id AS cat_id, mc.code AS cat_code, mc.name AS cat_name,
               m.name AS material
          FROM minehub.mines_hourly_trip t
          JOIN minehub.mines_hourly_point p ON p.point_id = t.point_id
          JOIN minehub.material_category mc ON mc.material_category_id = p.material_category_id
          LEFT JOIN minehub.material m ON m.material_id = p.material_id
         WHERE t.report_date BETWEEN :fd AND :td""", {"fd": fd, "td": td})
    notes = _rows(pg, """
        SELECT report_date AS d, slot_code, remarks, kam
          FROM minehub.mines_hourly_note
         WHERE report_date BETWEEN :fd AND :td""", {"fd": fd, "td": td})
    return trips, notes


# ── the computation ─────────────────────────────────────────────────────────
def _r(v: float | None, dp: int = 2) -> float | None:
    return None if v is None else round(float(v), dp)


def _build_hours(slots: list[dict], trips: list[dict], notes: list[dict]):
    """One row per (day, hourly slot), the mid-day slots kept apart."""
    hourly = [s for s in slots if s["shift_group"] in SHIFTS]
    hourly.sort(key=lambda s: (SHIFTS.index(s["shift_group"]), s["sort_order"]))
    idx = {s["slot_code"]: i for i, s in enumerate(hourly)}
    shift_of = {s["slot_code"]: s["shift_group"] for s in slots}

    cats: dict[int, dict] = {}
    cell: dict[tuple, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    mid: dict[date, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    for t in trips:
        cats.setdefault(t["cat_id"], {"id": t["cat_id"], "code": t["cat_code"], "label": t["cat_name"],
                                       "materials": set()})
        if t["material"]:
            cats[t["cat_id"]]["materials"].add(t["material"])
        g = shift_of.get(t["slot_code"])
        if g == "MID":
            mid[t["d"]][t["cat_id"]] += int(t["trips"])
        elif g in SHIFTS:
            cell[(t["d"], t["slot_code"])][t["cat_id"]] += int(t["trips"])
    note = {(n["d"], n["slot_code"]): n for n in notes}

    days = sorted({k[0] for k in cell} | set(mid) | {k[0] for k in note})
    rows: list[dict] = []
    for d in days:
        last_kam: dict[str, str | None] = {}
        for s in hourly:
            n = note.get((d, s["slot_code"])) or {}
            g = s["shift_group"]
            kam = _kam_name(n.get("kam")) or last_kam.get(g)
            last_kam[g] = kam
            m = dict(cell.get((d, s["slot_code"]), {}))
            remark = (n.get("remarks") or "").strip() or None
            rows.append({"d": d, "h": idx[s["slot_code"]], "slot": s["slot_code"], "s": g,
                         "kam": kam, "m": m, "t": sum(m.values()),
                         "remark": remark, "cause": classify(remark)})
    # A shift with no KAM written on any hour is shown as such, not dropped.
    for r in rows:
        if not r["kam"]:
            r["kam"] = "Not recorded"
    return hourly, rows, mid, days, cats


def _bench(rows: list[dict], excluded) -> dict[str, float]:
    """Mine-average trips per evaluated hour, per shift."""
    out: dict[str, float] = {}
    for s in SHIFTS:
        a = [x["t"] for x in rows if x["s"] == s and not excluded(x)]
        out[s] = (sum(a) / len(a)) if a else 0.0
    return out


def _view(rows: list[dict], days: list[date], mid: dict, mode: str, cats: dict,
          bench_r: dict[str, float]) -> dict:
    wx = lambda x: _is_weather(x["cause"], mode)   # noqa: E731
    ev = [x for x in rows if not wx(x)]

    bench = _bench(rows, wx)
    mine_rate = (sum(x["t"] for x in ev) / len(ev)) if ev else 0.0

    # ── KAMs ──
    K: dict[str, dict] = {}
    for x in rows:
        o = K.setdefault(x["kam"], {"kam": x["kam"], "all": 0, "wx": 0, "rain": 0, "hrs": 0, "t": 0,
                                    "exp": 0.0, "idle": 0, "low": 0, "low_rep": 0, "ore": 0, "inst": {}})
        o["all"] += 1
        key = (x["d"], x["s"])
        inst = o["inst"].setdefault(key, {"d": x["d"], "s": x["s"], "t": 0, "e": 0.0, "n": 0})
        if wx(x):
            o["wx"] += 1
            o["rain"] += x["cause"] == "Rain"
            continue
        b = bench[x["s"]]
        o["hrs"] += 1
        o["t"] += x["t"]
        o["exp"] += b
        o["ore"] += sum(v for c, v in x["m"].items() if cats.get(c, {}).get("code") == "ORE")
        inst["t"] += x["t"]
        inst["e"] += b
        inst["n"] += 1
        if x["t"] == 0:
            o["idle"] += 1
        if x["t"] < LOW_FRACTION * b:
            o["low"] += 1
            if x["remark"]:
                o["low_rep"] += 1

    kams: list[dict] = []
    for o in K.values():
        ins = list(o["inst"].values())
        rated = [i for i in ins if i["n"] >= MIN_RATED_HOURS and i["e"] > 0]
        pi = o["t"] / o["exp"] if o["exp"] else 0.0
        cons = (sum(1 for i in rated if i["t"] / i["e"] >= BELOW) / len(rated)) if rated else 0.0
        idle_p = o["idle"] / o["hrs"] if o["hrs"] else 0.0
        rep = o["low_rep"] / o["low"] if o["low"] else 1.0
        score = 50 * min(pi / 1.2, 1) + 20 * cons + 15 * (1 - idle_p) + 15 * rep
        rating = "good" if score >= 75 and pi >= 1 else "ok" if score >= 60 else "poor"
        outcomes = {"above": 0, "at": 0, "below": 0, "washed": 0}
        for i in ins:
            if i["n"] < MIN_RATED_HOURS or not i["e"]:
                outcomes["washed"] += 1
            else:
                p = i["t"] / i["e"]
                outcomes["above" if p >= ABOVE else "at" if p >= BELOW else "below"] += 1
        kams.append({
            "kam": o["kam"], "shifts": len(ins),
            "shift_mix": {s: sum(1 for i in ins if i["s"] == s) for s in SHIFTS},
            "hours_on_duty": o["all"], "weather_hours": o["wx"], "rain_hours": o["rain"],
            "evaluated_hours": o["hrs"], "trips": o["t"], "ore_trips": o["ore"],
            "trips_per_hour": _r(o["t"] / o["hrs"] if o["hrs"] else 0.0),
            "index": _r(pi, 3), "consistency": _r(cons, 3), "idle_share": _r(idle_p, 3),
            "reason_logged": _r(rep, 3), "score": _r(score, 1), "rating": rating,
            "rated_shifts": len(rated), "outcomes": outcomes,
            "small_sample": len(ins) < 6,
        })
    kams.sort(key=lambda k: -k["score"])

    # ── weekly trend per KAM ──
    weeks: list[dict] = []
    if days:
        start = days[0]
        while start <= days[-1]:
            end = min(start + timedelta(days=WEEK_DAYS - 1), days[-1])
            weeks.append({"from": start.isoformat(), "to": end.isoformat()})
            start = end + timedelta(days=1)
    for k in kams:
        prev = None
        cells = []
        for w in weeks:
            wf, wt = date.fromisoformat(w["from"]), date.fromisoformat(w["to"])
            tt = ee = 0.0
            sh = set()
            for x in ev:
                if x["kam"] == k["kam"] and wf <= x["d"] <= wt:
                    tt += x["t"]
                    ee += bench[x["s"]]
                    sh.add((x["d"], x["s"]))
            if not ee:
                cells.append(None)
                continue
            p = tt / ee
            move = None if prev is None else ("up" if p > prev + TREND_EPS else "down" if p < prev - TREND_EPS else "flat")
            prev = p
            cells.append({"index": _r(p, 3), "shifts": len(sh), "move": move})
        k["weeks"] = cells

    # ── shifts ──
    shifts = []
    for s in SHIFTS:
        a = [x for x in rows if x["s"] == s]
        e = [x for x in ev if x["s"] == s]
        per: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for x in e:
            per[x["kam"]][0] += x["t"]
            per[x["kam"]][1] += 1
        best = sorted(((k, v[0] / v[1]) for k, v in per.items() if v[1] >= BEST_MIN_HOURS and k != "Not recorded"),
                      key=lambda kv: -kv[1])
        shifts.append({"shift": s, "trips": sum(x["t"] for x in a), "hours": len(a),
                       "rain_hours": sum(1 for x in a if x["cause"] == "Rain"),
                       "weather_hours": sum(1 for x in a if wx(x)),
                       "rate": _r(bench[s]),
                       # Not due to RAIN, in both views: a wet-ground hour with
                       # no trips is still an idle hour somebody can act on.
                       "idle_hours": sum(1 for x in a if x["t"] == 0 and x["cause"] != "Rain"),
                       "best_kam": best[0][0] if best else None,
                       "best_rate": _r(best[0][1]) if best else None})
    ab = [r["rate"] for r in shifts if r["shift"] in ("A", "B") and r["rate"]]
    c_rate = next((r["rate"] for r in shifts if r["shift"] == "C"), None)
    night_gap = _r((1 - c_rate / (sum(ab) / len(ab))) * 100, 1) if ab and c_rate is not None and sum(ab) else None

    # ── hourly profile (clock-hour average over evaluated hours) ──
    prof = []
    for h in sorted({x["h"] for x in rows}):
        a = [x["t"] for x in ev if x["h"] == h]
        prof.append({"h": h, "avg": _r(sum(a) / len(a)) if a else None, "n": len(a)})

    # ── KPIs ──
    cat_tot: dict[int, int] = defaultdict(int)
    for x in rows:
        for c, v in x["m"].items():
            cat_tot[c] += v
    for d, m in mid.items():
        for c, v in m.items():
            cat_tot[c] += v
    total = sum(cat_tot.values())
    rain_h = [x for x in rows if x["cause"] == "Rain"]
    wet_h = [x for x in rows if x["cause"] == "Wet ground"]
    kpi = {
        "total_trips": total, "days": len(days),
        "per_day": _r(total / len(days), 1) if days else None,
        "by_category": {str(c): v for c, v in cat_tot.items()},
        "mine_rate": _r(mine_rate), "rain_hours": len(rain_h), "wet_hours": len(wet_h),
        "hours": len(rows),
        # Against the RAIN-excluded benchmark in both views: the weather
        # toggle changes the KAM rating, not what was lost.
        "rain_trips_lost": _r(sum(max(0.0, bench_r[x["s"]] - x["t"]) for x in rain_h), 0),
        "wet_avg_rate": _r(sum(x["t"] for x in wet_h) / len(wet_h)) if wet_h else None,
        "idle_hours": sum(1 for x in rows if x["t"] == 0 and x["cause"] != "Rain"),
    }

    return {"benchmark": {s: _r(v) for s, v in bench.items()}, "kpi": kpi, "kams": kams,
            "weeks": weeks, "shifts": shifts, "night_gap_pct": night_gap, "hour_profile": prof}


def _foot(vals: list[float], total: float, dp: int) -> list[float]:
    """Round shares so they add to the rounded total exactly (largest remainder).

    The IMS sheet's rounding, so every printed column foots to the LCM figure
    printed under it."""
    k = 10 ** dp
    t = math.floor(total * k + 0.5)
    s = sum(vals) or 1.0
    raw = [v / s * t for v in vals]
    out = [math.floor(v) for v in raw]
    rem = t - sum(out)
    for i in sorted(range(len(raw)), key=lambda i: -(raw[i] - out[i]))[:max(rem, 0)]:
        out[i] += 1
    return [v / k for v in out]


LOSS_KINDS = ("controllable", "non_controllable", "weather")


def _loss(rows: list[dict], days: list[date], bench_r: dict[str, float], lcm: dict) -> dict:
    """Trips lost and the LCM's rupee loss, hour by hour — "LCM matched".

    The same in both weather views (the toggle changes KAM rating only):
      shortfall(hour) = rain-excluded shift benchmark - trips, floor 0, for
                        every hour, weather hours included;
      a rain or wet-ground hour shares the LCM head "Rain & slippery problem"
                        in proportion to its shortfall;
      every other hour shares the LCM controllable value, and the rest of the
                        LCM total, in proportion to its shortfall.
    So the rupees always add to the LCM Total Loss Value; the hourly form only
    decides where in the day and the shift it fell."""
    H = []
    for x in rows:
        gap = max(0.0, bench_r[x["s"]] - x["t"])
        cause = x["cause"] or "Unreported"
        H.append({"x": x, "gap": gap, "cause": cause,
                  "kind": LCM_CLASS.get(cause, "controllable"),
                  "weather": LCM_CLASS.get(cause) == "weather"})
    WG = sum(h["gap"] for h in H if h["weather"])
    DG = sum(h["gap"] for h in H if not h["weather"])
    all_gap = WG + DG

    ok = lcm.get("status") == "ok" and lcm.get("total") is not None
    T = lcm.get("total") or 0.0
    W = lcm.get("weather") or 0.0
    bases = lcm.get("bases") or {}
    for h in H:
        if not ok:
            h["val"] = None
            continue
        h["val"] = (h["gap"] * W / WG if WG else 0.0) if h["weather"] else (h["gap"] * (T - W) / DG if DG else 0.0)

    # ── shifts ──
    sg = _foot([sum(h["gap"] for h in H if h["x"]["s"] == s) for s in SHIFTS], all_gap, 0)
    sv = _foot([sum(h["val"] for h in H if h["x"]["s"] == s) for s in SHIFTS], T, 2) if ok else [None] * 3
    split = {}
    for b, L in bases.items():
        if not ok or L.get("c") is None:
            continue
        sc = _foot([sum(h["gap"] * L["c"] / DG for h in H if h["x"]["s"] == s and not h["weather"]) if DG else 0.0
                    for s in SHIFTS], L["c"], 2)
        split[b] = [{"c": c, "n": round(v - c, 2)} for c, v in zip(sc, sv)]
    shifts = []
    for i, s in enumerate(SHIFTS):
        hs = [h for h in H if h["x"]["s"] == s]
        top = sorted((h for h in hs if h["gap"] > 0), key=lambda h: -h["gap"])[:10]
        shifts.append({
            "shift": s, "trips_lost": int(sg[i]), "hours": len(hs),
            "hours_below": sum(1 for h in hs if h["gap"] > 0),
            "value": sv[i], "share": _r(sv[i] / T, 4) if ok and T else None,
            "split": {b: v[i] for b, v in split.items()},
            "top_hours": [{"d": h["x"]["d"].isoformat(), "h": h["x"]["h"], "kam": h["x"]["kam"],
                           "cause": h["cause"], "gap": _r(h["gap"], 1),
                           "value": _r(h["val"], 2) if ok else None} for h in top],
        })

    # ── causes ──
    g: dict[str, dict] = {}
    for h in H:
        if h["gap"] <= 0:
            continue
        o = g.setdefault(h["cause"], {"cause": h["cause"], "kind": h["kind"], "hours": 0, "gap": 0.0})
        o["hours"] += 1
        o["gap"] += h["gap"]
    meta = {c["key"]: c for c in CAUSES + [OTHER, UNREPORTED]}
    causes = sorted(g.values(), key=lambda o: (LOSS_KINDS.index(o["kind"]), o["cause"] == "Rain", -o["gap"]))
    for o in causes:
        o["trips"] = int(math.floor(o["gap"] + 0.5))
        o["gap"] = _r(o["gap"], 1)
        o["owner"] = meta.get(o["cause"], {}).get("owner", "-")
        o["desc"] = meta.get(o["cause"], {}).get("desc", o["cause"])
        o["value"] = {}
    # Each kind's pot of the LCM value, shared by whole trips lost.
    for b, L in bases.items():
        if not ok or L.get("c") is None:
            continue
        pots = {"weather": W, "controllable": L["c"], "non_controllable": T - L["c"] - W}
        for kind, pot in pots.items():
            grp = [o for o in causes if o["kind"] == kind]
            for o, v in zip(grp, _foot([o["trips"] for o in grp], pot, 2) if grp else []):
                o["value"][b] = v

    return {
        "status": lcm.get("status"), "error": lcm.get("error"),
        "lcm": {k: v for k, v in lcm.items() if k not in ("status", "error")},
        "trips_short": int(sum(sg)), "hours_below": sum(s["hours_below"] for s in shifts),
        "weather_gap": _r(WG, 1), "other_gap": _r(DG, 1),
        "per_day": _r(T / len(days), 2) if ok and days else None,
        "shifts": shifts, "causes": causes,
    }


def _insights(v: dict, alt: dict, day_tot: list[dict], hours: list[dict], loss: dict) -> list[dict]:
    """Plain sentences derived from the view, the way the IMS report closes."""
    out: list[dict] = []
    ks = [k for k in v["kams"] if k["kam"] != "Not recorded"]
    if ks:
        top = ks[0]
        sec = ks[1] if len(ks) > 1 else None
        out.append({"tone": "good", "text": f"{top['kam']} leads with index {top['index']:.2f} "
                    f"({top['trips_per_hour']:.1f} trips/h, {round(100 * top['consistency'])}% consistent shifts)"
                    + (f", followed by {sec['kam']} ({sec['index']:.2f})." if sec else ".")})
        mid = [k for k in ks if k["rating"] == "ok"]
        if mid:
            out.append({"tone": "warn", "text": "At mine-average level: " + "; ".join(
                f"{k['kam']} ({round(100 * k['idle_share'])}% idle hours, {round(100 * k['reason_logged'])}% of low hours explained)"
                for k in mid) + "."})
        low = ks[-1]
        if low["rating"] == "poor":
            out.append({"tone": "crit", "text": f"{low['kam']} needs improvement: index {low['index']:.2f}, "
                        f"{round(100 * low['idle_share'])}% zero-trip hours, {round(100 * low['reason_logged'])}% of low hours explained"
                        + (f" (small sample: {low['shifts']} shifts)" if low["small_sample"] else "") + "."})
    k = v["kpi"]
    if k["rain_hours"]:
        rainy = [d for d in day_tot if d["rain_hours"]]
        worst = sorted(rainy, key=lambda d: -d["rain_hours"])[:3]
        out.append({"tone": "info", "text": f"Rain removed {k['rain_hours']} h (about {int(k['rain_trips_lost'] or 0)} trips) — "
                    + ", ".join(f"{d['d'][8:10]}/{d['d'][5:7]}: {d['rain_hours']} h" for d in worst)
                    + ". These hours carry zero weight in KAM ratings."})
    if k["wet_hours"]:
        same = [x["kam"] for x in v["kams"]] == [x["kam"] for x in alt["kams"]]
        rate = k["wet_avg_rate"] or 0
        verdict = "at or above the mine average, so slippery ground was largely managed" if rate >= k["mine_rate"] else "below the mine average, so wet ground did cost trips"
        out.append({"tone": "info", "text": f"Wet-ground hours averaged {rate:.1f} trips/h against a mine average of "
                    f"{k['mine_rate']:.1f} — {verdict}. "
                    + ("The KAM ranking is identical under both weather allowances." if same else
                       "The KAM ranking changes when wet-ground hours are also excluded — review both views.")})
    ctrl = [c for c in loss["causes"] if c["kind"] == "controllable" and c["cause"] != "Unreported"]
    unrep = next((c for c in loss["causes"] if c["cause"] == "Unreported"), None)
    if ctrl:
        t = f"Largest recorded controllable loss: {ctrl[0]['cause']} (about {ctrl[0]['trips']:,} trips, {ctrl[0]['hours']} h)"
        if len(ctrl) > 1:
            t += f", then {ctrl[1]['cause']} (about {ctrl[1]['trips']:,})"
        out.append({"tone": "warn", "text": (f"{unrep['hours']} below-benchmark hours had no reason recorded "
                                              f"(about {unrep['trips']:,} trips). " if unrep else "") + t + "."})
    heads = sorted((h for h in loss["lcm"].get("heads", []) if h["type"] == "Controllable"), key=lambda h: -h["value"])[:2]
    if len(heads) == 2:
        out.append({"tone": "warn", "text": f"The LCM's two largest controllable heads are {heads[0]['label']} "
                    f"(₹{heads[0]['value']:,.2f} L) and {heads[1]['label']} (₹{heads[1]['value']:,.2f} L). "
                    "Hourly remarks should name these so both reports agree on cause."})
    prof = [p for p in v["hour_profile"] if p["avg"] is not None]
    if prof and v["night_gap_pct"] is not None:
        weakest = min(prof, key=lambda p: p["avg"])
        lab = next((h["label"] for h in hours if h["h"] == weakest["h"]), "")
        out.append({"tone": "info", "text": f"Night shift C runs {v['night_gap_pct']:.0f}% "
                    f"{'below' if v['night_gap_pct'] >= 0 else 'above'} A/B; the weakest clock hour is {lab} "
                    f"({weakest['avg']:.1f} trips/h)."})
    return out


_CACHE: dict[tuple, tuple[float, tuple, dict]] = {}
_TTL = 300


def _stamp(pg: Session, fd: date, td: date) -> tuple:
    """Changes whenever the form's data for the window does, so a save shows at
    once. Read from the data, not cleared on save: the API runs more than one
    worker and a save reaches only one of them. The counts catch a cleared cell,
    which leaves no updated_at behind."""
    r = _rows(pg, """
        SELECT (SELECT count(*) FROM minehub.mines_hourly_trip WHERE report_date BETWEEN :fd AND :td) AS tn,
               (SELECT max(updated_at) FROM minehub.mines_hourly_trip WHERE report_date BETWEEN :fd AND :td) AS tu,
               (SELECT sum(trips) FROM minehub.mines_hourly_trip WHERE report_date BETWEEN :fd AND :td) AS ts,
               (SELECT count(*) FROM minehub.mines_hourly_note WHERE report_date BETWEEN :fd AND :td) AS nn,
               (SELECT max(updated_at) FROM minehub.mines_hourly_note WHERE report_date BETWEEN :fd AND :td) AS nu,
               (SELECT max(updated_at) FROM minehub.mines_hourly_point) AS pu""", {"fd": fd, "td": td})[0]
    return tuple(r.values())


def get_dashboard(pg: Session, db: Session | None, fd: date, td: date) -> dict:
    key = (fd, td)
    stamp = _stamp(pg, fd, td)
    hit = _CACHE.get(key)
    if hit and hit[1] == stamp and time.time() - hit[0] < _TTL:
        return hit[2]

    slots = _slots(pg)
    trips, notes = _load(pg, fd, td)
    hourly, rows, mid, days, cats = _build_hours(slots, trips, notes)

    lcm = _lcm_figures(db, fd, td) if rows else {"status": "no_data", "error": None}

    cat_tot: dict[int, int] = defaultdict(int)
    for x in rows:
        for c, v in x["m"].items():
            cat_tot[c] += v
    for m in mid.values():
        for c, v in m.items():
            cat_tot[c] += v

    hours_meta = [{"h": i, "slot": s["slot_code"], "label": s["start_time"].strftime("%H:%M"),
                   "shift": s["shift_group"]} for i, s in enumerate(hourly)]
    shift_win = {}
    for s in SHIFTS:
        ss = [x for x in hourly if x["shift_group"] == s]
        if ss:
            shift_win[s] = f"{ss[0]['start_time'].strftime('%H:%M')}–{ss[-1]['end_time'].strftime('%H:%M')}"

    day_tot = []
    for d in days:
        dr = [x for x in rows if x["d"] == d]
        by: dict[int, int] = defaultdict(int)
        for x in dr:
            for c, v in x["m"].items():
                by[c] += v
        for c, v in mid.get(d, {}).items():
            by[c] += v
        kam_by_shift = {}
        for s in SHIFTS:
            ks = [x["kam"] for x in dr if x["s"] == s]
            kam_by_shift[s] = max(set(ks), key=ks.count) if ks else None
        day_tot.append({"d": d.isoformat(), "total": sum(by.values()), "by_category": {str(c): v for c, v in by.items()},
                        "mid": sum(mid.get(d, {}).values()),
                        "rain_hours": sum(1 for x in dr if x["cause"] == "Rain"),
                        "wet_hours": sum(1 for x in dr if x["cause"] == "Wet ground"),
                        "shift_trips": {s: sum(x["t"] for x in dr if x["s"] == s) for s in SHIFTS},
                        "kams": kam_by_shift})

    # The rain-excluded benchmark: what every loss figure is measured against,
    # whichever weather view the KAM rating is read in.
    bench_r = _bench(rows, lambda x: _is_weather(x["cause"], "R"))
    loss = _loss(rows, days, bench_r, lcm)
    views = {m: _view(rows, days, mid, m, cats, bench_r) for m in ("R", "RW")}
    for m, alt in (("R", "RW"), ("RW", "R")):
        views[m]["insights"] = _insights(views[m], views[alt], day_tot, hours_meta, loss)

    out = {
        "from_date": fd.isoformat(), "to_date": td.isoformat(),
        "data_range": data_range(pg),
        "has_data": bool(rows),
        "days": [d.isoformat() for d in days],
        "categories": [{"id": c["id"], "code": c["code"], "label": c["label"],
                        "materials": sorted(c["materials"]), "trips": cat_tot.get(c["id"], 0)}
                       for c in sorted(cats.values(), key=lambda c: -cat_tot.get(c["id"], 0))],
        "hours": hours_meta,
        "shift_windows": shift_win,
        "hour_rows": [{"d": x["d"].isoformat(), "h": x["h"], "s": x["s"], "kam": x["kam"], "t": x["t"],
                       "m": {str(c): v for c, v in x["m"].items()}, "cause": x["cause"], "remark": x["remark"]}
                      for x in rows],
        "day_totals": day_tot,
        "loss": loss,
        "method": {
            "min_rated_hours": MIN_RATED_HOURS, "above": ABOVE, "below": BELOW,
            "low_fraction": LOW_FRACTION, "best_min_hours": BEST_MIN_HOURS, "week_days": WEEK_DAYS,
            "trend_eps": TREND_EPS,
            "causes": [{"key": c["key"], "owner": c["owner"], "desc": c["desc"],
                        "weather": c.get("weather"), "kind": LCM_CLASS[c["key"]]} for c in CAUSES]
                      + [{"key": OTHER["key"], "owner": OTHER["owner"], "desc": OTHER["desc"], "weather": None,
                          "kind": "controllable"}],
        },
        "views": views,
    }
    if lcm.get("status") != "unavailable":
        _CACHE[key] = (time.time(), stamp, out)
    return out
