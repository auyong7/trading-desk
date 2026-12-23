"""
Alerting helpers (master plan §8.6): webhook + email + SMS channels.

Every channel is config-gated and best-effort — an unset channel is skipped
silently, a failing one logs. Sending happens on its own thread, so a slow
channel never holds up the caller (the breakers alert before they flatten):

  - Webhook (Slack-compatible): ALERT_WEBHOOK_URL — all levels
  - Email (SMTP):  SMTP_HOST/SMTP_USER/SMTP_PASSWORD/ALERT_EMAIL_TO — all levels
  - SMS (Twilio):  TWILIO_ACCOUNT_SID/TWILIO_AUTH_TOKEN/TWILIO_FROM_NUMBER/
                   ALERT_SMS_TO — critical/error only (§8.6 high-priority)
"""
import json
import logging
import smtplib
import threading
from datetime import datetime, timezone
from email.message import EmailMessage

import httpx

from app.core.config import settings
from app.core.redis_client import redis_client

logger = logging.getLogger(__name__)

_SMS_LEVELS = {"critical", "error"}
LAST_TEST_KEY = "alerts:last_test"
TEST_VALID_DAYS = 30


def _webhook(message: str, level: str) -> None:
    httpx.post(settings.ALERT_WEBHOOK_URL, json={"text": f"[{level.upper()}] {message}"},
               timeout=5).raise_for_status()


def _email(message: str, level: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = f"[trading-platform {level.upper()}] {message[:80]}"
    msg["From"] = settings.ALERT_EMAIL_FROM or settings.SMTP_USER
    msg["To"] = settings.ALERT_EMAIL_TO
    msg.set_content(message)
    with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=10) as smtp:
        smtp.starttls()
        if settings.SMTP_USER:
            smtp.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        smtp.send_message(msg)


def _sms(message: str, level: str) -> None:
    httpx.post(
        f"https://api.twilio.com/2010-04-01/Accounts/{settings.TWILIO_ACCOUNT_SID}/Messages.json",
        auth=(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN),
        data={"From": settings.TWILIO_FROM_NUMBER, "To": settings.ALERT_SMS_TO,
              "Body": f"[{level.upper()}] {message[:300]}"},
        timeout=10,
    ).raise_for_status()


def configured_channels() -> list[str]:
    channels = []
    if settings.ALERT_WEBHOOK_URL:
        channels.append("webhook")
    if settings.SMTP_HOST and settings.ALERT_EMAIL_TO:
        channels.append("email")
    if (settings.TWILIO_ACCOUNT_SID and settings.TWILIO_AUTH_TOKEN
            and settings.TWILIO_FROM_NUMBER and settings.ALERT_SMS_TO):
        channels.append("sms")
    return channels


def _deliver(channel: str, message: str, level: str) -> str:
    """"ok" once the channel accepted the message, else what went wrong."""
    try:
        {"webhook": _webhook, "email": _email, "sms": _sms}[channel](message, level)
        return "ok"
    except Exception as exc:
        # Type and status only: the message can quote the URL, which is a secret.
        error = type(exc).__name__
        if isinstance(exc, httpx.HTTPStatusError):
            error = f"HTTP {exc.response.status_code}"
        logger.error("Failed to send alert by %s: %s", channel, error)
        return error


def send_alert(message: str, level: str = "warning") -> None:
    """Fan an alert out to every configured channel. SMS only fires for
    critical/error (§8.6 priority routing); always logged regardless."""
    logger.warning("ALERT [%s]: %s", level.upper(), message)
    for channel in configured_channels():
        if channel != "sms" or level.lower() in _SMS_LEVELS:
            threading.Thread(target=_deliver, args=(channel, message, level),
                             name="send-alert").start()


def send_test_alert() -> dict:
    """Send to every configured channel, wait, and remember which accepted it."""
    result = {
        "at": datetime.now(timezone.utc).isoformat(),
        "channels": {c: _deliver(c, "Test alert: this channel works.", "critical")
                     for c in configured_channels()},
    }
    redis_client.setex(LAST_TEST_KEY, TEST_VALID_DAYS * 86400, json.dumps(result))
    return result


def channel_status() -> dict:
    raw = redis_client.get(LAST_TEST_KEY)
    last_test = json.loads(raw) if raw else None
    configured = configured_channels()
    accepted = last_test["channels"] if last_test else {}
    return {"configured": configured, "last_test": last_test,
            "verified": [c for c in configured if accepted.get(c) == "ok"]}


def verified_channels() -> list[str]:
    """Configured channels that accepted a test alert in the last 30 days."""
    return channel_status()["verified"]
