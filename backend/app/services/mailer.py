"""Outbound mail, over the SMTP account already configured in .env.

Nothing in this repository read that block until now. It describes an
Office 365 account, and the scheduled Executive Summary posts through it
rather than through a second account nobody is watching.

WHY stdlib AND NOT A LIBRARY
    `smtplib` and `email.message` do everything needed here and ship with
    Python. Adding a dependency to the backend image to format a MIME part is
    a cost with no return.

WHAT THIS MODULE REFUSES TO DO
    * Send on an unconfigured host. A scheduled job that raises deep inside
      smtplib surfaces as a mail that never came, which is the one failure
      mode this whole feature exists to avoid. Misconfiguration is detected
      BEFORE anything is rendered, and said in a sentence.
    * Send to an address outside the allowlist. See `allowed()`.
    * Put the password anywhere. It is read from settings at send time, never
      logged, never returned, never carried on an exception. `describe()`
      exists so a screen can show whether mail is configured without the
      value ever leaving this module.
    * Hang. Every connection carries a timeout, because an SMTP server that
      accepts a socket and then says nothing would otherwise hold the
      scheduler open until something else kills it.
"""
from __future__ import annotations

import logging
import mimetypes
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

from app.config import get_settings

logger = logging.getLogger(__name__)

# An SMTP conversation that has not finished in this many seconds is not going
# to. Generous enough for a 2-3 MB attachment on a slow link, short enough that
# a scheduled job cannot sit on a dead socket until the container is restarted.
TIMEOUT = 60.0


class MailNotConfigured(RuntimeError):
    """Raised BEFORE any work is done, naming what is missing."""


class MailAddressRefused(ValueError):
    """An address outside the allowlist. Never a silent drop."""


@dataclass
class Attachment:
    filename: str
    content: bytes
    mime: str = "text/html"

    def charset(self) -> str | None:
        return "utf-8" if self.mime.startswith("text/") else None


@dataclass
class SendResult:
    ok: bool
    accepted: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    message_id: str | None = None
    error: str | None = None


# --------------------------------------------------------------- the allowlist
def allowed_domains() -> list[str]:
    """The domains a report may be mailed to, lower-cased."""
    raw = (get_settings().report_email_domains or "")
    return [d.strip().lower().lstrip("@") for d in raw.split(",") if d.strip()]


def allowed(address: str) -> bool:
    """Is this address inside the allowlist?

    An EMPTY allowlist refuses everything. That is deliberate and is the
    opposite of the usual default: an unset allowlist means nobody has decided
    who may receive the mine's figures, and "nobody has decided" must not read
    as "anyone may".
    """
    doms = allowed_domains()
    if not doms:
        return False
    addr = (address or "").strip().lower()
    if addr.count("@") != 1:
        return False
    domain = addr.rsplit("@", 1)[1]
    # Exact domain or a subdomain of one. "evilbalasorealloys.com" must not
    # pass on a suffix test, which is why the dot is included explicitly.
    return any(domain == d or domain.endswith("." + d) for d in doms)


def refuse_outside(addresses: list[str]) -> list[str]:
    """The addresses that are NOT allowed. Empty list means all are fine."""
    return [a for a in addresses if not allowed(a)]


# ------------------------------------------------------------- configuration
def missing_config() -> list[str]:
    """What stops mail being sent, as a list of setting names. Empty = ready."""
    s = get_settings()
    gaps = []
    if not (s.smtp_host or "").strip():
        gaps.append("SMTP_HOST")
    if not (s.email_from_address or "").strip():
        gaps.append("EMAIL_FROM_ADDRESS")
    # User/pass are not required — a relay on the internal network may accept
    # unauthenticated mail — but a user with no password is a half-filled
    # block, and that is always a mistake rather than a choice.
    if (s.smtp_user or "").strip() and not (s.smtp_pass or ""):
        gaps.append("SMTP_PASS")
    if not allowed_domains():
        gaps.append("REPORT_EMAIL_DOMAINS")
    return gaps


def describe() -> dict:
    """Whether mail is usable, for a settings screen. CARRIES NO SECRET."""
    s = get_settings()
    gaps = missing_config()
    return {
        "configured": not gaps,
        "missing": gaps,
        "host": (s.smtp_host or "") or None,
        "port": s.smtp_port,
        "secure": s.smtp_secure,
        "from_name": s.email_from_name,
        "from_address": (s.email_from_address or "") or None,
        "authenticated": bool((s.smtp_user or "").strip()),
        "allowed_domains": allowed_domains(),
    }


# --------------------------------------------------------------------- sending
def _connect(s) -> smtplib.SMTP:
    mode = (s.smtp_secure or "starttls").strip().lower()

    # SMTP_SECURE READS AS NODEMAILER, NOT AS ENGLISH.
    #
    # The block in .env was written in that convention: `secure: true` means
    # IMPLICIT TLS from the first byte (port 465), and `secure: false` means
    # "connect in the clear, then UPGRADE with STARTTLS" (port 587). It does
    # NOT mean "no encryption", and reading it that way would send the
    # Office 365 password across the network in clear text on a server that
    # refuses unencrypted AUTH anyway — a credential leak whose only symptom
    # is a login failure.
    #
    # This estate's .env is exactly that pair: SMTP_SECURE=false, port 587.
    # Turning encryption OFF therefore has to be said in a word that cannot be
    # mistaken for the boolean — "none" or "plain" — and nothing else does it.
    if mode in {"true", "yes", "1", "ssl", "smtps", "implicit"}:
        mode = "ssl"
    elif mode in {"none", "plain", "insecure"}:
        mode = "none"
    else:
        # Covers "false", "starttls", "tls" and anything unrecognised. The
        # safe default is the encrypted one.
        mode = "starttls"

    if mode == "ssl":
        srv: smtplib.SMTP = smtplib.SMTP_SSL(
            s.smtp_host, s.smtp_port, timeout=TIMEOUT,
            context=ssl.create_default_context())
    else:
        srv = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=TIMEOUT)
        srv.ehlo()
        if mode == "starttls":
            srv.starttls(context=ssl.create_default_context())
            srv.ehlo()
    return srv


def send(*, to: list[str],
         subject: str,
         html: str,
         cc: list[str] | None = None,
         attachments: list[Attachment] | None = None,
         text: str | None = None) -> SendResult:
    """Send one message. Raises before connecting if anything is wrong.

    Returns a SendResult rather than a bare bool so the caller can write what
    actually happened into report_run — "sent to 11 of 12, one refused" is a
    different fact from "failed", and a row that cannot tell them apart is not
    worth keeping.
    """
    s = get_settings()

    gaps = missing_config()
    if gaps:
        raise MailNotConfigured(
            "Mail is not configured — missing " + ", ".join(gaps))

    to = [a.strip() for a in (to or []) if (a or "").strip()]
    cc = [a.strip() for a in (cc or []) if (a or "").strip()]
    if not to:
        raise MailAddressRefused("No recipients.")

    outside = refuse_outside(to + cc)
    if outside:
        # Named, not silently dropped. A recipient who quietly stops receiving
        # the report is the failure nobody notices.
        raise MailAddressRefused(
            "Outside the allowed domains (" + ", ".join(allowed_domains())
            + "): " + ", ".join(outside))

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((s.email_from_name or None, s.email_from_address))
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg["Date"] = formatdate(localtime=True)
    mid = make_msgid()
    msg["Message-ID"] = mid
    # This mail is generated. Saying so keeps a vacation responder, and a
    # helpful recipient, from replying to a mailbox nobody reads.
    msg["Auto-Submitted"] = "auto-generated"

    msg.set_content(text or _plain_fallback(subject))
    msg.add_alternative(html, subtype="html")

    for att in (attachments or []):
        maintype, _, subtype = (att.mime or
                                mimetypes.guess_type(att.filename)[0] or
                                "application/octet-stream").partition("/")
        if att.mime.startswith("text/"):
            msg.add_attachment(att.content.decode("utf-8", "replace"),
                               subtype=subtype or "plain",
                               filename=att.filename)
        else:
            msg.add_attachment(att.content, maintype=maintype,
                               subtype=subtype or "octet-stream",
                               filename=att.filename)

    try:
        srv = _connect(s)
        try:
            if (s.smtp_user or "").strip():
                srv.login(s.smtp_user, s.smtp_pass)
            refused = srv.send_message(msg)
        finally:
            try:
                srv.quit()
            except Exception:                      # noqa: BLE001
                pass
    except smtplib.SMTPException as exc:
        # str(exc) on an SMTP error carries the server's reply, never the
        # password — login failures report "authentication failed", not what
        # was tried.
        logger.warning("mail send failed to %d recipient(s): %s",
                       len(to) + len(cc), exc)
        return SendResult(ok=False, error=f"{type(exc).__name__}: {exc}")
    except OSError as exc:
        logger.warning("mail transport failed: %s", exc)
        return SendResult(ok=False, error=f"{type(exc).__name__}: {exc}")

    bad = list(refused or {})
    accepted = [a for a in (to + cc) if a not in bad]
    if bad:
        logger.warning("mail accepted for %d, refused for %d", len(accepted), len(bad))
    return SendResult(ok=bool(accepted), accepted=accepted,
                      refused=bad, message_id=mid,
                      error=("refused: " + ", ".join(bad)) if bad else None)


def _plain_fallback(subject: str) -> str:
    return (f"{subject}\n\n"
            "This report is an HTML attachment. Open it in a browser — it is "
            "self-contained and needs no network connection.\n")
