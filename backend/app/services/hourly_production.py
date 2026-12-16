"""The hourly production report: trips by hour and working point.

The mine kept this as a workbook, one sheet per day: working points across
the top, the hours down the side, a trip count in each cell, and a remark and
the KAM in charge against each hour. Migration 146 holds the same shape.

── WHAT IS DATA, NOT CODE ──────────────────────────────────────────────────
The rows (slots, and which shift each sums into) are mines_hourly_slot. The
columns (working points) are mines_hourly_point, added and retired from the
form. Locations and materials are the portal's own masters (location,
material_category). Nothing in this file lists any of them.

── A BLANK CELL IS NOT A ZERO ──────────────────────────────────────────────
A cell never typed has no row; a typed 0 is a row. The workbook fills every
cell with 0, which cannot tell "nothing moved" from "nobody reported", and
that difference is exactly what a missing hour looks like.

── SAVING SENDS ONLY WHAT CHANGED ──────────────────────────────────────────
The body is a list of edits. A cell left out is left alone; a cell sent as
null is cleared. Every change is logged with the value before and after.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

IST = timezone(timedelta(hours=5, minutes=30))
MAX_TRIPS = 999          # the table's CHECK; a cell above it is a typing slip
KAM_LOOKBACK_DAYS = 120  # how far back the KAM suggestions look


class HourlyError(Exception):
    """Every problem with a save, not the first."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def _rows(pg: Session, sql: str, params: dict | None = None) -> list[dict]:
    return [dict(r._mapping) for r in pg.execute(text(sql), params or {})]


def _today() -> date:
    return datetime.now(IST).date()


# ── masters ─────────────────────────────────────────────────────────────────
def slots(pg: Session) -> list[dict]:
    return [{**r, "start_time": r["start_time"].strftime("%H:%M"), "end_time": r["end_time"].strftime("%H:%M")}
            for r in _rows(pg, """SELECT slot_code, label, start_time, end_time, shift_group, sort_order
                                    FROM minehub.mines_hourly_slot WHERE is_active ORDER BY sort_order""")]


def locations(pg: Session) -> list[dict]:
    """The portal's locations a working point can sit at (not the site itself)."""
    return _rows(pg, """SELECT location_id, code, name, location_type
                          FROM minehub.location
                         WHERE status = 'ACTIVE' AND location_type <> 'SITE'
                         ORDER BY location_type, sort_order NULLS LAST, name""")


def categories(pg: Session) -> list[dict]:
    return _rows(pg, """SELECT material_category_id, code, name
                          FROM minehub.material_category
                         WHERE status = 'ACTIVE' ORDER BY sort_order, name""")


def _has143(pg: Session) -> bool:
    """Migration 149 (names by day, identity, merge) is in. Until it is, the
    form behaves as before, so the code may be deployed first."""
    return pg.execute(text("SELECT to_regclass('minehub.mines_hourly_point_label') IS NOT NULL")).scalar_one()


def points(pg: Session, on: date | None = None, include_inactive: bool = False) -> list[dict]:
    """The columns of day `on`, each under the name it had that day: active
    columns that had started by then, plus any column carrying trips on `on`
    -- retiring a column must not hide figures already filed against it.
    A merged column is gone: its trips are under the column it joined."""
    if _has143(pg):
        return _rows(pg, f"""
            WITH lab AS (
                SELECT point_id, min(valid_from) AS first_from,
                       (array_agg(label ORDER BY valid_from DESC)
                          FILTER (WHERE CAST(:on AS date) IS NULL OR valid_from <= :on))[1] AS day_label
                  FROM minehub.mines_hourly_point_label GROUP BY point_id)
            SELECT p.point_id, COALESCE(lab.day_label, p.label) AS label, p.label AS current_label,
                   p.location_id, l.name AS location_name, l.location_type, p.mrl,
                   p.material_category_id, c.name AS material, c.code AS material_code,
                   p.material_id, m.name AS material_name,
                   p.is_active, p.sort_order, lab.first_from
              FROM minehub.mines_hourly_point p
              JOIN minehub.material_category c ON c.material_category_id = p.material_category_id
              LEFT JOIN minehub.material m ON m.material_id = p.material_id
              LEFT JOIN minehub.location l ON l.location_id = p.location_id
              LEFT JOIN lab ON lab.point_id = p.point_id
             WHERE p.merged_into IS NULL AND (
                   ({"TRUE" if include_inactive else
                     "p.is_active AND (CAST(:on AS date) IS NULL OR lab.first_from IS NULL OR lab.first_from <= :on)"})
                OR (CAST(:on AS date) IS NOT NULL AND EXISTS (
                      SELECT 1 FROM minehub.mines_hourly_trip t
                       WHERE t.point_id = p.point_id AND t.report_date = :on)))
             ORDER BY p.sort_order, p.point_id""", {"on": on})
    return _rows(pg, f"""
        SELECT p.point_id, p.label, p.location_id, l.name AS location_name, p.mrl,
               p.material_category_id, c.name AS material, c.code AS material_code,
               p.is_active, p.sort_order
          FROM minehub.mines_hourly_point p
          JOIN minehub.material_category c ON c.material_category_id = p.material_category_id
          LEFT JOIN minehub.location l ON l.location_id = p.location_id
         WHERE {"TRUE" if include_inactive else "p.is_active"}
            OR (CAST(:on AS date) IS NOT NULL AND EXISTS (
                  SELECT 1 FROM minehub.mines_hourly_trip t
                   WHERE t.point_id = p.point_id AND t.report_date = :on))
         ORDER BY p.sort_order, p.point_id""", {"on": on})


# ── columns closed for the day (migration 148) ──────────────────────────────
def _table_ready(pg: Session) -> bool:
    return pg.execute(text("SELECT to_regclass('minehub.mines_hourly_point_day') IS NOT NULL")).scalar_one()


def _closed_source(pg: Session, d: date) -> date | None:
    """The day whose closed set `d` shows: `d` itself if it has rows, else
    the latest earlier day that has -- the next sheet starts as a copy."""
    r = _rows(pg, """SELECT max(report_date) AS d FROM minehub.mines_hourly_point_day
                      WHERE report_date <= :d""", {"d": d})
    return r[0]["d"] if r else None


def closed_points(pg: Session, d: date) -> dict:
    """{"closed": [point_id...], "from_date": iso|None}. A point with trips on
    `d` is never closed, whatever was set. Before migration 148 is applied
    nothing is closed, so deploying this code first breaks nothing."""
    if not _table_ready(pg):
        return {"closed": [], "from_date": None}
    src = _closed_source(pg, d)
    if src is None:
        return {"closed": [], "from_date": None}
    ids = [r["point_id"] for r in _rows(pg, """
        SELECT pd.point_id FROM minehub.mines_hourly_point_day pd
         WHERE pd.report_date = :src AND pd.is_closed
           AND NOT EXISTS (SELECT 1 FROM minehub.mines_hourly_trip t
                            WHERE t.report_date = :d AND t.point_id = pd.point_id)
         ORDER BY pd.point_id""", {"src": src, "d": d})]
    return {"closed": ids, "from_date": None if src == d else src.isoformat()}


def set_closed(pg: Session, d: date, body: dict, actor: str) -> dict:
    """Close or open one column for day `d`: body {point_id, closed}."""
    if not _table_ready(pg):
        raise HourlyError(["Closing columns is not set up yet (migration 148)."])
    problems: list[str] = []
    if not actor:
        problems.append("The change has no signed-in author.")
    if d > _today():
        problems.append("The date is in the future.")
    try:
        p = int(body.get("point_id"))
    except (TypeError, ValueError):
        raise HourlyError(["Unknown working point."])
    closed = bool(body.get("closed"))
    names = {x["point_id"]: x["label"] for x in points(pg, d)}
    if p not in names:
        problems.append("Unknown working point.")
    elif closed and _rows(pg, """SELECT 1 FROM minehub.mines_hourly_trip
                                  WHERE report_date = :d AND point_id = :p LIMIT 1""", {"d": d, "p": p}):
        problems.append(f"{names[p]} has trips on this day, so it cannot be closed. Clear its cells first.")
    if problems:
        raise HourlyError(problems)

    src = _closed_source(pg, d)
    if src is not None and src != d:
        # The first change on a day copies the set it was showing onto it.
        pg.execute(text("""
            INSERT INTO minehub.mines_hourly_point_day (report_date, point_id, is_closed, entry_id, updated_by)
            SELECT :d, point_id, TRUE, :e, :e FROM minehub.mines_hourly_point_day
             WHERE report_date = :src AND is_closed
            ON CONFLICT (report_date, point_id) DO NOTHING"""), {"d": d, "src": src, "e": actor})
    was = bool(_rows(pg, """SELECT 1 FROM minehub.mines_hourly_point_day
                             WHERE report_date = :d AND point_id = :p AND is_closed""", {"d": d, "p": p}))
    pg.execute(text("""
        INSERT INTO minehub.mines_hourly_point_day (report_date, point_id, is_closed, entry_id, updated_by)
        VALUES (:d, :p, :c, :e, :e)
        ON CONFLICT (report_date, point_id)
        DO UPDATE SET is_closed = EXCLUDED.is_closed, updated_at = now(), updated_by = EXCLUDED.updated_by"""),
        {"d": d, "p": p, "c": closed, "e": actor})
    if was != closed:
        _log(pg, d, None, p, "POINT", "UPDATE", "closed" if was else "open", "closed" if closed else "open", actor)
    return {"action": "saved" if was != closed else "unchanged", **closed_points(pg, d)}


# ── one day ─────────────────────────────────────────────────────────────────
def day_form(pg: Session, d: date) -> dict:
    trips = _rows(pg, """SELECT slot_code, point_id, trips FROM minehub.mines_hourly_trip
                          WHERE report_date = :d""", {"d": d})
    notes = _rows(pg, """SELECT slot_code, remarks, kam FROM minehub.mines_hourly_note
                          WHERE report_date = :d""", {"d": d})
    last = _rows(pg, """SELECT entry_id, entry_date FROM minehub.mines_hourly_log
                         WHERE report_date = :d ORDER BY entry_date DESC LIMIT 1""", {"d": d})
    kams = [r["kam"] for r in _rows(pg, """
        SELECT kam, max(report_date) AS last_used FROM minehub.mines_hourly_note
         WHERE kam IS NOT NULL AND report_date >= :since
         GROUP BY kam ORDER BY last_used DESC, kam""", {"since": d - timedelta(days=KAM_LOOKBACK_DAYS)})]
    closed = closed_points(pg, d)
    grid = _grid_day(pg, d)
    return {
        **(grid or {}),
        "layout": "grid" if grid is not None else "sheet",
        "date": d.isoformat(),
        "entered": bool(trips or notes),
        "last_edited_by": last[0]["entry_id"] if last else None,
        "last_edited_at": last[0]["entry_date"].isoformat() if last else None,
        "slots": slots(pg),
        "points": points(pg, d),
        "trips": trips,
        "notes": notes,
        "locations": locations(pg),
        "categories": categories(pg),
        "materials": materials(pg),
        "kam_suggestions": kams,
        "max_trips": MAX_TRIPS,
        "closed_points": closed["closed"],
        "closed_from": closed["from_date"],
    }


def _log(pg: Session, d: date | None, slot: str | None, point: int | None,
         field: str, action: str, old: Any, new: Any, actor: str) -> None:
    pg.execute(text("""
        INSERT INTO minehub.mines_hourly_log
               (report_date, slot_code, point_id, field, action, old_value, new_value, entry_id)
        VALUES (:d, :s, :p, :f, :a, :o, :n, :e)"""),
        {"d": d, "s": slot, "p": point, "f": field, "a": action,
         "o": None if old is None else str(old), "n": None if new is None else str(new), "e": actor})


def _clean(v: Any) -> str | None:
    if v is None:
        return None
    s = " ".join(str(v).split())
    return s or None


def save_day(pg: Session, d: date, body: dict, actor: str) -> dict:
    """Apply the edits in `body` = {"cells": [{slot_code, point_id, trips}],
    "notes": [{slot_code, remarks, kam}]} to day `d`, logging each change.
    A body with "layout": "grid" comes from the fixed-location form: see save_grid."""
    if body.get("layout") == "grid":
        return save_grid(pg, d, body, actor)
    problems: list[str] = []
    if not actor:
        problems.append("The save has no signed-in author.")
    if d > _today():
        problems.append("The date is in the future.")
    cells = body.get("cells") or []
    notes = body.get("notes") or []
    if not isinstance(cells, list) or not isinstance(notes, list):
        raise HourlyError(["The edits are not in the expected shape."])

    slot_codes = {s["slot_code"]: s["label"] for s in slots(pg)}
    point_ids = {p["point_id"]: p["label"] for p in points(pg, d, include_inactive=True)}

    clean_cells: list[tuple[str, int, int | None]] = []
    for c in cells:
        s, p, t = c.get("slot_code"), c.get("point_id"), c.get("trips")
        if s not in slot_codes:
            problems.append(f"Unknown hour {s!r}.")
            continue
        try:
            p = int(p)
        except (TypeError, ValueError):
            problems.append(f"Unknown working point {p!r}.")
            continue
        if p not in point_ids:
            problems.append(f"Unknown working point {p!r}.")
            continue
        if t is not None:
            try:
                tf = float(t)
            except (TypeError, ValueError):
                problems.append(f"{point_ids[p]}, {slot_codes[s]}: {t!r} is not a number.")
                continue
            if tf != int(tf) or tf < 0 or tf > MAX_TRIPS:
                problems.append(f"{point_ids[p]}, {slot_codes[s]}: trips must be a whole number from 0 to {MAX_TRIPS}.")
                continue
            t = int(tf)
        clean_cells.append((s, p, t))

    clean_notes: list[tuple[str, str | None, str | None]] = []
    for n in notes:
        s = n.get("slot_code")
        if s not in slot_codes:
            problems.append(f"Unknown hour {s!r}.")
            continue
        kam = _clean(n.get("kam"))
        if kam and len(kam) > 120:
            problems.append(f"{slot_codes[s]}: the KAM name is longer than 120 characters.")
            continue
        clean_notes.append((s, _clean(n.get("remarks")), kam))

    if problems:
        raise HourlyError(problems)

    stored = {(r["slot_code"], r["point_id"]): r["trips"]
              for r in _rows(pg, "SELECT slot_code, point_id, trips FROM minehub.mines_hourly_trip WHERE report_date = :d", {"d": d})}
    stored_notes = {r["slot_code"]: r for r in _rows(
        pg, "SELECT slot_code, remarks, kam FROM minehub.mines_hourly_note WHERE report_date = :d", {"d": d})}

    changed = 0
    for s, p, t in clean_cells:
        old = stored.get((s, p))
        if old == t:
            continue
        changed += 1
        if t is None:
            pg.execute(text("DELETE FROM minehub.mines_hourly_trip WHERE report_date = :d AND slot_code = :s AND point_id = :p"),
                       {"d": d, "s": s, "p": p})
            _log(pg, d, s, p, "TRIPS", "DELETE", old, None, actor)
        elif old is None:
            pg.execute(text("""INSERT INTO minehub.mines_hourly_trip (report_date, slot_code, point_id, trips, entry_id, updated_by)
                               VALUES (:d, :s, :p, :t, :e, :e)"""), {"d": d, "s": s, "p": p, "t": t, "e": actor})
            _log(pg, d, s, p, "TRIPS", "INSERT", None, t, actor)
        else:
            pg.execute(text("""UPDATE minehub.mines_hourly_trip SET trips = :t, updated_at = now(), updated_by = :e
                                WHERE report_date = :d AND slot_code = :s AND point_id = :p"""),
                       {"d": d, "s": s, "p": p, "t": t, "e": actor})
            _log(pg, d, s, p, "TRIPS", "UPDATE", old, t, actor)

    for s, remarks, kam in clean_notes:
        was = stored_notes.get(s) or {"remarks": None, "kam": None}
        if was["remarks"] == remarks and was["kam"] == kam:
            continue
        for field, old, new in (("REMARKS", was["remarks"], remarks), ("KAM", was["kam"], kam)):
            if old != new:
                changed += 1
                _log(pg, d, s, None, field, "INSERT" if old is None else "DELETE" if new is None else "UPDATE", old, new, actor)
        if remarks is None and kam is None:
            pg.execute(text("DELETE FROM minehub.mines_hourly_note WHERE report_date = :d AND slot_code = :s"), {"d": d, "s": s})
        else:
            pg.execute(text("""
                INSERT INTO minehub.mines_hourly_note (report_date, slot_code, remarks, kam, entry_id, updated_by)
                VALUES (:d, :s, :r, :k, :e, :e)
                ON CONFLICT (report_date, slot_code)
                DO UPDATE SET remarks = EXCLUDED.remarks, kam = EXCLUDED.kam,
                              updated_at = now(), updated_by = EXCLUDED.updated_by"""),
                {"d": d, "s": s, "r": remarks, "k": kam, "e": actor})

    return {"action": "unchanged" if changed == 0 else "saved", "changes": changed}


# ── columns: names, identity, merge (migration 149) ─────────────────────────
#
# A column has a NAME (free, kept by day), an IDENTITY (where it is and what
# it moves -- locked once trips are filed) and an ID every trip is stored
# against. See migration 149.

SUGGEST_MIN_SCORE = 0.34      # below this a suggestion is noise
DUPLICATE_MIN_SCORE = 0.72    # the review lists pairs at least this alike
REVIEW_DAYS = 7               # "new columns" in the review: added this recently


def _need143(pg: Session) -> None:
    if not _has143(pg):
        raise HourlyError(["Changing columns is not set up yet (migration 149)."])


def _norm_tokens(label: str) -> list[str]:
    words = re.findall(r"[A-Z0-9]+", (label or "").upper())
    out: list[str] = []
    i = 0
    while i < len(words):
        w = words[i]
        # "Re- Handling" / "RE HANDLING" are one word written as two.
        if w == "RE" and i + 1 < len(words):
            out.append(w + words[i + 1]); i += 2; continue
        out.append(w); i += 1
    return out


def _similar(a: str, b: str) -> float:
    """How alike two headings are, 0..1: shared words, and the spelling."""
    from difflib import SequenceMatcher
    ta, tb = _norm_tokens(a), _norm_tokens(b)
    if not ta or not tb:
        return 0.0
    sa, sb = set(ta), set(tb)
    words = len(sa & sb) / len(sa | sb)
    # A typed start of a word counts: "nor" finds NORTH.
    prefix = sum(1 for x in sa if any(y.startswith(x) for y in sb)) / len(sa)
    spelling = SequenceMatcher(None, " ".join(ta), " ".join(tb)).ratio()
    return max(words, 0.5 * prefix + 0.5 * spelling, spelling * 0.9)


def _point(pg: Session, point_id: int) -> dict:
    r = _rows(pg, """SELECT p.*, c.code AS material_code
                       FROM minehub.mines_hourly_point p
                       JOIN minehub.material_category c USING (material_category_id)
                      WHERE p.point_id = :i""", {"i": point_id})
    if not r:
        raise HourlyError(["No such column."])
    return r[0]


def _has_trips(pg: Session, point_id: int) -> bool:
    return bool(_rows(pg, "SELECT 1 FROM minehub.mines_hourly_trip WHERE point_id = :p LIMIT 1", {"p": point_id}))


def _label_taken(pg: Session, label: str, exclude_id: int | None = None) -> dict | None:
    r = _rows(pg, """SELECT point_id, label, is_active, merged_into FROM minehub.mines_hourly_point
                      WHERE lower(btrim(label)) = lower(:l) AND (CAST(:x AS bigint) IS NULL OR point_id <> :x)""",
              {"l": label, "x": exclude_id})
    return r[0] if r else None


def _check_label(label: str | None) -> list[str]:
    if not label:
        return ["The column needs a name."]
    if len(label) > 120:
        return ["The name is longer than 120 characters."]
    return []


def _sync_current_label(pg: Session, point_id: int, actor: str) -> None:
    """The master's label is the latest name."""
    pg.execute(text("""
        UPDATE minehub.mines_hourly_point p
           SET label = (SELECT label FROM minehub.mines_hourly_point_label
                         WHERE point_id = p.point_id ORDER BY valid_from DESC LIMIT 1),
               updated_at = now(), updated_by = :e
         WHERE p.point_id = :p"""), {"p": point_id, "e": actor})


def rename_point(pg: Session, point_id: int, d: date, body: dict, actor: str) -> dict:
    """The heading reads `label` from day `d` on. Earlier days keep the name
    they had; the column, and every trip under it, stays the same."""
    _need143(pg)
    label = _clean(body.get("label"))
    p = _point(pg, point_id)
    problems = _check_label(label)
    if d > _today():
        problems.append("The date is in the future.")
    if p["merged_into"]:
        problems.append("That column was merged into another one.")
    if not problems:
        other = _label_taken(pg, label, exclude_id=point_id)
        if other:
            problems.append(f"There is already a column called {other['label']!r}. "
                            "If it is the same place, use that one (+ on the heading row).")
    if problems:
        raise HourlyError(problems)

    def label_on(day: date, before: bool) -> str | None:
        r = _rows(pg, f"""SELECT label FROM minehub.mines_hourly_point_label
                           WHERE point_id = :p AND valid_from {'<' if before else '<='} :d
                           ORDER BY valid_from DESC LIMIT 1""", {"p": point_id, "d": day})
        return r[0]["label"] if r else None

    was = label_on(d, before=False) or p["label"]
    if was == label:
        return {"point_id": point_id, "action": "unchanged"}
    if label_on(d, before=True) == label:
        # Back to the name it had before this day: the day's own name goes.
        pg.execute(text("DELETE FROM minehub.mines_hourly_point_label WHERE point_id = :p AND valid_from = :d"),
                   {"p": point_id, "d": d})
    else:
        pg.execute(text("""
            INSERT INTO minehub.mines_hourly_point_label (point_id, valid_from, label, entry_id)
            VALUES (:p, :d, :l, :e)
            ON CONFLICT (point_id, valid_from) DO UPDATE SET label = EXCLUDED.label,
                   entry_id = EXCLUDED.entry_id, entry_date = now()"""),
            {"p": point_id, "d": d, "l": label, "e": actor})
    _sync_current_label(pg, point_id, actor)
    _log(pg, d, None, point_id, "POINT", "UPDATE", was, label, actor)
    return {"point_id": point_id, "action": "saved", "label": label}


def _identity_text(r: dict) -> str:
    bits = [r.get("location_name"), f"{r['mrl']} mRL" if r.get("mrl") else None,
            r.get("material_name") or r.get("material")]
    return " · ".join(b for b in bits if b)


def suggest(pg: Session, q: str, d: date, limit: int = 8) -> list[dict]:
    """Existing columns that look like what is being typed, best first -- so
    a heading typed again is the same column, not a second one. Every name a
    column has ever had counts; a merged column answers as the one it joined."""
    q = _clean(q) or ""
    if len(q) < 2 or not _has143(pg):
        return []
    rows = _rows(pg, """
        SELECT p.point_id, COALESCE(p.merged_into, p.point_id) AS target, pl.label AS any_label
          FROM minehub.mines_hourly_point p
          JOIN minehub.mines_hourly_point_label pl ON pl.point_id = p.point_id""")
    best: dict[int, tuple[float, str]] = {}
    for r in rows:
        s = _similar(q, r["any_label"])
        if s >= SUGGEST_MIN_SCORE and s > best.get(r["target"], (0.0, ""))[0]:
            best[r["target"]] = (s, r["any_label"])
    if not best:
        return []
    on_day = {x["point_id"] for x in points(pg, d)}
    closed = set(closed_points(pg, d)["closed"])
    info = {x["point_id"]: x for x in points(pg, d, include_inactive=True) if x["point_id"] in best}
    out = []
    for pid, (score, matched) in sorted(best.items(), key=lambda kv: -kv[1][0])[:limit]:
        x = info.get(pid)
        if not x:
            continue
        status = ("on_sheet" if pid in on_day and pid not in closed else
                  "closed_today" if pid in on_day else
                  "retired" if not x["is_active"] else "later")
        out.append({"point_id": pid, "label": x["label"], "matched": matched, "score": round(score, 2),
                    "identity": _identity_text(x), "status": status})
    return out


def use_point(pg: Session, point_id: int, d: date, actor: str) -> dict:
    """Bring an existing column onto day `d`'s sheet: brought back if it was
    retired, opened if it was closed for the day."""
    _need143(pg)
    if d > _today():
        raise HourlyError(["The date is in the future."])
    p = _point(pg, point_id)
    if p["merged_into"]:
        return use_point(pg, p["merged_into"], d, actor)
    if not p["is_active"]:
        pg.execute(text("UPDATE minehub.mines_hourly_point SET is_active = TRUE, updated_at = now(), updated_by = :e WHERE point_id = :p"),
                   {"p": point_id, "e": actor})
        _log(pg, d, None, point_id, "POINT", "UPDATE", "retired", "active", actor)
    first = _rows(pg, "SELECT min(valid_from) AS f FROM minehub.mines_hourly_point_label WHERE point_id = :p", {"p": point_id})
    if first and first[0]["f"] and first[0]["f"] > d:
        # A column that started later is wanted earlier: its first name starts here.
        pg.execute(text("""UPDATE minehub.mines_hourly_point_label SET valid_from = :d
                            WHERE point_id = :p AND valid_from = :f"""), {"p": point_id, "d": d, "f": first[0]["f"]})
    if point_id in closed_points(pg, d)["closed"]:
        set_closed(pg, d, {"point_id": point_id, "closed": False}, actor)
    return {"point_id": point_id, "action": "saved"}


def _identity_problems(pg: Session, location_id: Any, mrl: str | None,
                       material_id: Any, category_id: Any) -> tuple[list[str], int | None]:
    """Problems with an identity, and the material category it comes to."""
    problems: list[str] = []
    if location_id is not None and not _rows(pg, """SELECT 1 FROM minehub.location
                                                     WHERE location_id = :i AND status = 'ACTIVE' AND location_type <> 'SITE'""",
                                             {"i": location_id}):
        problems.append("That area is not in the portal's location list.")
    if mrl and len(mrl) > 40:
        problems.append("The mRL is longer than 40 characters.")
    cat = None
    if material_id is not None:
        m = _rows(pg, """SELECT m.material_category_id FROM minehub.material m
                           JOIN minehub.material_category c USING (material_category_id)
                          WHERE m.material_id = :i AND m.status = 'ACTIVE' AND c.status = 'ACTIVE'""", {"i": material_id})
        if not m:
            problems.append("That material is not in the portal's material list.")
        else:
            cat = m[0]["material_category_id"]
            if category_id is not None and int(category_id) != cat:
                problems.append("The material does not belong to that material group.")
    elif category_id is not None:
        if not _rows(pg, "SELECT 1 FROM minehub.material_category WHERE material_category_id = :i AND status = 'ACTIVE'",
                     {"i": category_id}):
            problems.append("That material group is not in the portal's list.")
        else:
            cat = int(category_id)
    else:
        problems.append("Choose what the column moves (the material).")
    return problems, cat


def _int_or_none(v: Any) -> int | None:
    if v in (None, ""):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return -1      # an id that matches nothing, so the check names it


def add_point(pg: Session, body: dict, actor: str, d: date | None = None) -> dict:
    """A new column from day `d`: where it is and what it moves (picked from
    the portal's lists), and the heading -- built from those when not typed."""
    _need143(pg)
    d = d or _today()
    location_id = _int_or_none(body.get("location_id"))
    material_id = _int_or_none(body.get("material_id"))
    category_id = _int_or_none(body.get("material_category_id"))
    mrl = _clean(body.get("mrl"))
    problems, cat = _identity_problems(pg, location_id, mrl, material_id, category_id)
    if d > _today():
        problems.append("The date is in the future.")
    label = _clean(body.get("label"))
    if not label and not problems:
        loc = _rows(pg, "SELECT name FROM minehub.location WHERE location_id = :i", {"i": location_id}) if location_id else []
        mat = (_rows(pg, "SELECT name FROM minehub.material WHERE material_id = :i", {"i": material_id}) if material_id else
               _rows(pg, "SELECT name FROM minehub.material_category WHERE material_category_id = :i", {"i": cat}))
        label = " ".join(x for x in (loc[0]["name"] if loc else None, f"{mrl}MRL" if mrl else None,
                                     mat[0]["name"] if mat else None) if x).upper()
    problems += _check_label(label) if not problems else []
    if not problems:
        other = _label_taken(pg, label)
        if other:
            problems.append(f"There is already a column called {other['label']!r} -- pick it from the suggestions.")
    if problems:
        raise HourlyError(problems)
    pid = pg.execute(text("""
        INSERT INTO minehub.mines_hourly_point
               (label, location_id, mrl, material_category_id, material_id, sort_order, entry_id, updated_by)
        VALUES (:l, :loc, :m, :c, :mat,
                (SELECT COALESCE(max(sort_order), 0) + 10 FROM minehub.mines_hourly_point),  -- new columns go on the right
                :e, :e) RETURNING point_id"""),
        {"l": label, "loc": location_id, "m": mrl, "c": cat, "mat": material_id, "e": actor}).scalar_one()
    pg.execute(text("""INSERT INTO minehub.mines_hourly_point_label (point_id, valid_from, label, entry_id)
                       VALUES (:p, :d, :l, :e)"""), {"p": pid, "d": d, "l": label, "e": actor})
    _log(pg, d, None, pid, "POINT", "INSERT", None, label, actor)
    return {"point_id": pid, "label": label, "action": "saved"}


def set_identity(pg: Session, point_id: int, body: dict, actor: str) -> dict:
    """Correct where a column is and what it moves. A part already set cannot
    change once trips are filed (that is a new column); an empty part may
    always be filled in. Also retires or brings back a column."""
    _need143(pg)
    p = _point(pg, point_id)
    if p["merged_into"]:
        raise HourlyError(["That column was merged into another one."])
    used = _has_trips(pg, point_id)
    want = {
        "location_id": _int_or_none(body["location_id"]) if "location_id" in body else p["location_id"],
        "mrl": _clean(body["mrl"]) if "mrl" in body else p["mrl"],
        "material_id": _int_or_none(body["material_id"]) if "material_id" in body else p["material_id"],
    }
    cat_in = _int_or_none(body.get("material_category_id")) if "material_category_id" in body else (
        None if "material_id" in body and want["material_id"] is not None else p["material_category_id"])
    problems, cat = _identity_problems(pg, want["location_id"], want["mrl"], want["material_id"], cat_in)
    changes = []
    for f, old, new in (("area", p["location_id"], want["location_id"]), ("mRL", p["mrl"], want["mrl"]),
                        ("material", p["material_id"], want["material_id"]),
                        ("material group", p["material_category_id"], cat)):
        if old != new:
            if used and old is not None:
                problems.append(f"The {f} cannot change: trips are filed under this column. "
                                "If the place or material really changed, add a new column.")
            changes.append((f, old, new))
    if problems:
        raise HourlyError(sorted(set(problems), key=problems.index))
    active = bool(body["is_active"]) if "is_active" in body else p["is_active"]
    if not changes and active == p["is_active"]:
        return {"point_id": point_id, "action": "unchanged"}
    pg.execute(text("""UPDATE minehub.mines_hourly_point
                          SET location_id = :loc, mrl = :m, material_id = :mat, material_category_id = :c,
                              is_active = :a, updated_at = now(), updated_by = :e
                        WHERE point_id = :p"""),
               {"loc": want["location_id"], "m": want["mrl"], "mat": want["material_id"], "c": cat,
                "a": active, "e": actor, "p": point_id})
    for f, old, new in changes:
        _log(pg, None, None, point_id, "POINT", "UPDATE", f"{f}: {old}", f"{f}: {new}", actor)
    if active != p["is_active"]:
        _log(pg, None, None, point_id, "POINT", "UPDATE", "active" if p["is_active"] else "retired",
             "active" if active else "retired", actor)
    return {"point_id": point_id, "action": "saved"}


def merge_point(pg: Session, source_id: int, body: dict, actor: str) -> dict:
    """`source` was the same place as `into`: its trips move there, and the
    source is closed for good. Undone by unmerge_point."""
    _need143(pg)
    target_id = _int_or_none(body.get("into"))
    if target_id is None or target_id == source_id:
        raise HourlyError(["Choose the column to merge into."])
    s, t = _point(pg, source_id), _point(pg, target_id)
    problems = []
    if s["merged_into"] or t["merged_into"]:
        problems.append("One of the two columns was already merged.")
    if s["material_category_id"] != t["material_category_id"]:
        problems.append(f"{s['label']} and {t['label']} move different materials, so they are not the same column.")
    clash = _rows(pg, """SELECT a.report_date, sl.label AS slot FROM minehub.mines_hourly_trip a
                           JOIN minehub.mines_hourly_trip b ON b.report_date = a.report_date AND b.slot_code = a.slot_code
                           JOIN minehub.mines_hourly_slot sl ON sl.slot_code = a.slot_code
                          WHERE a.point_id = :s AND b.point_id = :t
                          ORDER BY a.report_date, sl.sort_order LIMIT 6""", {"s": source_id, "t": target_id})
    if clash:
        problems.append("Both columns have trips in the same hour, so they were two places: "
                        + "; ".join(f"{c['report_date']:%d %b} {c['slot']}" for c in clash[:5])
                        + (" …" if len(clash) > 5 else ""))
    if problems:
        raise HourlyError(problems)
    moved = pg.execute(text("""UPDATE minehub.mines_hourly_trip
                                  SET origin_point_id = COALESCE(origin_point_id, :s), point_id = :t,
                                      updated_at = now(), updated_by = :e
                                WHERE point_id = :s"""), {"s": source_id, "t": target_id, "e": actor}).rowcount
    pg.execute(text("DELETE FROM minehub.mines_hourly_point_day WHERE point_id = :s"), {"s": source_id})
    # Anything merged into the source now points straight at the target.
    pg.execute(text("UPDATE minehub.mines_hourly_point SET merged_into = :t WHERE merged_into = :s"),
               {"s": source_id, "t": target_id})
    pg.execute(text("""UPDATE minehub.mines_hourly_point
                          SET merged_into = :t, merged_at = now(), merged_by = :e, is_active = FALSE,
                              updated_at = now(), updated_by = :e
                        WHERE point_id = :s"""), {"s": source_id, "t": target_id, "e": actor})
    _log(pg, None, None, source_id, "POINT", "UPDATE", s["label"],
         f"merged into {t['label']} ({moved} trip rows)", actor)
    return {"action": "saved", "moved": moved}


def unmerge_point(pg: Session, source_id: int, actor: str) -> dict:
    _need143(pg)
    s = _point(pg, source_id)
    if not s["merged_into"]:
        raise HourlyError(["That column is not merged."])
    back = pg.execute(text("""UPDATE minehub.mines_hourly_trip
                                 SET point_id = :s, origin_point_id = NULL, updated_at = now(), updated_by = :e
                               WHERE origin_point_id = :s"""), {"s": source_id, "e": actor}).rowcount
    pg.execute(text("""UPDATE minehub.mines_hourly_point
                          SET merged_into = NULL, merged_at = NULL, merged_by = NULL, is_active = TRUE,
                              updated_at = now(), updated_by = :e
                        WHERE point_id = :s"""), {"s": source_id, "e": actor})
    _log(pg, None, None, source_id, "POINT", "UPDATE", "merged", f"separate again ({back} trip rows back)", actor)
    return {"action": "saved", "moved": back}


def review(pg: Session, days: int = REVIEW_DAYS) -> dict:
    """For whoever looks after the sheet: every column with its identity and
    use, the ones added lately, pairs that look like one place, and merges."""
    _need143(pg)
    cols = _rows(pg, """
        WITH lab AS (SELECT point_id, min(valid_from) AS first_from,
                            array_agg(DISTINCT label) AS names
                       FROM minehub.mines_hourly_point_label GROUP BY point_id),
             use AS (SELECT point_id, sum(trips) AS trips, count(DISTINCT report_date) AS days,
                            max(report_date) AS last_day
                       FROM minehub.mines_hourly_trip GROUP BY point_id)
        SELECT p.point_id, p.label, p.location_id, l.name AS location_name, p.mrl,
               p.material_id, m.name AS material_name, p.material_category_id, c.name AS material,
               p.is_active, p.merged_into, p.merged_at, p.merged_by, p.entry_id AS added_by, p.entry_date AS added_at,
               NULLIF(lab.first_from, DATE '1900-01-01') AS first_day, lab.names,
               COALESCE(use.trips, 0) AS trips, COALESCE(use.days, 0) AS days_used, use.last_day,
               (SELECT count(*) FROM minehub.mines_hourly_trip t WHERE t.origin_point_id = p.point_id) AS merged_rows
          FROM minehub.mines_hourly_point p
          JOIN minehub.material_category c ON c.material_category_id = p.material_category_id
          LEFT JOIN minehub.material m ON m.material_id = p.material_id
          LEFT JOIN minehub.location l ON l.location_id = p.location_id
          LEFT JOIN lab ON lab.point_id = p.point_id
          LEFT JOIN use ON use.point_id = p.point_id
         ORDER BY p.sort_order, p.point_id""")
    since = datetime.now(IST) - timedelta(days=days)
    for c in cols:
        c["locked"] = c["trips"] > 0
        c["is_new"] = c["added_at"] >= since and not str(c["added_by"]).startswith("migration")
        for k in ("added_at", "merged_at"):
            c[k] = c[k].isoformat() if c[k] else None
        for k in ("first_day", "last_day"):
            c[k] = c[k].isoformat() if c[k] else None
        c["trips"] = int(c["trips"])
    live = [c for c in cols if not c["merged_into"]]
    pairs = []
    for i, a in enumerate(live):
        for b in live[i + 1:]:
            if a["material_category_id"] != b["material_category_id"] or not (a["is_new"] or b["is_new"] or not a["is_active"] or not b["is_active"]):
                continue
            same_place = (a["location_id"] and a["location_id"] == b["location_id"]
                          and a["material_id"] == b["material_id"] and (a["mrl"] or "") == (b["mrl"] or ""))
            score = max(_similar(x, y) for x in (a["names"] or [a["label"]]) for y in (b["names"] or [b["label"]]))
            if same_place or score >= DUPLICATE_MIN_SCORE:
                pairs.append({"a": a["point_id"], "b": b["point_id"], "score": round(score, 2),
                              "reason": "same area, mRL and material" if same_place else "names look alike"})
    pairs.sort(key=lambda x: -x["score"])
    return {"days": days, "columns": cols, "duplicates": pairs[:30],
            "locations": locations(pg), "materials": materials(pg), "categories": categories(pg)}


def materials(pg: Session) -> list[dict]:
    return _rows(pg, """SELECT m.material_id, m.name, m.material_category_id, c.name AS category
                          FROM minehub.material m JOIN minehub.material_category c USING (material_category_id)
                         WHERE m.status = 'ACTIVE' AND c.status = 'ACTIVE'
                         ORDER BY c.sort_order, m.name""")


# ── history ─────────────────────────────────────────────────────────────────
def history(pg: Session, d: date, limit: int = 300) -> list[dict]:
    rows = _rows(pg, """
        SELECT g.slot_code, s.label AS slot_label, g.point_id, p.label AS point_label,
               g.field, g.action, g.old_value, g.new_value, g.entry_id, g.entry_date
          FROM minehub.mines_hourly_log g
          LEFT JOIN minehub.mines_hourly_slot s ON s.slot_code = g.slot_code
          LEFT JOIN minehub.mines_hourly_point p ON p.point_id = g.point_id
         WHERE g.report_date = :d
         ORDER BY g.entry_date DESC, g.log_id DESC
         LIMIT :n""", {"d": d, "n": limit})
    for r in rows:
        r["entry_date"] = r["entry_date"].isoformat() if r["entry_date"] else None
    return rows


# ── the fixed grid: locations x four materials (migration 205) ───────────────
#
# The mine fixed where trips are reported from, and any of four materials can
# come from any of those places at any hour. So a day is entered as one grid
# per material -- hours down, the fixed locations across, an optional mRL
# under each location. Both lists are data (mines_hourly_grid_location,
# mines_hourly_grid_material); nothing here names a place or a material.
#
# Storage is unchanged: a cell is still a mines_hourly_trip against a
# mines_hourly_point, and the point is location x material x mRL, found or
# made the first time the grid needs it. Everything that reads trips -- the
# Hourly Production MIS above all -- reads them exactly as before.
#
# A day filed before the grid, whose trips sit on columns the grid has no
# place for, keeps opening in the sheet layout it was filed in.

def _grid_ready(pg: Session) -> bool:
    return pg.execute(text(
        "SELECT to_regclass('minehub.mines_hourly_grid_location') IS NOT NULL "
        "   AND to_regclass('minehub.mines_hourly_grid_material') IS NOT NULL")).scalar_one()


def grid_locations(pg: Session) -> list[dict]:
    return _rows(pg, """
        SELECT g.location_id, g.label, g.is_additional, l.name AS location_name
          FROM minehub.mines_hourly_grid_location g
          JOIN minehub.location l ON l.location_id = g.location_id
         WHERE g.is_active AND l.status = 'ACTIVE'
         ORDER BY g.is_additional, g.sort_order, g.label""")


def grid_materials(pg: Session) -> list[dict]:
    return _rows(pg, """
        SELECT code, label, material_category_id, material_id
          FROM minehub.mines_hourly_grid_material
         WHERE is_active ORDER BY sort_order, code""")


def _material_of(point: dict, mats: list[dict]) -> str | None:
    """The grid material a point counts as: the one naming its material; else
    the one of its category that names none; else its category's only one."""
    same_cat = [m for m in mats if m["material_category_id"] == point["material_category_id"]]
    for m in same_cat:
        if m["material_id"] is not None and m["material_id"] == point["material_id"]:
            return m["code"]
    if point["material_id"] is not None and any(m["material_id"] == point["material_id"] for m in mats):
        return None
    loose = [m for m in same_cat if m["material_id"] is None]
    if loose:
        return loose[0]["code"]
    return same_cat[0]["code"] if len(same_cat) == 1 else None


def _norm_mrl(v: Any) -> str | None:
    s = _clean(v)
    return s.upper() if s else None


def _grid_points(pg: Session, locs: list[dict], mats: list[dict]) -> dict[int, dict]:
    """Every live point the grid has a place for: {point_id: {location_id, material, mrl}}."""
    loc_ids = [x["location_id"] for x in locs]
    if not loc_ids:
        return {}
    out: dict[int, dict] = {}
    for p in _rows(pg, """
            SELECT point_id, location_id, mrl, material_category_id, material_id, is_active
              FROM minehub.mines_hourly_point
             WHERE merged_into IS NULL AND location_id = ANY(:locs)
             ORDER BY is_active DESC, point_id""", {"locs": loc_ids}):
        code = _material_of(p, mats)
        if code:
            out[p["point_id"]] = {"location_id": p["location_id"], "material": code,
                                  "mrl": _norm_mrl(p["mrl"]), "is_active": p["is_active"]}
    return out


def _grid_day(pg: Session, d: date) -> dict | None:
    """Day `d` as the grid, or None when it cannot be shown as one: the grid is
    not set up, a trip sits on a column the grid has no place for, or one
    location carries one material under two mRLs on the day."""
    if not _grid_ready(pg):
        return None
    locs, mats = grid_locations(pg), grid_materials(pg)
    gp = _grid_points(pg, locs, mats)
    cells, mrl, used = [], {}, {}
    for t in _rows(pg, "SELECT slot_code, point_id, trips FROM minehub.mines_hourly_trip WHERE report_date = :d", {"d": d}):
        g = gp.get(t["point_id"])
        if g is None:
            return None
        key = (g["location_id"], g["material"])
        if used.setdefault(key, t["point_id"]) != t["point_id"]:
            return None
        mrl[key] = g["mrl"]
        cells.append({"slot_code": t["slot_code"], "location_id": g["location_id"],
                      "material": g["material"], "trips": t["trips"]})
    return {
        "grid_locations": [{"location_id": x["location_id"], "label": x["label"],
                            "is_additional": x["is_additional"], "location_name": x["location_name"]} for x in locs],
        "grid_materials": [{"code": m["code"], "label": m["label"]} for m in mats],
        "grid_cells": cells,
        "grid_mrl": [{"location_id": k[0], "material": k[1], "mrl": v} for k, v in mrl.items() if v],
    }


def _grid_point(pg: Session, d: date, loc: dict, mat: dict, mrl: str | None,
                gp: dict[int, dict], actor: str) -> int:
    """The point for location x material x mRL: the existing one, else a new
    one named the way the sheet named its columns."""
    for pid, g in gp.items():
        if g["location_id"] == loc["location_id"] and g["material"] == mat["code"] and g["mrl"] == mrl:
            if not g["is_active"]:
                pg.execute(text("UPDATE minehub.mines_hourly_point SET is_active = TRUE, updated_at = now(), updated_by = :e "
                                "WHERE point_id = :p"), {"p": pid, "e": actor})
                _log(pg, d, None, pid, "POINT", "UPDATE", "retired", "active", actor)
                g["is_active"] = True
            return pid
    base = " ".join(x for x in (loc["label"], f"{mrl}MRL" if mrl else None, mat["label"]) if x).upper()
    label, n = base, 2
    while _label_taken(pg, label):
        label, n = f"{base} ({n})", n + 1
    pid = pg.execute(text("""
        INSERT INTO minehub.mines_hourly_point
               (label, location_id, mrl, material_category_id, material_id, sort_order, entry_id, updated_by)
        VALUES (:l, :loc, :m, :c, :mat, (SELECT COALESCE(max(sort_order), 0) + 10 FROM minehub.mines_hourly_point),
                :e, :e) RETURNING point_id"""),
        {"l": label, "loc": loc["location_id"], "m": mrl, "c": mat["material_category_id"],
         "mat": mat["material_id"], "e": actor}).scalar_one()
    if _has143(pg):
        pg.execute(text("""INSERT INTO minehub.mines_hourly_point_label (point_id, valid_from, label, entry_id)
                           VALUES (:p, :d, :l, :e)"""), {"p": pid, "d": d, "l": label, "e": actor})
    _log(pg, d, None, pid, "POINT", "INSERT", None, label, actor)
    gp[pid] = {"location_id": loc["location_id"], "material": mat["code"], "mrl": mrl, "is_active": True}
    return pid


def save_grid(pg: Session, d: date, body: dict, actor: str) -> dict:
    """Day `d` from the grid: body = {"layout": "grid",
    "cells": [{slot_code, location_id, material, trips}],
    "mrl": [{location_id, material, mrl}], "notes": [{slot_code, remarks, kam}]}.
    Turned into point cells and saved by save_day, which checks and logs."""
    if not _grid_ready(pg):
        raise HourlyError(["The fixed-location form is not set up yet (migration 205)."])
    if _grid_day(pg, d) is None:
        raise HourlyError(["This day was filed in the earlier sheet layout. Open it again to edit it there."])
    cells, mrls = body.get("cells") or [], body.get("mrl") or []
    if not isinstance(cells, list) or not isinstance(mrls, list):
        raise HourlyError(["The edits are not in the expected shape."])

    locs = {x["location_id"]: x for x in grid_locations(pg)}
    mats = {m["code"]: m for m in grid_materials(pg)}
    gp = _grid_points(pg, list(locs.values()), list(mats.values()))
    problems: list[str] = []

    def key_of(c: dict) -> tuple[int, str] | None:
        try:
            loc = int(c.get("location_id"))
        except (TypeError, ValueError):
            loc = None
        mat = c.get("material")
        if loc not in locs:
            problems.append(f"Unknown location {c.get('location_id')!r}.")
            return None
        if mat not in mats:
            problems.append(f"Unknown material {mat!r}.")
            return None
        return loc, mat

    # what the day holds now: one point per location x material
    now_point: dict[tuple[int, str], int] = {}
    now_trips: dict[tuple[int, str], dict[str, int]] = {}
    for t in _rows(pg, "SELECT slot_code, point_id, trips FROM minehub.mines_hourly_trip WHERE report_date = :d", {"d": d}):
        g = gp[t["point_id"]]
        k = (g["location_id"], g["material"])
        now_point[k] = t["point_id"]
        now_trips.setdefault(k, {})[t["slot_code"]] = t["trips"]

    want_mrl: dict[tuple[int, str], str | None] = {}
    for m in mrls:
        k = key_of(m)
        if k is None:
            continue
        v = _norm_mrl(m.get("mrl"))
        if v and len(v) > 40:
            problems.append(f"{locs[k[0]]['label']} {k[1]}: the mRL is longer than 40 characters.")
            continue
        want_mrl[k] = v
    typed: dict[tuple[int, str], dict[str, Any]] = {}
    for c in cells:
        k = key_of(c)
        if k is not None:
            typed.setdefault(k, {})[c.get("slot_code")] = c.get("trips")
    if problems:
        raise HourlyError(problems)

    out_cells: list[dict] = []
    for k in set(want_mrl) | set(typed):
        loc, mat = locs[k[0]], mats[k[1]]
        cur = now_point.get(k)
        mrl = want_mrl[k] if k in want_mrl else (gp[cur]["mrl"] if cur else None)
        edits = typed.get(k, {})
        moving = cur is not None and gp[cur]["mrl"] != mrl
        # the day's figures for this column after the edits
        final = {**now_trips.get(k, {}), **edits} if moving else edits
        if not any(v not in (None, "") for v in final.values()) and not moving:
            # only clears (or an mRL with no figures): nothing new to place
            if cur is not None:
                out_cells += [{"slot_code": s, "point_id": cur, "trips": v} for s, v in edits.items()]
            continue
        target = _grid_point(pg, d, loc, mat, mrl, gp, actor) if any(
            v not in (None, "") for v in final.values()) else cur
        if moving and target != cur:
            out_cells += [{"slot_code": s, "point_id": cur, "trips": None} for s in now_trips.get(k, {})]
        out_cells += [{"slot_code": s, "point_id": target, "trips": None if v in (None, "") else v}
                      for s, v in final.items()]
    return save_day(pg, d, {"cells": out_cells, "notes": body.get("notes") or []}, actor)
