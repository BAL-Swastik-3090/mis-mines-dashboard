"""What a tablet may send when it files a handover or a photo.

── WHY THIS EXISTS ──────────────────────────────────────────────────────────
The tablet endpoints took their bodies as a raw `dict`, so nothing looked at a
value until Python or Postgres tripped over it. A `client_uuid` that is not a
UUID, a production day of "yesterday", an item id of "abc", a reading of
"full": each one reached a cast or a column and came back as a 500. To a
scanner that is missing input validation. To a tablet it is worse: the sync
engine retries a 5xx for ever (mobile/src/core/sync/engine.ts), so a handover
carrying one bad value was resent on every sync, never filed, and nobody was
told.

A 422 is what the tablet reads as "the office read this and declined it". It
keeps the record, stops resending it, and shows the reason to a supervisor.
For a value that will never be acceptable, that is the right outcome.

── IT CHECKS, IT DOES NOT CONVERT ───────────────────────────────────────────
For a handover, the service is handed the payload exactly as it arrived, not
the parsed model. The fingerprint that recognises a retry
(hoto_capture.fingerprint) is computed over the payload, and the retry of a
handover filed before this check existed must hash to what it hashed then.
Round-tripping "2026-11-13T22:40:00.000Z" through a datetime, or 100 through a
float, would risk refusing an honest retry as altered content. So the model
only says whether the payload is acceptable; it is never used as the data.

A photo is different: it arrives as form fields, which are all text, and the
service needs numbers. There the parsed values ARE used.

── UNKNOWN FIELDS ARE IGNORED, NOT REFUSED ──────────────────────────────────
A newer app that adds a field must still be able to file a handover with a
server that has not heard of it. Refusing extra fields would turn every app
release into a race with the server deploy, and the loser would be a handover
stuck on a tablet. Every field the server READS is checked. The ones it never
reads (sequence_no, blocked_reason, master_cache_age_hours) are left alone,
because refusing a handover over a value nobody uses is the worst trade there
is here.

── STRICT, BECAUSE THE APP IS ───────────────────────────────────────────────
App 0.3.0 builds the payload from typed SQLite columns (mobile/src/core/db/
schema.ts): ids are INTEGER, readings REAL, employee numbers and remarks TEXT.
So a valid handover always carries a JSON integer for an id, a JSON number for
a reading and a string for text, and strict types cost it nothing. Lax types
would let `true` through as the id 1 and "5" as the reading 5, and both would
reach Postgres as the wrong type, which is the 500 this is here to remove.

── THE LIMITS ARE THE COLUMNS' ──────────────────────────────────────────────
Lengths and magnitudes are those of the hoto_session, hoto_response and
hoto_photo columns each value is written to, so whatever passes here fits.
The remarks are `text` columns with no limit of their own, so theirs are a
judgement; see REMARKS_MAX.
"""
import math
import re
from datetime import date, datetime
from typing import Annotated, Any, Literal, Optional

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictStr, ValidationError
from pydantic_core import PydanticCustomError

# ── limits ───────────────────────────────────────────────────────────────────

BIGINT_MAX = 2**63 - 1
INT_MAX = 2**31 - 1

#: The whole handover's remarks. Generous on purpose: the app sets no limit on
#: what can be typed or dictated, and a confirmed handover that is refused for
#: its length cannot be corrected on the tablet. The point is to stop a
#: megabyte of text, not to edit a long note.
REMARKS_MAX = 4000
#: One check's remark ("what is wrong"), and the reason a takeover is refused.
REMARK_MAX = 2000

#: The longest checklist in use has 31 checks. This is room, not a target.
RESPONSES_MAX = 200

#: hoto_photo.captured_at is CHECKed to be after this. A tablet whose clock was
#: reset after a flat battery reads 1970.
PHOTO_EARLIEST = date(2020, 1, 1)


def _fail(message: str):
    """A validation error whose words are exactly these, without a prefix."""
    raise PydanticCustomError("hoto_input", message)


# ── the shapes, each with its own words ──────────────────────────────────────

_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                   r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def _uuid(v: Any) -> Any:
    # The written form only. Python's UUID() also accepts braces and a
    # "urn:uuid:" prefix, which Postgres does not, and the cast to `uuid` is
    # exactly where the 500 came from.
    if not isinstance(v, str) or not _UUID.match(v):
        _fail("must be a UUID, written as 8-4-4-4-12 hexadecimal digits")
    return v


#: A date and a time, ISO 8601 as a device writes it: toISOString() gives
#: 2026-12-10T05:30:00.000Z. Python's fromisoformat on its own is wider than
#: Postgres -- it takes any character between the date and the time, and week
#: dates -- so the shape is pinned first and the values checked after.
_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?"
                        r"(Z|[+-]\d{2}(:?\d{2})?)?$")


def _parse_timestamp(v: Any) -> datetime:
    if not isinstance(v, str) or not _TIMESTAMP.match(v.strip()):
        _fail("must be a date and time, such as 2026-12-10T05:30:00Z")
    try:
        return datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
    except ValueError:
        _fail("is not a real date and time")


def _timestamp(v: Any) -> Any:
    if v is None:
        return v
    _parse_timestamp(v)
    return v


def _photo_timestamp(v: Any) -> Any:
    if v is None:
        return v
    if _parse_timestamp(v).date() < PHOTO_EARLIEST:
        _fail(f"is before {PHOTO_EARLIEST.isoformat()}; check the tablet's clock")
    return v


_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _day(v: Any) -> Any:
    if v is None:
        return v
    if not isinstance(v, str) or not _DAY.match(v):
        _fail("must be a date, written YYYY-MM-DD")
    try:
        date.fromisoformat(v)
    except ValueError:
        _fail("is not a real date")
    return v


def _flag(v: Any) -> Any:
    # true/false from this app; 0/1 tolerated because that is how the tablet
    # stores them, and an older build could have sent the column as it was.
    # Not "true" or "no": the service reads these with bool(), which makes
    # the string "false" true.
    if v is None or isinstance(v, bool) or (type(v) is int and v in (0, 1)):
        return v
    _fail("must be true or false")


def _number(v: Any) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        _fail("must be a number")
    if not math.isfinite(v):
        _fail("must be a finite number")
    return v


def _reading(*, below: float | None = None, low: float | None = None,
             high: float | None = None):
    """A number, within the column's magnitude or a physical range.

    `below` is the column's ceiling on size, from its numeric(p, s): a meter
    reading of 10^10 does not fit numeric(12, 2) and Postgres refuses it.
    `low`/`high` are a real range, such as a latitude's.
    """
    def check(v: Any) -> Any:
        if v is None:
            return v
        _number(v)
        if below is not None and abs(v) >= below:
            _fail(f"is too large; it must be less than {below:g}")
        if low is not None and v < low:
            _fail(f"must be at least {low:g}")
        if high is not None and v > high:
            _fail(f"must be at most {high:g}")
        return v
    return AfterValidator(check)


_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")


def _sha256(v: Any) -> Any:
    if v is None:
        return v
    if not isinstance(v, str) or not _SHA256.match(v):
        _fail("must be a sha256, 64 hexadecimal digits")
    return v


# ── form fields: text that has to become a number ────────────────────────────

def _form_id(v: Any) -> Any:
    if v is None:
        return v
    if not isinstance(v, str) or not v.strip().isdigit():
        _fail("must be a whole number")
    n = int(v.strip())
    if not 1 <= n <= BIGINT_MAX:
        _fail("is not an id this server could hold")
    return n


def _form_reading(*, below: float | None = None, low: float | None = None,
                  high: float | None = None):
    inner = _reading(below=below, low=low, high=high).func

    def check(v: Any) -> Any:
        if v is None:
            return v
        try:
            n = float(v) if isinstance(v, str) else v
        except ValueError:
            _fail("must be a number")
        return inner(n)
    return AfterValidator(check)


Uuid = Annotated[Any, AfterValidator(_uuid)]
Timestamp = Annotated[Any, AfterValidator(_timestamp)]
Day = Annotated[Any, AfterValidator(_day)]
Flag = Annotated[Any, AfterValidator(_flag)]
Id = Annotated[int, Field(strict=True, ge=1, le=BIGINT_MAX)]
Count = Annotated[int, Field(strict=True, ge=0, le=INT_MAX)]


def Text(limit: int):                                         # noqa: N802
    return Annotated[StrictStr, Field(max_length=limit)]


class _Checked(BaseModel):
    # IGNORE, NOT FORBID. See the file header: a field this server has not
    # heard of must never cost a handover.
    model_config = ConfigDict(extra="ignore")


# ── a handover ───────────────────────────────────────────────────────────────

class ResponseIn(_Checked):
    """One answer, as `payloadFor` in mobile/src/core/capture/session.ts builds it."""

    item_id: Id
    # The values hoto_response.answer is CHECKed against. The evaluator says
    # in words when an answer does not suit its item; this stops a value the
    # column would refuse outright, which a NUMERIC item would otherwise store.
    answer: Optional[Literal["OK", "CAUTION", "NOT_OK", "YES", "NO",
                             "LOW", "NORMAL", "HIGH", "NA"]] = None
    numeric_value: Annotated[Any, _reading(below=1e9)] = None       # numeric(12, 3)
    remark: Optional[Text(REMARK_MAX)] = None
    photo_count: Optional[Count] = None


class SessionIn(_Checked):
    """A handover from a tablet. Checked, never used as the data."""

    # Required here because it is the one field nothing else can stand in
    # for. The others the service already refuses in its own words when they
    # are missing (asset_id, session_type, captured_at), so they are only
    # type-checked here, to keep those words.
    client_uuid: Uuid
    asset_id: Optional[Id] = None
    session_type: Optional[Text(16)] = None
    shift_instance_id: Optional[Id] = None
    deployment_id: Optional[Id] = None
    template_id: Optional[Id] = None
    template_version: Optional[Count] = None
    location_id: Optional[Id] = None

    # ── the people (each id is checked against the register by the service)
    operator_id: Optional[Id] = None
    operator_emp_id: Optional[Text(32)] = None
    counterpart_operator_id: Optional[Id] = None
    counterpart_emp_id: Optional[Text(32)] = None
    counterpart_absent: Flag = None
    recorded_by_operator_id: Optional[Id] = None
    recorded_by_emp_id: Optional[Text(32)] = None
    confirmed_by: Optional[Text(32)] = None

    # ── the readings
    meter_reading: Annotated[Any, _reading(below=1e10)] = None      # numeric(12, 2)
    meter_uom: Optional[Text(8)] = None
    # Its 0-100 range is the service's to say, in words it already has.
    fuel_level: Annotated[Any, _reading(below=1e3)] = None          # numeric(5, 2)

    # ── when, and where
    captured_at: Timestamp = None
    confirmed_at: Timestamp = None
    production_day: Day = None
    captured_offline: Flag = None
    captured_lat: Annotated[Any, _reading(low=-90, high=90)] = None
    captured_lon: Annotated[Any, _reading(low=-180, high=180)] = None
    gps_accuracy_m: Annotated[Any, _reading(below=1e6, low=0)] = None   # numeric(8, 2)
    gps_status: Optional[Literal["OK", "DENIED", "STALE", "UNAVAILABLE"]] = None

    # ── what the device concluded, and what was said
    status: Optional[Text(10)] = None
    bulk_answered: Flag = None
    remarks: Optional[Text(REMARKS_MAX)] = None
    reject_reason: Optional[Text(REMARK_MAX)] = None
    responses: Optional[Annotated[list[ResponseIn],
                                  Field(max_length=RESPONSES_MAX)]] = None


# ── a photo ──────────────────────────────────────────────────────────────────

class PhotoIn(_Checked):
    """The form fields that come with a photo. These parsed values ARE used."""

    photo_uuid: Uuid
    client_uuid: Uuid
    item_id: Annotated[Any, AfterValidator(_form_id)] = None
    captured_at: Annotated[Any, AfterValidator(_photo_timestamp)] = None
    sha256: Annotated[Any, AfterValidator(_sha256)] = None
    lat: Annotated[Any, _form_reading(low=-90, high=90)] = None
    lon: Annotated[Any, _form_reading(low=-180, high=180)] = None
    accuracy_m: Annotated[Any, _form_reading(below=1e5, low=0)] = None   # numeric(7, 2)


# ── turning a refusal into words a supervisor can read ───────────────────────

#: A handover with two hundred bad answers would otherwise send back two
#: hundred lines. The first few say what is wrong; the count says how much.
PROBLEMS_SHOWN = 20


def _where(loc: tuple) -> str:
    """("responses", 3, "item_id") -> "responses[3].item_id"."""
    out = ""
    for part in loc:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}" if out else str(part)
    return out


def problems_of(err: ValidationError) -> list[str]:
    """Every problem, one line each, never echoing the value that was sent."""
    lines = []
    for e in err.errors(include_url=False, include_input=False):
        where = _where(e["loc"])
        lines.append(f"{where}: {e['msg']}" if where else e["msg"])
    if len(lines) > PROBLEMS_SHOWN:
        more = len(lines) - PROBLEMS_SHOWN
        lines = lines[:PROBLEMS_SHOWN] + [f"... and {more} more"]
    return lines


def session_problems(payload: dict) -> list[str]:
    """What is wrong with a handover's values, or nothing."""
    try:
        SessionIn.model_validate(payload)
    except ValidationError as e:
        return problems_of(e)
    return []


def photo_fields(fields: dict) -> tuple[PhotoIn | None, list[str]]:
    """A photo's form fields, parsed, or what is wrong with them."""
    try:
        return PhotoIn.model_validate(fields), []
    except ValidationError as e:
        return None, problems_of(e)
