"""Outgoing mail for FileForge: SMTP via the SKSystems Hostinger mailbox.

Every message goes through the mail_queue table and a background worker that
respects MAIL_DAILY_LIMIT (sent in any rolling 24 h). The Hostinger mailbox
allows 100 messages a day and is shared with sksystemsllc.com and the
SKSystems sign-in (Authentik), so FileForge defaults to 30 a day.
Without SMTP settings, messages are written to mail-outbox.log instead.
"""

import html
import json
import logging
import os
import smtplib
import ssl
import threading
import time
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

logger = logging.getLogger(__name__)

PRIORITY_ACCOUNT = 10
PRIORITY_NOTICE = 0


class Mailer:
    def __init__(self, store, data_dir):
        self.store = store
        self.data_dir = data_dir
        self.host = os.environ.get("SMTP_HOST", "").strip()
        self.port = int(os.environ.get("SMTP_PORT", "465") or 465)
        self.user = os.environ.get("SMTP_USER", "").strip()
        self.password = os.environ.get("SMTP_PASSWORD", "")
        self.from_email = os.environ.get("MAIL_FROM", self.user or "no-reply@sksystemsllc.com").strip()
        self.from_name = os.environ.get("MAIL_FROM_NAME", "FileForge by SKSystems").strip()
        self.daily_limit = int(os.environ.get("MAIL_DAILY_LIMIT", "30") or 30)
        self._wake = threading.Event()
        self._thread = None

    @property
    def configured(self):
        return bool(self.host and self.user and self.password)

    # ── composing ──────────────────────────────────────────────────────────
    def queue(self, to_email, to_name, subject, heading, paragraphs, link=None, button=None,
              footer="", headers=None, channel="account", priority=PRIORITY_ACCOUNT):
        text, html_body = render(heading, paragraphs, link, button, footer)
        self.store.enqueue_mail(
            to_email, to_name or "", subject, text, html_body, json.dumps(headers or {}), channel, priority
        )
        self._wake.set()

    # ── sending ────────────────────────────────────────────────────────────
    def remaining_today(self):
        return max(0, self.daily_limit - self.store.sent_last_24h())

    def _send(self, row):
        msg = EmailMessage()
        msg["From"] = formataddr((self.from_name, self.from_email))
        msg["To"] = formataddr((row["to_name"], row["to_email"])) if row["to_name"] else row["to_email"]
        msg["Subject"] = row["subject"]
        msg["Message-ID"] = make_msgid(domain=self.from_email.split("@")[-1])
        for k, v in json.loads(row["headers"] or "{}").items():
            msg[k] = v
        msg.set_content(row["text_body"])
        msg.add_alternative(row["html_body"], subtype="html")

        if not self.configured:
            with open(os.path.join(self.data_dir, "mail-outbox.log"), "a", encoding="utf-8") as fh:
                fh.write(msg.as_string() + "\n\n" + "=" * 70 + "\n\n")
            return
        ctx = ssl.create_default_context()
        if self.port == 465:
            with smtplib.SMTP_SSL(self.host, self.port, context=ctx, timeout=30) as s:
                s.login(self.user, self.password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(self.host, self.port, timeout=30) as s:
                s.starttls(context=ctx)
                s.login(self.user, self.password)
                s.send_message(msg)

    def process_once(self):
        """Send queued mail while the daily budget allows. Returns number sent."""
        sent = 0
        while self.remaining_today() > 0:
            row = self.store.next_mail()
            if not row:
                break
            try:
                self._send(row)
                self.store.mark_mail(row["id"], "sent")
                sent += 1
            except Exception as exc:  # network/auth errors: retry a few times, then give up
                logger.warning("mail %s to %s failed: %s", row["id"], row["to_email"], exc)
                status = "failed" if row["attempts"] + 1 >= 3 else "queued"
                self.store.mark_mail(row["id"], status, str(exc))
                if status == "queued":
                    break  # back off until the next tick
        return sent

    def start(self):
        if self._thread:
            return

        def loop():
            last_purge = 0
            while True:
                try:
                    self.process_once()
                    if time.time() - last_purge > 86400:
                        self.store.purge_old_mail()
                        last_purge = time.time()
                except Exception:
                    logger.exception("mail worker error")
                self._wake.wait(timeout=300)
                self._wake.clear()

        self._thread = threading.Thread(target=loop, daemon=True, name="mail-worker")
        self._thread.start()


def render(heading, paragraphs, link=None, button=None, footer=""):
    """Return (text, html) for a simple branded email."""
    text_parts = [heading, ""] + list(paragraphs)
    if link:
        text_parts += ["", f"{button or 'Open'}: {link}"]
    if footer:
        text_parts += ["", "--", footer]
    text = "\n\n".join(p for p in text_parts if p is not None).replace("\n\n\n\n", "\n\n")

    paras = "".join(
        f'<p style="margin:0 0 16px;line-height:1.6;color:#334155">{html.escape(p).replace(chr(10), "<br>")}</p>'
        for p in paragraphs
    )
    btn = ""
    if link:
        btn = (
            f'<p style="margin:24px 0"><a href="{html.escape(link)}" style="background:#6366f1;color:#fff;'
            f'padding:12px 22px;border-radius:10px;text-decoration:none;font-weight:600;display:inline-block">'
            f"{html.escape(button or 'Open')}</a></p>"
        )
    foot = (
        f'<p style="margin:24px 0 0;font-size:12px;color:#94a3b8;line-height:1.5">{html.escape(footer)}</p>'
        if footer else ""
    )
    html_body = f"""<!DOCTYPE html><html><body style="margin:0;background:#f1f5f9;font-family:Inter,Segoe UI,Arial,sans-serif">
<div style="max-width:560px;margin:0 auto;padding:32px 16px">
<div style="font-weight:800;font-size:20px;color:#4f46e5;margin-bottom:16px">FileForge</div>
<div style="background:#fff;border-radius:16px;padding:32px;border:1px solid #e2e8f0">
<h1 style="margin:0 0 16px;font-size:22px;color:#0f172a">{html.escape(heading)}</h1>
{paras}{btn}</div>{foot}
<p style="font-size:12px;color:#94a3b8;margin-top:16px">FileForge is a product of SKSystems LLC · fileforge.cloud</p>
</div></body></html>"""
    return text, html_body
