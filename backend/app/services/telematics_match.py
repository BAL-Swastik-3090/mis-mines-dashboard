"""Which machine is a telematics name talking about?

The Technoton feeds name their units in their own vocabulary -- MAN11,
BAL_Z AXIS 370 -4(Excavator), BAL_JCB_3DX/OD04L0327 -- while the register
names them MAN-11, EX-4, JCB-3DX-XTRA. Nothing joins the two, so every one
of these feeds arrives with nothing to attribute it to.

Almost all of them are machines the register already holds. Matching them is
not guesswork: the feed name usually carries the fleet number, the
registration number, or the model and unit number that the register's own
nickname carries too.

Each rule returns WHY it fired. A suggestion a person cannot check is worse
than no suggestion -- it has to be possible to look at "tipper number 11"
and disagree.

The rules run strongest first and stop at the first hit. Where more than one
machine could be meant, this returns no suggestion rather than the nearest
one: linking the wrong machine silently misattributes its running hours,
fuel and utilisation, and nothing downstream would show the mistake.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

#: A registration number shorter than this is too weak to match on -- a
#: four-character fragment appears inside unrelated names by accident.
MIN_REGISTRATION_LEN = 8

#: Words too common across a mine's fleet to identify anything on their own.
STOPWORDS = frozenset({"THE", "AND", "BAL", "MAN", "EXCAVATOR", "TIPPER", "NEW", "OLD"})


@dataclass(frozen=True)
class Candidate:
    asset_id: int
    fleet_code: str
    nickname: str
    registration_no: str
    model: str
    asset_type: str


@dataclass(frozen=True)
class Suggestion:
    asset_id: int
    fleet_code: str
    nickname: str
    reason: str


def _squash(s: str | None) -> str:
    """Letters and digits only, upper case -- MAN-11, MAN 11 and MAN11 agree."""
    return re.sub(r"[^A-Za-z0-9]", "", s or "").upper()


def _numbers(s: str | None) -> list[str]:
    return re.findall(r"\d+", s or "")


def _without_feed_prefix(name: str) -> str:
    """BAL_ and MAN_ are the feed talking, not part of the machine's name."""
    return re.sub(r"^(BAL|MAN)_", "", name)


def suggest(name: str, candidates: list[Candidate]) -> Suggestion | None:
    """The register row this telematics name means, or None if it is unclear."""
    squashed = _squash(name)
    body = _without_feed_prefix(name)
    squashed_body = _squash(body)

    def hit(c: Candidate, reason: str) -> Suggestion:
        return Suggestion(c.asset_id, c.fleet_code, c.nickname, reason)

    # 1. The fleet code itself, once punctuation stops mattering.
    for c in candidates:
        if _squash(c.fleet_code) in (squashed, squashed_body):
            return hit(c, "same fleet code once punctuation is ignored")

    # 2. The name carries a registration number. BAL_JCB_3DX/OD04L0327 is the
    #    machine on OD 04 L 0327 and cannot be anything else.
    for c in candidates:
        reg = _squash(c.registration_no)
        if len(reg) >= MIN_REGISTRATION_LEN and reg in squashed:
            return hit(c, f"carries registration {c.registration_no}")

    # 3. MAN<n> is tipper MAN-<n>. The feed drops the hyphen, nothing else.
    m = re.fullmatch(r"MAN0*(\d+)", squashed_body)
    if m:
        for c in candidates:
            if _squash(c.fleet_code) == f"MAN{m.group(1)}":
                return hit(c, f"tipper number {m.group(1)}")

    # 4. ZAXIS <model> -<unit>. The register's nickname carries both numbers,
    #    either as EX-370-4 or as "Long Boom 7 (Zaxis 470)", so match on the
    #    pair and require the type to agree.
    m = re.search(r"Z\s*AXIS\s*(\d+)\s*-?\s*0*(\d+)", body, re.I)
    if m:
        model, unit = m.group(1), m.group(2)
        found = [c for c in candidates
                 if c.asset_type == "Excavator"
                 and model in _numbers(c.nickname) and unit in _numbers(c.nickname)]
        if len(found) == 1:
            return hit(found[0], f"ZAXIS {model}, unit {unit} — register calls it {found[0].nickname}")

    # 5. A distinctive word that exactly one machine answers to. BAL_HYDRA is
    #    the only hydra on site. Anything matching two machines is left alone.
    words = [w for w in re.split(r"[^A-Za-z0-9]+", body.upper())
             if len(w) > 2 and w not in STOPWORDS]
    if words:
        found = [c for c in candidates
                 if any(w in _squash(c.fleet_code) + _squash(c.nickname)
                        + _squash(c.model) + _squash(c.asset_type) for w in words)]
        if len(found) == 1:
            return hit(found[0], f"only machine answering to {'/'.join(words)}")

    return None
