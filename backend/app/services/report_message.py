"""The covering note: its default wording, its placeholders, and its rendering.

Its own module rather than a corner of report_runner, because three callers
need exactly the same answer and must not each have their own idea of it:

  * the runner, which sends it;
  * the preview on the Email Access tab, which shows what WILL be sent;
  * the validator, which refuses a template before it can reach anybody.

A preview that renders by a different route from the sender is a preview that
can lie, and it would lie precisely on the day somebody had just edited the
wording — the one day they are looking.

── WHY HTML EMAIL IS WRITTEN LIKE IT IS 1999 ───────────────────────────────
Outlook on Windows renders mail through Word, not a browser. Flexbox, grid,
and most of modern CSS do nothing there; external stylesheets are stripped;
`<style>` blocks are unreliable. So: tables for layout, inline styles only,
no background images, explicit font stacks, and widths in pixels. This looks
antique and it is what arrives intact on the Mines Head's screen.
"""
from __future__ import annotations

import re
from datetime import date, datetime

# Every placeholder the mine may use. Anything else in a template is REFUSED
# when it is saved -- see `validate`. A `{perod}` that slips through is a typo
# every head of department reads.
PLACEHOLDERS: dict[str, str] = {
    "period":       "The window the report covers, e.g. 1 Dec to 9 Dec 2026",
    # Spelled out, for a sentence. {period} stays short because it also feeds
    # the SUBJECT line, and "1 December to 9 December 2026" there pushes the
    # report's own name out of what Outlook shows in the list.
    "period_long":  "The same window, spelled out: 1 December to 9 December 2026",
    "from":         "First day of the window, e.g. 1 Dec 2026",
    "to":           "Last day of the window, e.g. 9 Dec 2026",
    "report":       "The report's name, e.g. Executive Summary",
    "generated_at": "When it was produced, e.g. 10 Dec 2026 11:15",
}

_TOKEN = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")

# A covering note has no business being longer than the screen it is read on,
# and an unbounded TEXT going into every mail is a way to make a 10 MB send.
MAX_BODY = 20_000
MAX_SUBJECT = 300

DEFAULT_SUBJECT = "Kaliapani Chromite Mines — {report} | {period}"

# ── THE DEFAULT COVERING NOTE ───────────────────────────────────────────────
# Written for the distribution it actually has: every department head, and the
# Mines Head. That rules out two things the first version did.
#
# It does not explain the software. "The Plant Output chart inside it is live"
# is a developer telling a General Manager how the tool works; what he needs to
# know is that the figures can be examined, and where. One line, at the foot,
# phrased as what he can do rather than what we built.
#
# And it does not say "Sent automatically" at the top. A note that opens by
# announcing it is machine-generated invites the reader to treat it as noise.
# The provenance belongs at the bottom, with the do-not-reply, where it answers
# the question somebody actually asks: who do I tell if this is wrong.
DEFAULT_BODY = """\
<p style="margin:0 0 14px">Dear Sir/Madam,</p>

<p style="margin:0 0 14px">
Please find attached the <strong>{report}</strong> for the period
<strong>{period_long}</strong>, covering production, dispatch, quality,
equipment availability, losses, KAM rating, and the month-to-date performance
against plan.
</p>

<p style="margin:0 0 14px">
Mines Dashboard :
<a href="https://mines.balasorealloys.in/"
   style="color:#1d4ed8;text-decoration:underline">https://mines.balasorealloys.in/</a>
</p>

<p style="margin:0 0 14px">
Kindly review the report and share your feedback.
</p>

<p style="margin:0 0 6px">Regards,</p>
<p style="margin:0 0 14px">
<strong>MIS &amp; Analytics</strong><br>
Kaliapani Chromite Mines<br>
Balasore Alloys Limited
</p>
"""

_FOOT = """\
<p style="margin:0;color:#6b7280;font-size:12px;line-height:1.6">
Open the attachment in any browser &mdash; it needs no internet connection.
The Plant Output chart inside it can be filtered by location, furnace and
analysis without leaving the file.
</p>
<p style="margin:10px 0 0;color:#9ca3af;font-size:11.5px;line-height:1.6">
Circulated automatically by the Kaliapani Mines Dashboard. This address is not
monitored &mdash; please do not reply. To change who receives this report, go
to <strong>Access&nbsp;Control &rarr; Email&nbsp;Access</strong> on the
dashboard.
</p>
"""


class TemplateError(ValueError):
    """The mine's wording cannot be used as written."""


def _nice(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


def _long(d: date) -> str:
    return f"{d.day} {d:%B %Y}"


def values(report_label: str, start: date, end: date,
           now: datetime | None = None) -> dict[str, str]:
    now = now or datetime.now()
    period = (_nice(end) if start == end
              else f"{start.day} {start:%b}" +
                   ("" if start.year == end.year else f" {start:%Y}") +
                   f" to {_nice(end)}")
    period_long = (_long(end) if start == end
                   else f"{start.day} {start:%B}" +
                        ("" if start.year == end.year else f" {start:%Y}") +
                        f" to {_long(end)}")
    return {
        "period": period,
        "period_long": period_long,
        "from": _nice(start),
        "to": _nice(end),
        "report": report_label,
        "generated_at": f"{_nice(now.date())} {now:%H:%M}",
    }


def validate(template: str | None, *, what: str, limit: int) -> str | None:
    """Check a template before it can be stored. Returns it cleaned, or None.

    Refuses an unknown placeholder rather than passing it through. The cost of
    being strict is one error message on a screen; the cost of being lenient is
    a literal `{perod}` in a mail to the Mines Head.
    """
    if template is None:
        return None
    t = template.strip()
    if not t:
        # Empty is not "blank note" -- it is "use the default", which is what
        # NULL means. See migration 166.
        return None
    what_ = what
    if len(t) > limit:
        raise TemplateError(
            f"The {what} is {len(t):,} characters; the limit is {limit:,}.")
    # WHAT GOES IN A MAIL IS NOT WHAT GOES IN A PAGE. A covering note is
    # written through a rich editor, and an editor that accepts a paste
    # accepts whatever came with it. Script, embedded frames and inline event
    # handlers have no business in a covering note, and a mail carrying them
    # is scored as a phish long before anybody reads it.
    for pat, what in (
            (r"<\s*(script|iframe|object|embed|link|meta|style)\b", "embedded code or styles"),
            (r"\bon[a-z]+\s*=", "an inline event handler"),
            (r"javascript\s*:", "a javascript: link")):
        if re.search(pat, t, re.I):
            raise TemplateError(
                f"The {what} removed from the {what_}: a covering note may not "
                f"contain {what}. Keep to text, bold, lists and links."
                if False else
                f"The {what_} contains {what}, which a covering note may not "
                f"carry — it would get the mail treated as spam. Keep to text, "
                f"bold, italics, lists and ordinary links.")
    unknown = sorted({m.group(1) for m in _TOKEN.finditer(t)}
                     - set(PLACEHOLDERS))
    if unknown:
        known = ", ".join("{" + k + "}" for k in PLACEHOLDERS)
        raise TemplateError(
            f"The {what} uses " +
            ", ".join("{" + u + "}" for u in unknown) +
            f", which {'is' if len(unknown) == 1 else 'are'} not a placeholder."
            f" The ones that work are: {known}.")
    return t


def _normalise(note: str) -> str:
    """Give the note Outlook's spacing, whatever the editor emitted.

    A browser's rich-text surface produces bare `<p>` and `<div>`, with the
    spacing coming from the page's stylesheet. Mail has no stylesheet --
    Outlook renders through Word and ignores `<style>` blocks -- so a note
    written in the editor would arrive as one unbroken wall of text while the
    built-in default, which carries inline margins, looked fine. The author
    would have no way to tell, because their editor looked right.
    """
    note = re.sub(r"<div(\s|>)", r"<p\1", note)
    note = re.sub(r"</div>", "</p>", note)
    # Only paragraphs that do not already carry their own spacing.
    note = re.sub(r"<p(?![^>]*\bstyle=)([^>]*)>",
                  r'<p\1 style="margin:0 0 14px">', note, flags=re.I)
    for tag in ("ul", "ol"):
        note = re.sub(rf"<{tag}(?![^>]*\bstyle=)([^>]*)>",
                      rf'<{tag}\1 style="margin:0 0 14px;padding-left:22px">',
                      note, flags=re.I)
    return note


def _fill(template: str, vals: dict[str, str]) -> str:
    return _TOKEN.sub(lambda m: vals.get(m.group(1), m.group(0)), template)


def subject_for(schedule: dict, report_label: str,
                start: date, end: date, now: datetime | None = None) -> str:
    vals = values(report_label, start, end, now)
    return _fill((schedule.get("subject") or "").strip() or DEFAULT_SUBJECT,
                 vals)


def body_for(schedule: dict, report_label: str,
             start: date, end: date, now: datetime | None = None) -> str:
    """The whole HTML body: the mine's note, wrapped, with the footer.

    The mine edits the NOTE. The wrapper and the footer are not editable --
    the footer carries the do-not-reply and where to change the distribution,
    which is the one part of this mail that must survive any rewording.
    """
    vals = values(report_label, start, end, now)
    note = _normalise(
        _fill((schedule.get("body_html") or "").strip() or DEFAULT_BODY, vals))
    return (
        '<div style="margin:0;padding:0;background:#f4f6f9">'
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0"'
        ' width="100%" style="background:#f4f6f9;padding:24px 0">'
        '<tr><td align="center">'
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0"'
        ' width="640" style="width:640px;max-width:640px;background:#ffffff;'
        'border:1px solid #e3e8ef;border-radius:6px">'
        # The bar is the only colour, and it carries the mine's name so the
        # mail is identifiable in a list before it is opened.
        '<tr><td style="background:#0f2744;padding:16px 28px;'
        'border-radius:6px 6px 0 0">'
        '<div style="font:700 16px/1.3 Segoe UI,Arial,sans-serif;'
        'color:#ffffff;letter-spacing:.02em">BALASORE ALLOYS LIMITED</div>'
        '<div style="font:400 12px/1.5 Segoe UI,Arial,sans-serif;'
        'color:#c8d4e4;margin-top:2px">Kaliapani Chromite Mines &middot; '
        'MIS &amp; Analytics</div>'
        '</td></tr>'
        '<tr><td style="padding:26px 28px 18px;font:400 14px/1.65 '
        'Segoe UI,Arial,sans-serif;color:#1f2937">'
        f'{note}'
        '</td></tr>'
        '<tr><td style="padding:0 28px"><div style="height:1px;'
        'background:#e3e8ef"></div></td></tr>'
        '<tr><td style="padding:16px 28px 22px;font-family:Segoe UI,Arial,'
        f'sans-serif">{_FOOT}</td></tr>'
        '</table></td></tr></table></div>')


def plain_for(schedule: dict, report_label: str,
              start: date, end: date, now: datetime | None = None) -> str:
    """A text/plain alternative.

    Not decoration. A message with only an HTML part scores worse with spam
    filters and is unreadable in a plain-text client, and this one carries a
    1 MB attachment to a distribution list -- exactly the shape that gets
    quarantined.
    """
    vals = values(report_label, start, end, now)
    note = _fill((schedule.get("body_html") or "").strip() or DEFAULT_BODY, vals)
    text = re.sub(r"</(p|div|li)>", "\n\n", note)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    for ent, ch in (("&amp;", "&"), ("&rsquo;", "'"), ("&mdash;", "—"),
                    ("&rarr;", "→"), ("&middot;", "·"), ("&nbsp;", " ")):
        text = text.replace(ent, ch)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return (text + "\n\n---\n"
            "Open the attachment in any browser; it needs no internet "
            "connection.\n"
            "Circulated automatically by the Kaliapani Mines Dashboard. This "
            "address is not monitored.\n")
