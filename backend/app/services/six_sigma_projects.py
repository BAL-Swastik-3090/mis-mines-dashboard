"""Six Sigma project portfolio — the mines' answer to the plant's project trend table.

WHAT IT DOES. Builds every measurable "Y" the portal can trend month by month,
judges each against a target derived from the data, and asks BAL-AI (Qwen) which
of them deserve a Six Sigma project, at which belt, led by which KAM. The page
then shows one row per project with its baseline, target, last month, this
month, a 12-month trend line and its status — the same layout as the plant's
running-project tracker.

READ-ONLY, NO TABLE OF ITS OWN. Every figure comes from the services the main
Six Sigma page already uses (six_sigma.py), so the two can never disagree:

    production / despatch / platform KPIs   activity attainment % per month
    lcm (Lost Cost Matrix)                  Rs lakh lost per loss head per month,
                                            its owner KAM, function, standing action
    oee                                     excavator OEE, availability, breakdown time %
    quality_e2e + monthly excavation plan   despatched Cr2O3 per grade vs plan minimum
    cob + COB plan                          concentrate Cr2O3 vs plan
    amira (AMIRA Accounting)                contained chromium lost between stages, valued
                                            as FeCr contribution forgone (company profit)
    lcm_settings                            the KAM tree: role, owner, parent, the KAM master

THE AI CHOOSES AND WORDS; IT NEVER SUPPLIES A NUMBER. Qwen is given the computed
candidates and the KAM roster and returns, per project: which candidate, a title,
a belt, a leader ROLE from the roster, the main constraint and why. Every figure
on the row (baseline, targets, trend, gain, status) is computed here. A candidate
or role the model invents is dropped. With no model reachable the page still
works: candidates are ranked by Rs at stake and gap, and the page says the AI
did not run.

TARGETS ARE A METHOD, NOT A FIGURE. "Entitlement" is the best the data says is
reachable: the plan (100%) for an attainment, the SOP target where the portal
holds one, otherwise the best demonstrated month (BoB). The long-term [LT]
target is the entitlement; the short-term [ST] target closes half the gap from
the baseline to it — the same half-gap rule the SMART goal on the Define tab
uses. A loss head's entitlement is never set looser than halving it.

SAVINGS, STEP BY STEP. Every project with a rupee value carries the same
ladder, each rung computed from its own trend:
    Identified  baseline -> [LT] target, Rs L / month   (Define)
    Committed   baseline -> [ST] target                  (the charter's promise)
    Realised    baseline -> the status month's actual    (Improve)
    Sustained   Realised, once [ST] has held for GOAL_SUSTAIN_MONTHS complete
                months running                          (Control)
Only CONTROLLABLE losses carry money: the LCM loss heads the matrix classes
controllable, and AMIRA's chromium stage losses. Non-controllable heads (rain,
for one) are not candidates, and attainment rows carry no rupee value, since an
attainment gap prices every tonne not mined, whatever the cause.

KAM LINES. The Chief of Mines is the champion; the node under the Chief that
the project falls in is the 1st-line KAM; the node or loss-head KAM under that
is the 2nd-line KAM. All from the LCM accountability tree and KAM master.

SLOW TO BUILD, SO IT BUILDS IN THE BACKGROUND. Twelve months of the Lost Cost
Matrix take a couple of minutes the first time. The first request starts a job
and returns its progress; the page polls. Complete months are cached for hours
(they no longer change), the running month for minutes.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import pickle
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from app.database import SessionLocal
from app.services import cob as cob_svc
from app.services import six_sigma as ss
from app.services import six_sigma_sources as src

log = logging.getLogger(__name__)

# ── Method conventions (reported to the page in `config`) ────────────────────
TREND_MONTHS = 12            # complete months in the trend, before the running month
GAP_CLOSE = ss.GOAL_GAP_CLOSE  # [ST] closes this share of the gap to entitlement
LOSS_CUT = ss.GOAL_LOSS_CUT    # a loss head's entitlement is at least this cut
MIN_MONTHS = 3               # a candidate needs this many months with a value
MIN_STATUS_DAYS = 7          # the running month judges status only after this many days;
                             # before that the last complete month does
MAX_PROJECTS = 15            # most rows the AI may propose
BELTS = ("Black Belt", "Green Belt", "Kaizen")
LCM_PARETO = 0.8             # controllable LCM loss heads carrying this share of the
                             # committed rupees are always in the portfolio (the vital few)
LCM_MAX_FIXED = 10           # ...but never more than this many of the MAX_PROJECTS rows

_WORKERS = 3                 # MySQL sessions held at once while building
_CACHE_DONE_SECONDS = 6 * 3600   # a complete month
_CACHE_OPEN_SECONDS = 20 * 60    # the running month
_RESULT_SECONDS = 6 * 3600       # an assembled portfolio (AI answer included)
_AI_TIMEOUT = 150

SUSTAIN_MONTHS = ss.GOAL_SUSTAIN_MONTHS   # Control: [ST] held this many months running
# AMIRA stages that RESTATE a loss another stage already counts. The COB chain's
# own note: "Tailings restates that same loss by a second route and must not
# be added to it." Matched on the stage key AMIRA itself returns.
AMIRA_RESTATED = ("cob_tailings",)

_f, _r = ss._f, ss._r


# ── months ───────────────────────────────────────────────────────────────────
def _add_months(d: date, n: int) -> date:
    k = d.year * 12 + d.month - 1 + n
    return date(k // 12, k % 12 + 1, 1)


def _windows(td: date) -> list[dict]:
    """TREND_MONTHS complete months, then the month of td up to td."""
    cur = date(td.year, td.month, 1)
    out = []
    for i in range(TREND_MONTHS, 0, -1):
        s = _add_months(cur, -i)
        e = _add_months(s, 1) - timedelta(days=1)
        out.append({"key": s.strftime("%Y-%m"), "label": s.strftime("%b-%y"), "from": s, "to": e, "open": False})
    full = td == _add_months(cur, 1) - timedelta(days=1)
    out.append({"key": cur.strftime("%Y-%m"), "label": cur.strftime("%b-%y") + ("" if full else " MTD"),
                "from": cur, "to": td, "open": not full})
    return out


# ── disk copy of the caches ──────────────────────────────────────────────────
# Complete months and finished portfolios are also kept on local disk (a temp
# folder, not the database), so a restart -- or a second worker -- opens the
# portfolio at once instead of rebuilding twelve months of the LCM. Same expiry
# as in memory. The file names carry a tag of this code, so a deployment that
# changes the method never serves a portfolio the old code built.
_DISK = Path(os.getenv("SIX_SIGMA_CACHE_DIR") or (Path(tempfile.gettempdir()) / "mines_six_sigma_cache"))
_CODE_TAG = hashlib.md5(b"".join(
    (Path(__file__).parent / f).read_bytes() for f in ("six_sigma_projects.py", "six_sigma.py"))).hexdigest()[:10]


def _disk_get(name: str, ttl: float) -> tuple[float, Any] | None:
    """(age in seconds, value) if a fresh copy is on disk, else None."""
    try:
        p = _DISK / f"{_CODE_TAG}-{name}.pkl"
        age = time.time() - p.stat().st_mtime
        if age > ttl:
            return None
        with p.open("rb") as fh:
            return age, pickle.load(fh)
    except Exception:  # noqa: BLE001 -- no copy, or an unreadable one: build it
        return None


def _disk_put(name: str, val: Any) -> None:
    try:
        _DISK.mkdir(parents=True, exist_ok=True)
        p = _DISK / f"{_CODE_TAG}-{name}.pkl"
        tmp = p.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        with tmp.open("wb") as fh:
            pickle.dump(val, fh, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, p)          # readers never see a half-written file
    except Exception as exc:  # noqa: BLE001 -- a cache that cannot write is only slower
        log.debug("six sigma projects: disk cache not written: %s", exc)


# ── one month of figures ─────────────────────────────────────────────────────
_MONTH_CACHE: dict[tuple, tuple[float, dict]] = {}
_MONTH_LOCK = threading.Lock()


def _cached(kind: str, w: dict, fn) -> dict:
    key = (kind, w["from"], w["to"])
    done = not (w["open"] or w["to"] >= date.today())
    ttl = _CACHE_DONE_SECONDS if done else _CACHE_OPEN_SECONDS
    with _MONTH_LOCK:
        hit = _MONTH_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    name = f"m-{kind}-{w['from']}-{w['to']}"
    disk = _disk_get(name, ttl) if done else None
    if disk:
        age, val = disk
        with _MONTH_LOCK:
            _MONTH_CACHE[key] = (time.monotonic() - age, val)
        return val
    val = fn()
    with _MONTH_LOCK:
        _MONTH_CACHE[key] = (time.monotonic(), val)
    if done:
        _disk_put(name, val)
    return val


def _month_loss(w: dict) -> dict:
    """Rs per loss head from the Lost Cost Matrix, as the LCM page values it."""
    def run():
        with SessionLocal() as db:
            copq, heads, _sim = ss._copq(db, w["from"], w["to"])
        return {"attributed": bool(copq.get("attributed")), "rate": copq.get("rate"),
                "ore_lost_mt": copq.get("ore_lost_mt"),
                "heads": [{k: h.get(k) for k in ("label", "column", "controllable", "lakh", "ore_mt",
                                                 "owner", "function", "action", "role")} for h in heads]}
    return _cached("loss", w, run)


def _month_amira(w: dict) -> dict:
    """AMIRA Accounting for one month: Rs L contribution lost at each stage."""
    def run():
        from app.services.amira import get_amira_accounting
        with SessionLocal() as db:
            r = get_amira_accounting(db, w["from"], w["to"])
        chains = []
        for c in r.get("chains") or []:
            chains.append({"key": c.get("key"), "label": c.get("label"),
                           "stages": [{"key": st.get("key"), "label": st.get("label"),
                                       "against": st.get("loss_against"),
                                       "lakh": st.get("contribution_loss"),
                                       "cr_mt": st.get("chromium_loss")}
                                      for st in c.get("stages") or []]})
        return {"chains": chains, "rate_available": r.get("rate_available"),
                "rate_source": r.get("rate_source"),
                "contribution_per_mt_fecr": r.get("contribution_per_mt_fecr")}
    return _cached("amira", w, run)


def _month_ops(w: dict) -> dict:
    """Attainment, OEE, despatched grade and COB grade for one month."""
    def run():
        fd, td = w["from"], w["to"]
        out: dict[str, Any] = {}
        with SessionLocal() as db:
            for name, fn in (
                ("kpis", lambda: ss._kpis(db, fd, td)),
                ("oee", lambda: ss._oee(db, fd, td)),
                ("msa", lambda: ss._msa(db, fd, td)),
                ("grade_plan", lambda: src.grade_plan(db, fd, td)),
                ("cob_plan", lambda: src.cob_grade_plan(db, fd, td)),
                ("cob", lambda: cob_svc.get_cob_summary(db, fd, td)),
            ):
                try:
                    out[name] = fn()
                except Exception as exc:  # noqa: BLE001 — one source must not sink the month
                    db.rollback()
                    out[name] = None
                    out.setdefault("errors", []).append(f"{name}: {exc}")
        return {
            "kpis": [{k: x.get(k) for k in ("key", "label", "uom", "plan", "actual", "attainment")}
                     for x in out.get("kpis") or []],
            "fleet": ((out.get("oee") or {}).get("fleet") or {}),
            "grade": ((out.get("msa") or {}).get("grade_means") or {}),
            "grade_plan": {g["grade"]: g for g in out.get("grade_plan") or []},
            "cob_plan": out.get("cob_plan") or {},
            "cob": {k: (out.get("cob") or {}).get(k) for k in ("avg_input_cr2o3", "avg_output_cr2o3")},
            "errors": out.get("errors") or [],
        }
    return _cached("ops", w, run)


# ── candidates ───────────────────────────────────────────────────────────────
# Whether the newest window is itself a complete month (the period ends on a
# month's last day). Then it is a complete month like the others and counts in
# the baseline; only a running (MTD) month is held out.
_LAST_DONE = threading.local()


def _done(vals: list[float | None]) -> list[float | None]:
    return vals if getattr(_LAST_DONE, "on", False) else vals[:-1]


def _series_stats(vals: list[float | None], higher: bool) -> dict | None:
    """Baseline = mean of the complete months; BoB = best complete month."""
    done = [v for v in _done(vals) if v is not None]
    if len(done) < MIN_MONTHS:
        return None
    best = max(done) if higher else min(done)
    return {"baseline": sum(done) / len(done), "bob": best, "n": len(done),
            "last": vals[-2], "current": vals[-1]}


def _targets(baseline: float, entitlement: float, higher: bool) -> tuple[float, float]:
    """[ST] closes GAP_CLOSE of the gap to entitlement; [LT] is the entitlement."""
    gap = entitlement - baseline
    if (gap <= 0 and higher) or (gap >= 0 and not higher):
        return entitlement, entitlement       # already at or past it: hold the line
    return baseline + GAP_CLOSE * gap, entitlement


def _status(v: float | None, st: float, higher: bool) -> str:
    if v is None:
        return "No data"
    return "On target" if (v >= st if higher else v <= st) else "Off target"


def _slope(vals: list[float | None]) -> float | None:
    pts = [(i, v) for i, v in enumerate(_done(vals)) if v is not None]
    if len(pts) < MIN_MONTHS:
        return None
    n = len(pts)
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    den = sum((p[0] - mx) ** 2 for p in pts)
    return sum((p[0] - mx) * (p[1] - my) for p in pts) / den if den else 0.0


_USE_CURRENT = threading.local()


def _streak(vals: list[float | None], st: float, higher: bool) -> int:
    """Complete months running, newest first, that met the [ST] target."""
    n = 0
    for v in reversed(_done(vals)):
        if v is None or not (v >= st if higher else v <= st):
            break
        n += 1
    return n


def _candidate(key, family, label, uom, higher, vals, entitlement_fn, *, owner=None, function=None,
               action=None, controllable=None, value_fn=None, target_basis="", extra=None,
               role=None, value_source=None, overlaps=False) -> dict | None:
    st = _series_stats(vals, higher)
    if not st:
        return None
    ent, basis = entitlement_fn(st)
    if ent is None:
        return None
    t_st, t_lt = _targets(st["baseline"], ent, higher)
    use_cur = getattr(_USE_CURRENT, "on", True)
    latest = st["current"] if (use_cur and st["current"] is not None) else st["last"]
    gain = value_fn(st["baseline"], t_st) if value_fn else None
    ident = value_fn(st["baseline"], t_lt) if value_fn else None
    real = value_fn(st["baseline"], latest) if value_fn and latest is not None else None
    held = _streak(vals, t_st, higher)
    gap_pct = None
    if st["baseline"]:
        gap_pct = abs(t_lt - st["baseline"]) / abs(st["baseline"]) * 100
    sl = _slope(vals)
    worsening = None if sl is None else (sl < 0 if higher else sl > 0)
    return {
        "key": key, "family": family, "label": label, "uom": uom,
        "dir": "Higher" if higher else "Lower",
        "values": [_r(v, 2) for v in vals],
        "baseline": _r(st["baseline"], 2), "bob": _r(st["bob"], 2),
        "target_st": _r(t_st, 2), "target_lt": _r(t_lt, 2), "target_basis": basis or target_basis,
        "last": _r(st["last"], 2), "current": _r(st["current"], 2),
        "latest": _r(latest, 2),
        "status": _status(latest, t_st, higher),
        "gain_lakh_month": _r(gain, 2) if gain is not None and gain > 0 else None,
        # Savings, step by step (Rs L / month). See the module docstring.
        "savings": None if not value_fn else {
            "identified": _r(max(ident or 0.0, 0.0), 2),
            "committed": _r(max(gain or 0.0, 0.0), 2),
            "realised": _r(real, 2),
            "sustained": _r(real, 2) if held >= SUSTAIN_MONTHS and real and real > 0 else 0.0,
            "held_months": held,
        },
        "value_source": value_source if value_fn else None,
        "overlaps": bool(overlaps and value_fn),
        "role": role,
        "gap_pct": _r(gap_pct, 1), "months": st["n"], "worsening": worsening,
        "owner": owner, "function": function, "action": action, "controllable": controllable,
        **(extra or {}),
    }


def _build_candidates(windows: list[dict], ops: list[dict], loss: list[dict], sop: list[dict],
                      amira: list[dict] | None = None) -> list[dict]:
    n = len(windows)
    wl = windows[-1]
    _USE_CURRENT.on = (not wl["open"]) or (wl["to"] - wl["from"]).days + 1 >= MIN_STATUS_DAYS
    _LAST_DONE.on = not wl["open"]
    out: list[dict] = []

    def plan_ent(_st):
        return ss.PLAN_PCT, "Plan (100%)"

    # 1. Attainment of every activity the portal plans.
    labels: dict[str, tuple[str, str]] = {}
    for o in ops:
        for k in o["kpis"]:
            labels.setdefault(k["key"], (k["label"], k["uom"]))
    for key, (label, uom) in labels.items():
        vals, plans = [], []
        for o in ops:
            k = next((x for x in o["kpis"] if x["key"] == key), None)
            vals.append(_f(k["attainment"]) if k and k.get("attainment") is not None else None)
            plans.append(_f(k["plan"]) if k and k.get("plan") else None)
        done_plans = [p for p in _done(plans) if p]
        avg_plan = sum(done_plans) / len(done_plans) if done_plans else 0.0
        # No rupee value: an attainment gap prices ALL ore not mined, rain and
        # other non-controllable causes included. The portfolio's money is the
        # controllable LCM loss heads (and AMIRA) only.
        out.append(_candidate(
            f"att:{key}", "Attainment", f"{label} attainment", "% of plan", True, vals, plan_ent,
            extra={"activity_uom": uom, "avg_monthly_plan": _r(avg_plan, 0)}))

    # 2. Every loss head the Lost Cost Matrix priced, in Rs lakh per month.
    heads: dict[str, dict] = {}
    for l in loss:
        for h in l["heads"]:
            heads.setdefault(h["label"], h)
            # The newest month's owner / function / action stands.
            for f_ in ("owner", "function", "action", "controllable", "role"):
                if h.get(f_) is not None:
                    heads[h["label"]][f_] = h[f_]
    # The running month is scaled to a full-month run rate, so it compares with
    # the complete months beside it: Rs so far x days in month / days elapsed.
    w_last = windows[-1]
    month_days = (_add_months(w_last["from"], 1) - w_last["from"]).days
    run_rate = month_days / ((w_last["to"] - w_last["from"]).days + 1)
    for label, meta in heads.items():
        # Only what the mine can control is a project: a loss head the LCM
        # classes non-controllable (as of its newest month) is left out.
        if not meta.get("controllable"):
            continue
        vals = []
        for i, l in enumerate(loss):
            if not l["attributed"]:
                vals.append(None)          # an unattributed month is a data gap, not a zero
                continue
            h = next((x for x in l["heads"] if x["label"] == label), None)
            v = _f(h["lakh"]) if h else 0.0
            vals.append(v * run_rate if i == n - 1 else v)

        out.append(_candidate(
            f"loss:{label}", "Loss", f"{label} loss", "₹ L / month", False, vals, _loss_ent,
            owner=meta.get("owner"), function=meta.get("function"), action=meta.get("action"),
            controllable=meta.get("controllable"), value_fn=lambda b, t: b - t,
            role=meta.get("role"), value_source="LCM (ore not mined)"))

    # 2b. AMIRA: contained chromium lost between two stages, as FeCr contribution
    #     forgone -- the company-profit view of the same ore. Every stage AMIRA
    #     prices becomes a candidate; a restated stage does not.
    seen_stage: dict[tuple, tuple[dict, dict]] = {}
    for a in amira or []:                       # newest month's label wins
        for chain in a.get("chains") or []:
            for stg in chain.get("stages") or []:
                if stg["key"] not in AMIRA_RESTATED and stg.get("against"):
                    seen_stage[(chain["key"], stg["key"])] = (chain, stg)
    for chain, stg in seen_stage.values():
        vals = []
        for i, a in enumerate(amira or []):
            ch = next((c for c in a.get("chains") or [] if c["key"] == chain["key"]), None)
            hit = next((x for x in (ch or {}).get("stages") or [] if x["key"] == stg["key"]), None)
            v = _f(hit["lakh"]) if hit and hit.get("lakh") is not None else None
            vals.append(v * run_rate if (v is not None and i == n - 1) else v)
        out.append(_candidate(
            f"amira:{stg['key']}", "Profit (AMIRA)",
            f"{chain['label']} chromium lost: {stg['against']} → {stg['label']}", "₹ L / month", False,
            vals, _loss_ent, value_fn=lambda b, t: b - t, value_source="AMIRA (FeCr contribution)",
            extra={"chain": chain["label"]}))

    # 3. Excavator fleet performance (OEE service).
    bd_t = next((s for s in sop if (s.get("name") or "").lower() == "breakdown time %"), None)
    for fkey, label, higher, ent_fn in (
        ("oee", "Excavator OEE", True, None),
        ("availability", "Excavator availability", True, None),
        ("performance", "Excavator performance", True, None),
        ("bd_time_pct", "Excavator breakdown time", False,
         (lambda st: (bd_t["upper"], "SOP target")) if bd_t and bd_t.get("upper") is not None else None),
    ):
        vals = [_f(o["fleet"].get(fkey)) if o["fleet"].get(fkey) is not None else None for o in ops]
        out.append(_candidate(f"eq:{fkey}", "Equipment", label, "%", higher, vals,
                              ent_fn or (lambda st: (st["bob"], "Best month (BoB)"))))

    # 4. Despatched Cr2O3 per grade against the monthly plan minimum.
    grades = sorted({g for o in ops for g in o["grade_plan"]})
    for g in grades:
        vals = [_f((o["grade"].get(g) or {}).get("cr2o3")) if (o["grade"].get(g) or {}).get("cr2o3") is not None
                else None for o in ops]
        mins = [_f((o["grade_plan"].get(g) or {}).get("cr2o3_min")) for o in ops]
        mins = [m for m in mins if m]
        if not mins:
            continue
        out.append(_candidate(f"q:{g}", "Quality", f"{g} Cr₂O₃ despatched", "%", True, vals,
                              lambda st, m=mins[-1]: (m, "Plan minimum")))

    # 5. COB concentrate grade against its plan.
    conc = [_f(o["cob"].get("avg_output_cr2o3")) if o["cob"].get("avg_output_cr2o3") is not None else None
            for o in ops]
    cplan = [_f(o["cob_plan"].get("conc_cr2o3_plan")) for o in ops if o["cob_plan"].get("conc_cr2o3_plan")]
    if cplan:
        out.append(_candidate("q:COB", "Quality", "COB concentrate Cr₂O₃", "%", True, conc,
                              lambda st, m=cplan[-1]: (m, "Plan")))

    cands = [c for c in out if c]
    # Deterministic priority, used when the AI is unavailable and shown to it.
    for c in cands:
        money = c["gain_lakh_month"] or 0.0
        gap = min(c["gap_pct"] or 0.0, 100.0)
        c["score"] = _r(money + gap * (1.5 if c["status"] == "Off target" else 0.5)
                        + (5 if c["worsening"] else 0), 1)
    cands.sort(key=lambda c: -(c["score"] or 0))
    return cands


def run_rate_of(windows: list[dict]) -> float:
    w = windows[-1]
    return (_add_months(w["from"], 1) - w["from"]).days / ((w["to"] - w["from"]).days + 1)


def _loss_ent(st):
    """A loss's entitlement: the best month, never looser than halving it, never
    below zero (AMIRA can read a stage negative -- a weighing gain, not a target)."""
    if st["baseline"] <= 0:
        return None, None
    ent = max(min(st["bob"], st["baseline"] * (1 - LOSS_CUT)), 0.0)
    return ent, ("Best month (BoB)" if st["bob"] <= st["baseline"] * (1 - LOSS_CUT) else "Halve the loss")


# ── KAM roster ───────────────────────────────────────────────────────────────
def _roster(on: date) -> list[dict]:
    """The LCM tree with each node's line: 0 = the root (Chief), 1 = a node
    directly under it, 2 = a node under a 1st-line node, and so on."""
    roles = src.accountable_roles(on)
    by_code = {r["code"]: r for r in roles}

    def level(r, seen=()):
        p = r.get("parent")
        if not p or p not in by_code or p in seen:
            return 0
        return 1 + level(by_code[p], seen + (r["code"],))

    out = []
    for r in roles:
        parent = by_code.get(r.get("parent") or "")
        out.append({"code": r["code"], "title": r["title"], "owner": r.get("owner"),
                    "parent": r.get("parent"), "level": level(r),
                    "champion": (parent or {}).get("owner"),
                    "champion_title": (parent or {}).get("title")})
    return out


def _second_line_options(roster: list[dict], kams: list[dict]) -> None:
    """For each 1st-line node: who can run a project under its head. The owners
    of the nodes beneath it, then the KAM master's people in the head's own
    department (the head and the champion excluded). From the data, in place."""
    dept = {(k["name"] or "").strip().lower(): (k.get("department") or "").strip().lower() for k in kams}
    root = next((r for r in roster if r["level"] == 0), {})
    for r in roster:
        if r["level"] != 1:
            r["second_line_options"] = []
            continue
        head = (r.get("owner") or "").strip().lower()
        skip = {head, (root.get("owner") or "").strip().lower(), ""}
        opts = [c["owner"] for c in roster if c.get("parent") == r["code"] and c.get("owner")]
        d = dept.get(head)
        if d:
            opts += [k["name"] for k in kams if dept.get((k["name"] or "").strip().lower()) == d]
        out, seen = [], set()
        for o in opts:
            key = (o or "").strip().lower()
            if key not in skip and key not in seen:
                seen.add(key)
                out.append(o)
        r["second_line_options"] = out


def _kam_master(on: date) -> list[dict]:
    """The KAM master (people a loss head can be assigned to), as the LCM reads it."""
    from app.services import lcm_settings as lset
    return [{"name": k["kam_name"], "designation": k.get("designation"), "department": k.get("department")}
            for k in ((lset.resolve_detached(on) or {}).get("kams") or [])]


def _lines(roster: list[dict], role: dict | None, data_kam: str | None,
           ai_second: str | None, kams: list[dict]) -> dict:
    """Champion, 1st-line and 2nd-line KAM for a project led from `role`."""
    by_code = {r["code"]: r for r in roster}
    root = next((r for r in roster if r["level"] == 0), None)
    first = second = None
    if role:
        if role["level"] >= 2:
            first = by_code.get(role["parent"])
            while first and first["level"] > 1:
                first = by_code.get(first["parent"])
            second = {"name": role.get("owner") or data_kam, "title": role["title"],
                      "vacant": not (role.get("owner") or data_kam), "source": "LCM tree"}
        else:
            first = role
    first_name = ((first or {}).get("owner") or "").strip().lower()
    if not second:
        names = {k["name"].strip().lower(): k for k in kams if k.get("name")}
        if data_kam and data_kam.strip().lower() != first_name:
            second = {"name": data_kam, "title": (names.get(data_kam.strip().lower()) or {}).get("designation"),
                      "vacant": False, "source": "Loss-head KAM"}
        elif ai_second and ai_second.strip().lower() in names and ai_second.strip().lower() != first_name:
            k = names[ai_second.strip().lower()]
            second = {"name": k["name"], "title": k.get("designation"), "vacant": False, "source": "AI"}
        elif first and len(first.get("second_line_options") or []) == 1:
            o = first["second_line_options"][0]
            second = {"name": o, "title": (names.get(o.strip().lower()) or {}).get("designation"),
                      "vacant": False, "source": "LCM tree / department"}
    return {
        "champion": (root or {}).get("owner"), "champion_role": (root or {}).get("title"),
        "first": None if not first else {"name": first.get("owner"), "title": first["title"],
                                         "vacant": not first.get("owner")},
        "second": second,
    }


def _role_of_owner(roster: list[dict], owner: str | None) -> dict | None:
    if not owner:
        return None
    return next((r for r in roster if (r.get("owner") or "").strip().lower() == owner.strip().lower()), None)


def _role_for_function(roster: list[dict], function: str | None) -> dict | None:
    """Match a loss head's owning function ("Mines Operation + Safety") to a role title."""
    if not function:
        return None
    first = re.split(r"[+/,&]", function)[0].strip().lower()
    return next((r for r in roster if first and first in (r["title"] or "").lower()), None)


# ── AI ───────────────────────────────────────────────────────────────────────
SYSTEM_PROMPT = (
    "You are a Six Sigma Master Black Belt advising an Indian open-cast chromite mine. "
    "You select improvement projects from measured gaps. You never invent numbers: every "
    "figure you may mention is in the data you are given. Reply with JSON only."
)


def _committed(c: dict) -> float:
    return _f((c.get("savings") or {}).get("committed"))


def _lcm_vital_few(cands: list[dict]) -> list[dict]:
    """The controllable Lost Cost Matrix loss heads that together carry LCM_PARETO
    of the committed rupees, biggest first. They are always in the portfolio, so
    its money is the LCM's money whichever other rows BAL-AI picks."""
    pool = sorted((c for c in cands if c["family"] == "Loss" and c.get("controllable") and _committed(c) > 0),
                  key=lambda c: -_committed(c))
    total = sum(_committed(c) for c in pool)
    out, acc = [], 0.0
    for c in pool:
        if out and acc >= LCM_PARETO * total:
            break
        out.append(c)
        acc += _committed(c)
    return out[:LCM_MAX_FIXED]


def _prompt(cands: list[dict], roster: list[dict], windows: list[dict], kams: list[dict]) -> str:
    must = [c["key"] for c in _lcm_vital_few(cands)]
    rows = []
    for c in cands:
        rows.append({k: c.get(k) for k in (
            "key", "family", "label", "uom", "dir", "baseline", "bob", "target_st", "target_lt", "last",
            "current", "status", "gain_lakh_month", "gap_pct", "worsening", "owner", "function",
            "action", "controllable", "score", "value_source")})
    roles = [{"code": r["code"], "title": r["title"], "owner": r["owner"] or "VACANT",
              "line": r["level"], "parent": r["parent"],
              "second_line_options": r.get("second_line_options") or []} for r in roster]
    people = [{"name": k["name"], "designation": k.get("designation"), "department": k.get("department")}
              for k in kams]
    return (
        f"Period: {windows[0]['label']} to {windows[-1]['label']} (monthly).\n"
        "CANDIDATE Ys (measured; baseline = average of complete months, bob = best month, "
        "target_st / target_lt = short / long-term targets, gain_lakh_month = Rs lakh per month "
        "won at target_st, score = a gap-and-money priority):\n"
        f"{json.dumps(rows, ensure_ascii=False)}\n\n"
        "KAM ROSTER (accountability tree; line 0 = Chief, 1 = 1st-line head, 2 = 2nd line; "
        "owner VACANT means no KAM named):\n"
        f"{json.dumps(roles, ensure_ascii=False)}\n\n"
        "KAM MASTER (people who can own a loss head):\n"
        f"{json.dumps(people, ensure_ascii=False)}\n\n"
        "Candidates whose value_source is AMIRA are chromium lost between two weighing or "
        "processing stages, priced as ferro-chrome contribution forgone: the company-profit "
        "view. Include the large ones.\n\n"
        "MANDATORY: these Lost Cost Matrix loss heads are the vital few (they carry most of the "
        f"controllable LCM loss) and MUST each be one of your projects: {json.dumps(must, ensure_ascii=False)}\n\n"
        f"Choose between 6 and {MAX_PROJECTS} Six Sigma projects. Rules:\n"
        "- Each project tracks exactly ONE candidate by its exact `key`. Do not repeat a key.\n"
        "- Prefer controllable losses, large gain_lakh_month, large gaps, worsening trends and "
        "off-target status. Skip a candidate already on target unless it is worsening.\n"
        "- belt: \"Black Belt\" for large, cross-functional or unknown-cause problems; "
        "\"Green Belt\" for a contained problem inside one function; \"Kaizen\" for a quick fix "
        "whose cause is already known.\n"
        "- leader_role: the `code` of the roster role that should lead it (the loss head's owner "
        "where one is given). You may pick a VACANT role if it is the right owner.\n"
        "- title: a short project title in the plant's style, e.g. \"Reduction of breakdown "
        "loss of excavators\" or \"Improvement of MG ore attainment\". No numbers.\n"
        "- constraint: the main constraint or likely root cause, one sentence, grounded in "
        "the data (function, action, other candidates). No numbers you were not given.\n"
        "- why: one sentence on why this project now, in plain words for a mine manager; do not mention the score or any field name.\n"
        "- second_line_kam: who runs it day to day under the 1st-line head. Pick one name from "
        "`second_line_options` of the 1st-line role above the leader (or of the leader role "
        "itself when it is 1st line), matching the work: e.g. an electrical loss to the "
        "electrical owner. null only when that list is empty.\n"
        "Return a JSON array, best project first, of objects with keys: "
        "key, title, belt, leader_role, second_line_kam, constraint, why."
    )


def _parse_ai(raw: str) -> list[dict]:
    raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.S)
    m = re.search(r"\[.*\]", raw, flags=re.S)
    if not m:
        raise ValueError("the model's reply held no JSON array")
    data = json.loads(m.group(0))
    if not isinstance(data, list):
        raise ValueError("the model's reply was not a list")
    return [d for d in data if isinstance(d, dict)]


def _ask_ai(cands: list[dict], roster: list[dict], windows: list[dict], kams: list[dict]) -> tuple[list[dict], dict]:
    from openai import OpenAI
    from app.config import get_settings

    cfg = get_settings()
    if not cfg.qwen_api_key:
        raise RuntimeError("No BAL-AI key is configured")
    client = OpenAI(base_url=cfg.qwen_base_url + "/v1", api_key=cfg.qwen_api_key, timeout=_AI_TIMEOUT)
    resp = client.chat.completions.create(
        model=cfg.qwen_model,
        messages=[{"role": "system", "content": SYSTEM_PROMPT},
                  {"role": "user", "content": _prompt(cands, roster, windows, kams)}],
        temperature=0, max_tokens=3000)
    picks = _parse_ai(resp.choices[0].message.content or "")
    return picks, {"model": resp.model or cfg.qwen_model,
                   "tokens": resp.usage.total_tokens if resp.usage else None}


def _fallback_title(c: dict) -> str:
    if c["family"] == "Loss":
        return f"Reduction of {c['label'][:-5].lower()} loss" if c["label"].endswith(" loss") else f"Reduction of {c['label']}"
    verb = "Improvement of" if c["dir"] == "Higher" else "Reduction of"
    return f"{verb} {c['label']}"


def _fallback_belt(c: dict, top_gain: float) -> str:
    g = c.get("gain_lakh_month") or 0.0
    if top_gain and g >= top_gain / 2:
        return "Black Belt"
    if c.get("action") and g < (top_gain or 1) / 10:
        return "Kaizen"
    return "Green Belt"


def _assemble(cands: list[dict], roster: list[dict], picks: list[dict] | None,
              kams: list[dict] | None = None) -> list[dict]:
    by_key = {c["key"]: c for c in cands}
    by_code = {r["code"]: r for r in roster}
    top_gain = max((c.get("gain_lakh_month") or 0.0 for c in cands), default=0.0)
    chosen: list[tuple[dict, dict]] = []
    seen: set[str] = set()
    if picks:
        for p in picks:
            k = str(p.get("key") or "")
            if k in by_key and k not in seen:
                seen.add(k)
                chosen.append((by_key[k], p))
    else:
        pool = [c for c in cands if c["status"] != "On target" or c.get("worsening")]
        for c in pool:
            if c["key"] not in seen:
                seen.add(c["key"])
                chosen.append((c, {}))
    # The LCM's vital few are always in, whatever the model chose; the rest of
    # the rows fill the remaining places in the model's (or the ranking's) order.
    must = {c["key"] for c in _lcm_vital_few(cands)}
    for c in cands:
        if c["key"] in must and c["key"] not in seen:
            seen.add(c["key"])
            chosen.append((c, {}))
    room = MAX_PROJECTS - len(must)
    kept = []
    for c, p in chosen:
        if c["key"] in must:
            kept.append((c, p))
        elif room > 0:
            kept.append((c, p))
            room -= 1
    # Rupee rows first, biggest committed saving first; the rest keep their order.
    chosen = sorted(kept, key=lambda cp: -(0.0 if cp[0].get("overlaps") else _committed(cp[0])))

    rows = []
    for i, (c, p) in enumerate(chosen, start=1):
        # The leader is the data's owner where the portal names one; the AI's
        # role choice where it does not; else the owning function's role.
        data_role = by_code.get(c.get("role") or "") or _role_of_owner(roster, c.get("owner"))
        ai_role = by_code.get(str(p.get("leader_role") or ""))
        role = data_role or ai_role or _role_for_function(roster, c.get("function"))
        belt = p.get("belt") if p.get("belt") in BELTS else _fallback_belt(c, top_gain)
        ln = _lines(roster, role, c.get("owner"), p.get("second_line_kam"), kams or [])
        rows.append({
            "sn": str(i),
            "title": str(p.get("title") or "").strip()[:140] or _fallback_title(c),
            "belt": belt,
            "phase": "Define",
            "leader": (role or {}).get("owner"),
            "leader_role": (role or {}).get("title"),
            "vacant": bool(role) and not role.get("owner"),
            "champion": (role or {}).get("champion"),
            "champion_role": (role or {}).get("champion_title"),
            "leader_source": "LCM owner" if data_role else ("AI" if ai_role else ("Function" if role else None)),
            "kam_first": ln["first"], "kam_second": ln["second"],
            "champion_root": ln["champion"], "champion_root_role": ln["champion_role"],
            "constraint": str(p.get("constraint") or "").strip()[:400] or None,
            "why": str(p.get("why") or "").strip()[:400] or None,
            "lcm_vital_few": c["key"] in must,
            **c,
        })
    return rows


# ── jobs ─────────────────────────────────────────────────────────────────────
_JOBS: dict[str, dict] = {}
_JOBS_LOCK = threading.Lock()


def _job_key(td: date) -> str:
    return td.isoformat()


def _run(job: dict, td: date, ai: bool) -> None:
    try:
        windows = _windows(td)
        tasks = [("loss", w) for w in windows] + [("ops", w) for w in windows] + [("amira", w) for w in windows]
        job["total"] = len(tasks) + (1 if ai else 0)
        res: dict[tuple, dict] = {}
        with ThreadPoolExecutor(max_workers=_WORKERS, thread_name_prefix="ss-projects") as pool:
            run_of = {"loss": _month_loss, "ops": _month_ops, "amira": _month_amira}
            futs = {pool.submit(run_of[kind], w): (kind, w["key"]) for kind, w in tasks}
            for fut, k in futs.items():
                try:
                    res[k] = fut.result()
                except Exception as exc:  # noqa: BLE001 -- AMIRA missing must not sink the portfolio
                    if k[0] != "amira":
                        raise
                    log.warning("six sigma projects: AMIRA %s failed: %s", k[1], exc)
                    res[k] = {"chains": [], "error": str(exc)[:200]}
                job["done"] += 1
        loss = [res[("loss", w["key"])] for w in windows]
        ops = [res[("ops", w["key"])] for w in windows]
        mines = src.mines_plant() or {}
        with SessionLocal() as db:
            sop = src.sop_targets(db, mines.get("code"), td)
        amira = [res[("amira", w["key"])] for w in windows]
        cands = _build_candidates(windows, ops, loss, sop, amira)
        roster = _roster(windows[-1]["from"])
        kams = _kam_master(windows[-1]["from"])
        _second_line_options(roster, kams)

        def make(projects: list[dict], ai_info: dict) -> dict:
            return _result(td, windows, cands, projects, roster, ops, loss, amira, ai_info)

        # The figures are ready before the model answers: show them now, ranked
        # by the data (the LCM vital few always in), and swap in BAL-AI's choice
        # and wording when it comes. The money rows do not depend on the model.
        if ai and cands:
            job["partial"] = make(_assemble(cands, roster, None, kams), {"used": False, "pending": True})
        ai_info: dict[str, Any] = {"used": False}
        picks = None
        if ai and cands:
            job["stage"] = "ai"
            try:
                picks, meta = _ask_ai(cands, roster, windows, kams)
                ai_info = {"used": True, **meta}
            except Exception as exc:  # noqa: BLE001 — the page still works without it
                log.warning("six sigma projects: AI step failed: %s", exc)
                ai_info = {"used": False, "error": str(exc)[:300]}
            job["done"] += 1
        projects = _assemble(cands, roster, picks, kams)
        if picks is not None and not projects:
            ai_info = {"used": False, "error": "The model chose no candidate the data holds"}
            projects = _assemble(cands, roster, None, kams)

        job["result"] = make(projects, ai_info)
        job["status"] = "ready"
        job["finished"] = time.monotonic()
        job.pop("partial", None)
        job.pop("previous", None)
        if ai_info.get("used"):                 # only a full answer is worth keeping
            _disk_put(f"p-{td.isoformat()}", job["result"])
    except Exception as exc:  # noqa: BLE001 — reported to the page
        log.exception("six sigma projects build failed")
        job["status"] = "error"
        job["error"] = str(exc)[:500]
        job["finished"] = time.monotonic()


def _result(td: date, windows: list[dict], cands: list[dict], projects: list[dict], roster: list[dict],
            ops: list[dict], loss: list[dict], amira: list[dict], ai_info: dict) -> dict:
    errors = sorted({e for o in ops for e in o.get("errors") or []})
    unattributed = [w["label"] for w, l in zip(windows, loss) if not l["attributed"]]
    # Savings step by step across the portfolio, by where the rupee comes from.
    steps = ("identified", "committed", "realised", "sustained")
    by_src: dict[str, dict[str, float]] = {}
    for p in projects:
        if not p.get("savings") or p.get("overlaps"):
            continue
        row = by_src.setdefault(p["value_source"], {s_: 0.0 for s_ in steps})
        for s_ in steps:
            row[s_] += _f(p["savings"].get(s_))
    # Every controllable Lost Cost Matrix head, project or not: what the
    # portfolio's LCM rows cover out of it.
    lcm_c = [c for c in cands if c["family"] == "Loss" and c.get("savings")]
    in_port = {p["key"] for p in projects}
    port_c = [c for c in lcm_c if c["key"] in in_port]

    def _sum(rows, f):
        return _r(sum(_f(f(c)) for c in rows), 2)
    lcm_pool = {
        "heads": len(lcm_c),
        "months": [w["label"] for w, l in zip(windows, loss) if l["attributed"]],
        "baseline": _sum(lcm_c, lambda c: c.get("baseline")),
        "identified": _sum(lcm_c, lambda c: c["savings"].get("identified")),
        "committed": _sum(lcm_c, lambda c: c["savings"].get("committed")),
        "in_portfolio": len(port_c),
        "in_portfolio_committed": _sum(port_c, lambda c: c["savings"].get("committed")),
        "pareto": LCM_PARETO,
    }
    savings = {"steps": list(steps), "lcm": lcm_pool,
               "by_source": [{"source": k, **{s_: _r(v[s_], 2) for s_ in steps}} for k, v in by_src.items()],
               "total": {s_: _r(sum(v[s_] for v in by_src.values()), 2) for s_ in steps},
               "sustain_months": SUSTAIN_MONTHS}
    done_pairs = [(w, a) for w, a in zip(windows[:-1], amira[:-1]) if a.get("chains")]
    last_w, last_a = done_pairs[-1] if done_pairs else (None, {})
    amira_info = {"month": last_w["label"] if last_w else None,
                  "rate_source": last_a.get("rate_source"),
                  "contribution_per_mt_fecr": last_a.get("contribution_per_mt_fecr"),
                  "chains": [{"label": c["label"],
                              "lakh": _r(sum(_f(x.get("lakh")) for x in c["stages"]
                                             if x.get("lakh") is not None and x["key"] not in AMIRA_RESTATED), 2)}
                             for c in last_a.get("chains") or []]}
    return {
        "to_date": td.isoformat(),
        "months": [w["label"] for w in windows],
        "projects": projects,
        "candidates": [{k: c[k] for k in ("key", "label", "family", "status", "score")} for c in cands],
        "roster": roster,
        "savings": savings,
        "amira": amira_info,
        "ai": ai_info,
        "unattributed_months": unattributed,
        "errors": errors,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "config": {"trend_months": TREND_MONTHS, "gap_close": GAP_CLOSE, "loss_cut": LOSS_CUT,
                   "min_months": MIN_MONTHS, "max_projects": MAX_PROJECTS,
                   "loss_run_rate": _r(run_rate_of(windows), 3),
                   "min_status_days": MIN_STATUS_DAYS},
        "status_month": windows[-1]["label"] if getattr(_USE_CURRENT, "on", True) else windows[-2]["label"],
    }


def get_projects(td: date, refresh: bool = False) -> dict:
    """Return the portfolio if built, else start (or report) the build.

    Never makes the page wait when it need not: a portfolio another worker or
    an earlier run left on disk is served at once; an expired one is served
    while its replacement builds (`refreshing`); and during a build the
    computed figures are served as soon as they exist, before BAL-AI answers
    (`ai.pending`). Only "Ask AI again" shows the progress bar from the start."""
    key = _job_key(td)
    with _JOBS_LOCK:
        job = _JOBS.get(key)
        if job is None and not refresh:
            disk = _disk_get(f"p-{key}", _RESULT_SECONDS)
            if disk:
                age, res = disk
                job = {"status": "ready", "result": res, "started": time.monotonic() - age,
                       "finished": time.monotonic() - age}
                _JOBS[key] = job
        stale = job and job["status"] in ("ready", "error") and (
            refresh or time.monotonic() - job.get("finished", 0) > (
                _RESULT_SECONDS if job["status"] == "ready" else 60))
        if job is None or stale:
            # Keep the most recent few periods; older ones rebuild on demand.
            for k in sorted(_JOBS, key=lambda k: _JOBS[k].get("started", 0))[:-8]:
                if _JOBS[k]["status"] != "building":
                    _JOBS.pop(k, None)
            previous = job.get("result") if (job and job["status"] == "ready" and not refresh) else None
            job = {"status": "building", "stage": "data", "done": 0, "total": 0,
                   "started": time.monotonic(), "previous": previous}
            _JOBS[key] = job
            threading.Thread(target=_run, args=(job, td, True), daemon=True,
                             name=f"ss-projects-{key}").start()
    if job["status"] == "ready":
        return {"status": "ready", **job["result"]}
    if job["status"] == "error":
        return {"status": "error", "error": job.get("error")}
    if job.get("previous"):
        return {"status": "ready", **job["previous"], "refreshing": True}
    if job.get("partial"):
        return {"status": "ready", **job["partial"], "refreshing": True}
    return {"status": "building", "stage": job["stage"], "done": job["done"], "total": job["total"],
            "elapsed": int(time.monotonic() - job["started"])}
