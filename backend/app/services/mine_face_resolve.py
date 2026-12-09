"""Turning what a spreadsheet calls a face into which face it is.

The mine's monthly excavation plan heads its columns with the name of a
working face, and nobody types that name the same way twice. Seventeen faces
have been filed under seventy spellings. This module is the one place that
decides which face a wording means, and -- just as important -- when it
refuses to decide.

── THE THREE STEPS, FIRST HIT WINS ─────────────────────────────────────────
1. ALIAS      the wording is in mine_face_alias. Authoritative, silent.
2. NAME       the normalised wording equals an ACTIVE face's own normalised
              name. Silent, and the alias is written so step 1 catches it
              next month.
3. NEW        nothing matched. The face is new, and a person is shown it
              before anything is created.

At step 3 a typo check runs, but ONLY to put a suggestion in front of that
person. It never resolves anything on its own.

── WHY THE TYPO CHECK CANNOT BE A SIMILARITY THRESHOLD ─────────────────────
Measured on the faces this mine actually works:

    'Pit Bottom East' vs 'Pit Bottom West'   0.933   DIFFERENT FACES
    'West orer&ob'    vs 'West ore&ob'       0.968   a typo

There is no threshold between them, and the pair that scores 0.933 is two
faces being mined at the same time. A ratio alone would merge them.

So the rule is word-aware instead. Two wordings are a slip of the pen only
when they have the same number of words and differ in at most ONE of them,
that one differing by characters rather than being another word -- and never
when the difference is a compass point. 'East' and 'West' are four letters
apart in a way that means two ends of the pit.

Checked against every spelling in thirteen months of filed plan: of the 37
that do not match a face name exactly, it proposes a face for 5 -- 'nort ob',
'noth ob', 'wesdt ore and ob', 'west olre and ob', 'west orer and ob' -- and
every one is the face those rows were actually filed against. It proposes
nothing for the other 32, including every shorthand like 'west ob' that
history shows meaning more than one face. Zero wrong answers.

── WHAT IS DELIBERATELY NOT HERE ───────────────────────────────────────────
No match against INACTIVE faces for resolution. A retired face must not start
collecting plan rows again because its name resembles this month's heading.
It is only consulted when a NEW face is about to be created, to offer
reactivation instead of a second row -- which is what stops 'North OB'
becoming a new face beside the retired 'North ob' it already is.
"""
from __future__ import annotations

import difflib
import re

from sqlalchemy import text
from sqlalchemy.orm import Session

#: Words that place a face in the pit. A difference in one of these is never
#: a typo: it is the other side of the mine.
DIRECTION = {
    "east", "west", "north", "south", "ne", "nw", "se", "sw",
    "e", "w", "n", "s", "central", "middle", "upper", "lower",
    "left", "right", "top", "bottom",
}

#: Per-word similarity below which two words are different words, not a slip.
_WORD_RATIO = 0.80
#: Looser bar when one side is a known compass word and the other is not a
#: word we know -- 'wesdt' for 'west'.
_DIRECTION_RATIO = 0.75


def normalise(s: str | None) -> str:
    """The key a wording is stored and matched under.

    Lower case, '&' spelled out, every run of punctuation reduced to one
    space, trimmed. 'North-West OB', 'North West OB' and 'north west  ob'
    are one key, so the mine does not have to be consistent about hyphens.

    This is the ONLY definition of the rule. The database stores the result
    and does not compute it, so the two cannot drift.
    """
    t = (s or "").strip().lower().replace("&", " and ")
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def looks_like_typo(a: str, b: str) -> bool:
    """Do two normalised wordings differ only by a slip of the pen?

    Conservative on purpose. Used to SUGGEST a face to a person, never to
    choose one. Returning False costs a dropdown selection; returning True
    wrongly would put one face's tonnage on another.
    """
    wa, wb = a.split(), b.split()
    if not wa or len(wa) != len(wb):
        return False

    slipped = 0
    for x, y in zip(wa, wb):
        if x == y:
            continue
        x_dir, y_dir = x in DIRECTION, y in DIRECTION
        if x_dir and y_dir:
            return False                    # east vs west: a different place
        ratio = difflib.SequenceMatcher(None, x, y).ratio()
        if x_dir or y_dir:
            # One is a compass word and the other is not a word we know.
            # That is a misspelling of it, if it is close enough.
            if ratio < _DIRECTION_RATIO:
                return False
        elif ratio < _WORD_RATIO or abs(len(x) - len(y)) > 2:
            return False
        slipped += 1
    return slipped == 1


# ── reading the master ──────────────────────────────────────────────────────

def _faces(db: Session) -> list[dict]:
    return [{"face_no": r[0], "name": r[1], "face_kind": r[2], "status": r[3],
             "norm": normalise(r[1])}
            for r in db.execute(text(
                "SELECT face_no, name, face_kind, status FROM mine_face "
                "ORDER BY face_no")).all()]


def _aliases(db: Session) -> dict[str, int]:
    return {r[0]: r[1] for r in db.execute(text(
        "SELECT alias_norm, face_no FROM mine_face_alias")).all()}


def resolve(db: Session, headings: list[str]) -> list[dict]:
    """Each sheet heading, and which face it is -- or that it is new.

    Returns one record per DISTINCT heading, in the order first seen. Writes
    nothing: deciding what a heading means and acting on it are two steps, so
    that looking at a file is never an irreversible act.

    `how` is one of:
      alias   resolved from mine_face_alias
      name    resolved against an active face's own name
      typo    NOT resolved -- a suggestion is offered and must be confirmed
      new     NOT resolved -- nothing resembles it
      twin    NOT resolved -- a slip of the pen on ANOTHER new heading in
              this same sheet, named in `twin_of`
      retired resolved to nothing, but an INACTIVE face has this name
    """
    faces = _faces(db)
    alias = _aliases(db)
    by_no = {f["face_no"]: f for f in faces}
    active = [f for f in faces if f["status"] == "ACTIVE"]
    inactive = [f for f in faces if f["status"] != "ACTIVE"]

    out: list[dict] = []
    seen: set[str] = set()
    for raw in headings:
        key = normalise(raw)
        if not key or key in seen:
            continue
        seen.add(key)
        rec: dict = {"heading": raw, "norm": key, "face_no": None,
                     "face_name": None, "how": None, "suggest": None,
                     "suggest_name": None, "twin_of": None, "note": None}

        # 1 ── a wording somebody has already pinned down
        if key in alias:
            f = by_no.get(alias[key])
            rec.update(face_no=alias[key], face_name=f["name"] if f else None,
                       how="alias")
            out.append(rec)
            continue

        # 2 ── the master's own name, normalised. Active faces only.
        hit = next((f for f in active if f["norm"] == key), None)
        if hit:
            rec.update(face_no=hit["face_no"], face_name=hit["name"],
                       how="name")
            out.append(rec)
            continue

        # 3 ── new. Say so, and offer the best thing we can WITHOUT choosing.
        near = [f for f in active if looks_like_typo(key, f["norm"])]
        if len(near) == 1:
            rec.update(how="typo", suggest=near[0]["face_no"],
                       suggest_name=near[0]["name"],
                       note=f"Reads like a misspelling of "
                            f"“{near[0]['name']}”.")
            out.append(rec)
            continue

        # A retired face by this name: offer it back rather than make a second.
        old = next((f for f in inactive
                    if f["norm"] == key or looks_like_typo(key, f["norm"])), None)
        if old:
            rec.update(how="retired", suggest=old["face_no"],
                       suggest_name=old["name"],
                       note=f"Face #{old['face_no']} “{old['name']}” "
                            f"is this place and was retired. Bring it back "
                            f"rather than adding a second one.")
            out.append(rec)
            continue

        rec.update(how="new",
                   note="Nothing in the face list resembles this. "
                        "It will be added as a new face.")
        out.append(rec)

    # 4 ── one sheet, one new place, two spellings.
    #
    # Steps 1-3 only ever ask the MASTER what a heading means, and the master
    # has never heard of either spelling, so both come back "new" and both
    # would be created. Nothing but the sheet itself can catch that, so the
    # new headings are put to the same word-aware test against each other.
    # The later one is marked; the save then files both against one face.
    fresh = [r for r in out if r["how"] == "new"]
    for i, rec in enumerate(fresh):
        twin = next((e for e in fresh[:i]
                     if looks_like_typo(rec["norm"], e["norm"])), None)
        if twin is not None:
            rec.update(how="twin", twin_of=twin["heading"],
                       note=f"Reads like a misspelling of "
                            f"“{twin['heading']}”, another new heading "
                            f"in this same sheet. Both will be filed against "
                            f"one face unless you point this one elsewhere.")

    return out


# ── writing, which happens only when somebody has said to ───────────────────

def remember(db: Session, norm_key: str, raw: str, face_no: int,
             who: str) -> None:
    """Write down that this wording means this face, so it is never asked twice."""
    db.execute(text("""
        INSERT INTO mine_face_alias (alias_norm, alias_text, face_no,
                                     origin, entry_id, updated_by, updated_at)
        VALUES (:k, :t, :f, 'CONFIRMED', :who, :who, now())
        ON CONFLICT (alias_norm) DO UPDATE
           SET face_no = EXCLUDED.face_no,
               alias_text = EXCLUDED.alias_text,
               origin = 'CONFIRMED',
               updated_by = EXCLUDED.updated_by,
               updated_at = now()
    """), {"k": norm_key[:80], "t": (raw or norm_key)[:80], "f": face_no,
           "who": who[:32]})


def create_face(db: Session, name: str, face_kind: str, who: str) -> int:
    """Add a face the plan has introduced, and return its number.

    Guarded twice over. A name already in the master -- active or retired --
    is never duplicated: the existing face is returned, and a retired one is
    brought back, because a second row for the same place is the failure this
    whole module exists to prevent.
    """
    key = normalise(name)
    for f in _faces(db):
        if f["norm"] == key:
            if f["status"] != "ACTIVE":
                db.execute(text(
                    "UPDATE mine_face SET status = 'ACTIVE', updated_by = :w, "
                    "updated_at = now(), revision = revision + 1 "
                    "WHERE face_no = :n"), {"w": who[:32], "n": f["face_no"]})
                db.execute(text("""
                    INSERT INTO mine_face_hist (face_no, action, field,
                           old_value, new_value, revision, entry_id)
                    SELECT face_no, 'CHANGED', 'status', 'INACTIVE', 'ACTIVE',
                           revision, :w FROM mine_face WHERE face_no = :n
                """), {"w": who[:32], "n": f["face_no"]})
            return f["face_no"]

    face_no = db.execute(text(
        "SELECT coalesce(max(face_no), 0) + 1 FROM mine_face")).scalar()
    db.execute(text("""
        INSERT INTO mine_face (face_no, name, face_kind, status, entry_id)
        VALUES (:n, :name, :kind, 'ACTIVE', :who)
    """), {"n": face_no, "name": name.strip()[:60],
           "kind": face_kind if face_kind in
                   ("ORE", "OB", "ORE_OB", "DUMP", "OTHER") else "ORE_OB",
           "who": who[:32]})
    db.execute(text("""
        INSERT INTO mine_face_hist (face_no, action, field, old_value,
                                    new_value, revision, entry_id)
        VALUES (:n, 'ADDED', 'name', NULL, :name, 1, :who)
    """), {"n": face_no, "name": name.strip()[:60], "who": who[:32]})
    return face_no
