"""The mine's single location list, and what is not yet on it.

This module reads and maintains minehub.location as the master, and records
which rows of the three older lists -- mine_face, mines_rom_location and the
shift-wise form's dsr_location -- are the same ground as which location.

It repoints nothing: every form still writes exactly where it wrote before.
What a placement does is fill the master_location_id that migrations 154,
155 and 156 put beside each of those keys, so a row can be read as a place
on the master without any reader knowing which list it came from.

── WHY A MAP RATHER THAN A RENUMBERING ─────────────────────────────────────
face_no and location_id are both small integers starting at 1 and they mean
different places. Face 4 is Pit Bottom West; location 4 is East. Face 8 is
North ob; location 8 is MRL. So there is no arithmetic that turns one into
the other, and location_source_link is the only thing that may be trusted to
say which is which. Nothing here ever guesses that mapping.

── SUGGEST, NEVER DECIDE ───────────────────────────────────────────────────
The same rule migration 148 established for spellings. A face whose name
resembles a location is OFFERED, with everything the person needs to judge it
-- including what is already linked to that location, because the commonest
wrong merge is a second face being pulled onto ground the first face already
holds. 'East ob' looks like location 'East', but location 'East' is already
Pit Bottom East, and whether those are one place is a question for the mine,
not for a string comparison.

── normalise AND looks_like_typo ARE IMPORTED, NOT RE-WRITTEN ──────────────
They live in mine_face_resolve. The rule that decides whether two wordings
are the same place must have exactly one definition, or the master and the
excavation upload will disagree about it and nobody will notice until a
duplicate appears. See that module for why a plain similarity threshold
cannot work here.
"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.mine_face_resolve import looks_like_typo, normalise

#: The older masters this module can place onto location. Anything else is
#: refused rather than silently accepted: the string is half a primary key.
#:
#: dsr_location is the shift-wise form's own 20-row list, added by migration
#: 156. It is not this repository's table -- see that file -- but it is a
#: list of the mine's places, so it is placed onto the master like the rest.
SOURCES = ("mine_face", "mines_rom_location", "dsr_location")

#: How to find the rows a source row owns, per source. mine_face and
#: mines_rom_location are keyed by integer; the shift-wise form stores its
#: place as free text, so dsr rows are found by name through dsr_location.
#: :s is the source_id in every case.
_ROW_MATCH = {
    "mine_face": "loc_id = :s",
    "mines_rom_location": "location_id = :s",
    "dsr_location": ("lower(btrim(location)) = (SELECT lower(btrim(d.name)) "
                     "FROM minehub.dsr_location d WHERE d.location_id = :s)"),
}

#: The one join that turns a (source_table, source_id) pair into a name,
#: written once because four queries need it and they must agree.
_SOURCE_NAME_JOIN = """
          LEFT JOIN minehub.mine_face f
                 ON s.source_table = 'mine_face' AND f.face_no = s.source_id
          LEFT JOIN minehub.mines_rom_location r
                 ON s.source_table = 'mines_rom_location'
                AND r.location_id = s.source_id
          LEFT JOIN minehub.dsr_location g
                 ON s.source_table = 'dsr_location'
                AND g.location_id = s.source_id
"""

#: What a location may be. Mirrors the CHECK on minehub.location, widened by
#: migration 151 with OTHER for the places the mine has not classified yet.
LOCATION_TYPES = (
    "SITE", "PIT", "BENCH", "FACE", "STOCKYARD", "STOCKPILE", "ROM",
    "PLANT", "GATE", "WEIGHBRIDGE", "WORKSHOP", "FUEL_POINT", "DUMP",
    "SUMP", "ROAD", "OTHER",
)

FACE_KINDS = ("ORE", "OB", "ORE_OB")

#: Words that say what a place YIELDS rather than where it is. The mine names
#: its faces "North ob", "West ore&ob", "South West Ore" -- the ground is the
#: compass word and the rest is the product. Stripped only to offer a
#: suggestion; never to resolve anything.
_YIELD_WORDS = {"ore", "ob", "and", "cum", "mt"}


def _bare_place(norm: str) -> str:
    """'north ob' -> 'north'. What is left when the yield words are removed."""
    kept = [w for w in norm.split() if w not in _YIELD_WORDS]
    return " ".join(kept)


# ── reading the master ──────────────────────────────────────────────────────

def locations(db: Session, include_inactive: bool = True) -> list[dict]:
    """Every location, with how much each form has filed against it.

    The counts are what make this a master somebody can maintain rather than
    a list: a place carrying no rows anywhere is a candidate for deletion,
    and a place carrying rows in three forms is one nobody may rename
    casually.

    mines_hourly_point is counted here because it carries a location_id into
    this master too -- the hourly module was already on the master list before
    this screen existed. The count was dropped for a day in December 2026
    while that table was live with no CREATE TABLE in minehub/migrations/,
    since a branch does not read a table it has not declared; migration 146
    declared it and the count came back.
    """
    where = "" if include_inactive else "WHERE l.status = 'ACTIVE'"
    rows = db.execute(text(f"""
        SELECT l.location_id, l.code, l.name, l.location_type, l.parent_id,
               p.name AS parent_name, l.face_kind, l.rl_metres, l.status,
               l.note, l.created_by, l.updated_at,
               (SELECT count(*) FROM minehub.location_alias a
                 WHERE a.location_id = l.location_id)        AS aliases,
               (SELECT count(*) FROM minehub.location_source_link s
                 WHERE s.location_id = l.location_id
                   AND s.status = 'CONFIRMED')               AS linked_sources,
               (SELECT count(*) FROM minehub.face_plan f
                 WHERE f.location_id = l.location_id)        AS face_plan_rows,
               (SELECT count(*) FROM minehub.mines_hourly_point h
                 WHERE h.location_id = l.location_id)        AS hourly_rows
          FROM minehub.location l
          LEFT JOIN minehub.location p ON p.location_id = l.parent_id
          {where}
         ORDER BY l.location_type, l.name
    """)).mappings().all()
    return [dict(r) for r in rows]


def aliases(db: Session) -> list[dict]:
    return [dict(r) for r in db.execute(text("""
        SELECT a.alias_norm, a.alias_text, a.location_id, l.name AS location_name,
               a.origin, a.first_seen_in, a.entry_id, a.updated_at
          FROM minehub.location_alias a
          JOIN minehub.location l ON l.location_id = a.location_id
         ORDER BY l.name, a.alias_text
    """)).mappings().all()]


def placed(db: Session) -> list[dict]:
    """Every source row somebody has placed, so a placement can be undone.

    Without this the screen is a one-way door: a placed row leaves the
    unplaced panel and there is nothing on the page that mentions it again.
    A mis-click would then only be undoable by somebody with database access,
    which is not a design -- it is a defect with a workaround.
    """
    return [dict(r) for r in db.execute(text("""
        SELECT s.source_table, s.source_id, s.location_id, s.status, s.note,
               s.entry_id, s.updated_at,
               coalesce(f.name, r.name, g.name) AS name,
               l.name AS location_name, l.code AS location_code,
               l.location_type
          FROM minehub.location_source_link s
          JOIN minehub.location l ON l.location_id = s.location_id
          """ + _SOURCE_NAME_JOIN + """
         ORDER BY l.name, s.source_table, s.source_id
    """)).mappings().all()]


# ── what is not on the master yet ───────────────────────────────────────────

def _sources(db: Session) -> list[dict]:
    """Every row of the two older masters, with the weight of data behind it.

    The row counts are the whole point of showing them: a face carrying
    1,041 day-wise rows and one carrying none are the same one line on a
    screen, and they are not the same decision.
    """
    out: list[dict] = []
    for r in db.execute(text("""
        SELECT f.face_no AS source_id, f.name, f.face_kind, f.status,
               (SELECT count(*) FROM minehub.excavation_plan e
                 WHERE e.loc_id = f.face_no) AS plan_rows,
               (SELECT count(*) FROM minehub.day_wise_excavation w
                 WHERE w.loc_id = f.face_no) AS daywise_rows
          FROM minehub.mine_face f ORDER BY f.face_no
    """)).mappings().all():
        d = dict(r)
        d.update(source_table="mine_face",
                 rows=int(d["plan_rows"]) + int(d["daywise_rows"]))
        out.append(d)

    for r in db.execute(text("""
        SELECT l.location_id AS source_id, l.name, l.is_active, l.note,
               (SELECT count(*) FROM minehub.mines_rom_entry e
                 WHERE e.location_id = l.location_id) AS rom_rows,
               (SELECT count(*) FROM minehub.mines_rom_stack_line s
                 WHERE s.location_id = l.location_id) AS stack_rows
          FROM minehub.mines_rom_location l ORDER BY l.location_id
    """)).mappings().all():
        d = dict(r)
        d.update(source_table="mines_rom_location",
                 face_kind=None,
                 status="ACTIVE" if d.pop("is_active", True) else "INACTIVE",
                 rows=int(d["rom_rows"]) + int(d["stack_rows"]))
        out.append(d)

    # The shift-wise form. Its rows name their place in free text, so they
    # are counted by name rather than by key -- see migration 156.
    for r in db.execute(text("""
        SELECT d.location_id AS source_id, d.name, d.is_active, d.sort_order,
               (SELECT count(*) FROM minehub.dsr_unit_shift t
                 WHERE lower(btrim(t.location)) = lower(btrim(d.name)))
                                                   AS shift_rows
          FROM minehub.dsr_location d ORDER BY d.location_id
    """)).mappings().all():
        d = dict(r)
        d.update(source_table="dsr_location",
                 face_kind=None,
                 status="ACTIVE" if d.pop("is_active", True) else "INACTIVE",
                 rows=int(d["shift_rows"]))
        out.append(d)
    return out


def unplaced(db: Session) -> list[dict]:
    """Source rows with no CONFIRMED link, each with a suggestion to judge.

    `how` says how the suggestion was reached, and is the thing a person
    should read before accepting it:

      alias   a wording already agreed points at this location
      name    the names match once normalised
      bare    they match after the yield words are dropped -- 'North ob'
              against 'North'. The weakest of the four, and the one most
              likely to be wrong, because the mine's compass words name both
              a pit zone and several faces within it.
      typo    a slip of the pen, by the word-aware rule
      (none)  nothing resembled it

    `taken_by` lists what is ALREADY linked to the suggested location. A
    non-empty list means accepting the suggestion merges this source row into
    ground another row already holds, which is sometimes right and is never
    something to do without looking.

    `taken_by_same_name` separates the one case where it is NOT a merge of
    two places. The shift-wise form calls its places exactly what the
    excavation plan calls them -- 'Pit Bottom East' appears in dsr_location
    and in mine_face -- so every one of those 20 rows lands on ground a face
    already holds. That is not two places being conflated; it is one place
    named identically in two forms, which is precisely what the master is
    for. The flag is true only when EVERY holder's wording normalises to
    this row's own, so a genuine merge of differing names still warns.
    """
    linked = {(r[0], r[1]): r[2] for r in db.execute(text(
        "SELECT source_table, source_id, location_id FROM minehub.location_source_link "
        "WHERE status = 'CONFIRMED'")).all()}

    locs = [dict(r) for r in db.execute(text(
        "SELECT location_id, code, name, location_type, status "
        "FROM minehub.location")).mappings().all()]
    for l in locs:
        l["norm"] = normalise(l["name"])
        l["bare"] = _bare_place(l["norm"])

    alias_map = {r[0]: r[1] for r in db.execute(text(
        "SELECT alias_norm, location_id FROM minehub.location_alias")).all()}

    # What each location already answers for, so a merge is visible.
    holds: dict[int, list[str]] = {}
    holds_norm: dict[int, set[str]] = {}
    for r in db.execute(text("""
        SELECT s.location_id, s.source_table, s.source_id,
               coalesce(f.name, r.name, g.name) AS name
          FROM minehub.location_source_link s
          """ + _SOURCE_NAME_JOIN + """
         WHERE s.status = 'CONFIRMED'
    """)).all():
        holds.setdefault(int(r[0]), []).append(f"{r[1]} #{r[2]} {r[3]}")
        holds_norm.setdefault(int(r[0]), set()).add(normalise(r[3] or ""))

    by_id = {l["location_id"]: l for l in locs}
    out: list[dict] = []
    for s in _sources(db):
        key = (s["source_table"], s["source_id"])
        if key in linked:
            continue
        norm = normalise(s["name"])
        bare = _bare_place(norm)
        hit, how = None, None

        if norm in alias_map:
            hit, how = alias_map[norm], "alias"
        if hit is None:
            m = next((l for l in locs if l["norm"] == norm), None)
            if m:
                hit, how = m["location_id"], "name"
        if hit is None and bare:
            m = next((l for l in locs if l["bare"] == bare), None)
            if m:
                hit, how = m["location_id"], "bare"
        if hit is None:
            near = [l for l in locs if looks_like_typo(norm, l["norm"])]
            if len(near) == 1:
                hit, how = near[0]["location_id"], "typo"

        sug = by_id.get(hit) if hit else None
        out.append({**s, "norm": norm,
                    "suggest": hit, "how": how,
                    "suggest_name": sug["name"] if sug else None,
                    "suggest_code": sug["code"] if sug else None,
                    "suggest_type": sug["location_type"] if sug else None,
                    "taken_by": holds.get(hit, []) if hit else [],
                    "taken_by_same_name": bool(
                        hit and holds_norm.get(hit)
                        and holds_norm[hit] == {norm})})
    out.sort(key=lambda d: (-d["rows"], d["source_table"], d["source_id"]))
    return out


# ── writing, only when somebody has said to ─────────────────────────────────

def remember(db: Session, raw: str, location_id: int, who: str,
             first_seen_in: str | None = None,
             origin: str = "CONFIRMED") -> str:
    """Write down that this wording means this location."""
    key = normalise(raw)
    if not key:
        raise ValueError("A wording cannot be blank.")
    db.execute(text("""
        INSERT INTO minehub.location_alias
               (alias_norm, alias_text, location_id, origin, first_seen_in,
                entry_id, updated_by, updated_at)
        VALUES (:k, :t, :l, :o, :src, :who, :who, now())
        ON CONFLICT (alias_norm) DO UPDATE
           SET location_id = EXCLUDED.location_id,
               alias_text  = EXCLUDED.alias_text,
               origin      = EXCLUDED.origin,
               updated_by  = EXCLUDED.updated_by,
               updated_at  = now()
    """), {"k": key[:80], "t": raw.strip()[:80], "l": location_id,
           "o": origin, "src": first_seen_in, "who": who[:32]})
    return key


#: Tables that carry master_location_id beside a reference to one of the
#: older masters. Migrations 154, 155 and 156.
#:
#: Each has a trigger that fills master_location_id on every write, but a
#: trigger only sees writes to its own table -- it cannot see a source row
#: being PLACED here, which is the event that changes the answer for every
#: row already filed.
_ROW_TABLES: dict[str, tuple[str, ...]] = {
    "mine_face": ("excavation_plan", "day_wise_excavation"),
    "mines_rom_location": ("mines_rom_entry", "mines_rom_stack_line"),
    "dsr_location": ("dsr_unit_shift",),
}


def refill_source_rows(db: Session, source_table: str, source_id: int,
                       location_id: int | None) -> dict[str, int]:
    """Point the rows already filed against a source row at its new place.

    Called when a source row is placed (location_id given) or un-placed
    (None). The triggers handle every future write; this is the past. Without
    it, placing a face would leave 1,737 existing rows saying NULL while new
    rows said East, and the two would be read as different places.
    """
    match = _ROW_MATCH[source_table]
    out: dict[str, int] = {}
    for t in _ROW_TABLES.get(source_table, ()):
        out[t] = db.execute(text(
            f"UPDATE minehub.{t} SET master_location_id = :l "
            f"WHERE {match} AND master_location_id IS DISTINCT FROM :l"),
            {"l": location_id, "s": source_id}).rowcount
    return out


def link(db: Session, source_table: str, source_id: int, location_id: int,
         who: str, note: str | None = None) -> dict:
    """Record that a source row is the same ground as a location.

    Also remembers the source row's own name as an alias, so the wording that
    reached the older master resolves on the new one without being asked
    again -- which is the whole mechanism by which a duplicate stops being
    created. The rows already filed against it are repointed in the same
    transaction -- see refill_source_rows.
    """
    if source_table not in SOURCES:
        raise ValueError(f"{source_table!r} is not a master this can place.")

    name = db.execute(text({
        "mine_face":
            "SELECT name FROM minehub.mine_face WHERE face_no = :i",
        "mines_rom_location":
            "SELECT name FROM minehub.mines_rom_location WHERE location_id = :i",
        "dsr_location":
            "SELECT name FROM minehub.dsr_location WHERE location_id = :i",
    }[source_table]), {"i": source_id}).scalar()
    if name is None:
        raise ValueError(f"{source_table} #{source_id} does not exist.")
    if db.execute(text("SELECT 1 FROM minehub.location WHERE location_id = :l"),
                  {"l": location_id}).scalar() is None:
        raise ValueError(f"Location {location_id} is not on the master.")

    db.execute(text("""
        INSERT INTO minehub.location_source_link
               (source_table, source_id, location_id, status, note,
                entry_id, updated_by, updated_at)
        VALUES (:t, :i, :l, 'CONFIRMED', :note, :who, :who, now())
        ON CONFLICT (source_table, source_id) DO UPDATE
           SET location_id = EXCLUDED.location_id,
               status      = 'CONFIRMED',
               note        = EXCLUDED.note,
               updated_by  = EXCLUDED.updated_by,
               updated_at  = now()
    """), {"t": source_table, "i": source_id, "l": location_id,
           "note": note, "who": who[:32]})
    remember(db, name, location_id, who, first_seen_in=source_table)
    rows = refill_source_rows(db, source_table, source_id, location_id)
    return {"source_table": source_table, "source_id": source_id,
            "location_id": location_id, "name": name, "rows_repointed": rows}


def create_location(db: Session, name: str, location_type: str, who: str, *,
                    code: str | None = None, parent_id: int | None = None,
                    face_kind: str | None = None, rl_metres=None,
                    note: str | None = None) -> int:
    """Add a place to the master, refusing one that is already there.

    The refusal is by NORMALISED name, not by the raw text, so 'North-West
    OB' cannot be added beside 'North West OB'. That is the duplicate this
    whole exercise exists to prevent, and the check belongs here rather than
    in a UNIQUE constraint because the database does not hold the
    normalisation rule -- see mine_face_resolve for why it must not.
    """
    nm = (name or "").strip()
    if not nm:
        raise ValueError("A location needs a name.")
    if location_type not in LOCATION_TYPES:
        raise ValueError(f"{location_type!r} is not a location type.")
    if face_kind and face_kind not in FACE_KINDS:
        raise ValueError(f"{face_kind!r} is not ORE, OB or ORE_OB.")

    key = normalise(nm)
    for r in db.execute(text(
            "SELECT location_id, name FROM minehub.location")).all():
        if normalise(r[1]) == key:
            raise ValueError(
                f"Location {r[0]} is already called {r[1]!r}. Two records for "
                "one place is what this list exists to stop.")
    if key in {normalise(a["alias_text"]) for a in aliases(db)}:
        hit = next(a for a in aliases(db) if normalise(a["alias_text"]) == key)
        raise ValueError(
            f"{nm!r} is already a wording for {hit['location_name']!r} "
            f"(location {hit['location_id']}).")

    cd = (code or nm.upper().replace(" ", "-"))[:40]
    n = 2
    while db.execute(text("SELECT 1 FROM minehub.location WHERE code = :c"),
                     {"c": cd}).scalar():
        cd = f"{(code or nm.upper().replace(' ', '-'))[:36]}-{n}"
        n += 1

    loc = db.execute(text("""
        INSERT INTO minehub.location
               (code, name, location_type, parent_id, face_kind, rl_metres,
                status, note, created_by)
        VALUES (:c, :n, :t, :p, :fk, :rl, 'ACTIVE', :note, :who)
     RETURNING location_id
    """), {"c": cd, "n": nm[:120], "t": location_type, "p": parent_id,
           "fk": face_kind, "rl": rl_metres, "note": note,
           "who": who[:32]}).scalar()
    remember(db, nm, int(loc), who)
    return int(loc)
