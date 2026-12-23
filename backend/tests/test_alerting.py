"""Alert channel fan-out (§8.6 / audit roadmap P2-12)."""

import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from app.core import alerting
from app.core.alerting import send_alert


def _delivered():
    """Alerts go out on their own threads; wait for them."""
    for t in threading.enumerate():
        if t.name == "send-alert":
            t.join(10)


def test_unconfigured_channels_are_skipped(mocker):
    """With no channel settings, send_alert only logs — no network calls."""
    post = mocker.patch("app.core.alerting.httpx.post")
    smtp = mocker.patch("app.core.alerting.smtplib.SMTP")
    mocker.patch.multiple("app.core.alerting.settings",
                          ALERT_WEBHOOK_URL="", SMTP_HOST="",
                          TWILIO_ACCOUNT_SID="")
    send_alert("hello", level="critical")
    _delivered()
    post.assert_not_called()
    smtp.assert_not_called()


def test_webhook_and_email_fire_for_all_levels(mocker):
    post = mocker.patch("app.core.alerting.httpx.post")
    smtp_cls = mocker.patch("app.core.alerting.smtplib.SMTP")
    mocker.patch.multiple(
        "app.core.alerting.settings",
        ALERT_WEBHOOK_URL="https://hooks.example/x",
        SMTP_HOST="smtp.example", SMTP_PORT=587, SMTP_USER="u",
        SMTP_PASSWORD="p", ALERT_EMAIL_FROM="bot@example",
        ALERT_EMAIL_TO="me@example",
        TWILIO_ACCOUNT_SID="", TWILIO_AUTH_TOKEN="",
        TWILIO_FROM_NUMBER="", ALERT_SMS_TO="")

    send_alert("new trade entered", level="info")
    _delivered()
    post.assert_called_once()  # webhook only — SMS unconfigured + info level
    assert "[INFO]" in post.call_args.kwargs["json"]["text"]
    smtp_cls.return_value.__enter__.return_value.send_message.assert_called_once()


def test_sms_fires_only_for_critical_and_error(mocker):
    post = mocker.patch("app.core.alerting.httpx.post")
    mocker.patch.multiple(
        "app.core.alerting.settings",
        ALERT_WEBHOOK_URL="", SMTP_HOST="",
        TWILIO_ACCOUNT_SID="AC123", TWILIO_AUTH_TOKEN="tok",
        TWILIO_FROM_NUMBER="+15550001111", ALERT_SMS_TO="+15552223333")

    send_alert("circuit breaker tripped", level="critical")
    _delivered()
    assert post.call_count == 1
    assert "api.twilio.com" in post.call_args.args[0]
    assert post.call_args.kwargs["data"]["To"] == "+15552223333"

    post.reset_mock()
    send_alert("routine note", level="warning")
    _delivered()
    post.assert_not_called()


def test_channel_failure_never_raises(mocker):
    mocker.patch("app.core.alerting.httpx.post", side_effect=RuntimeError("down"))
    mocker.patch.multiple("app.core.alerting.settings",
                          ALERT_WEBHOOK_URL="https://hooks.example/x",
                          SMTP_HOST="", TWILIO_ACCOUNT_SID="")
    send_alert("still fine", level="error")  # must not raise
    _delivered()


# ── one tested channel is required (external audit RL-2) ─────────────────────
def _channels(mocker, **values):
    base = dict(ALERT_WEBHOOK_URL="", SMTP_HOST="", SMTP_PORT=587, SMTP_USER="", SMTP_PASSWORD="",
                ALERT_EMAIL_FROM="", ALERT_EMAIL_TO="", TWILIO_ACCOUNT_SID="",
                TWILIO_AUTH_TOKEN="", TWILIO_FROM_NUMBER="", ALERT_SMS_TO="")
    mocker.patch.multiple("app.core.alerting.settings", **{**base, **values})


@pytest.fixture
def store(mocker):
    data = {}
    mocker.patch("app.core.alerting.redis_client", SimpleNamespace(
        get=data.get, setex=lambda k, ttl, v: data.__setitem__(k, v)))
    return data


SECRET_URL = "https://hooks.example/SECRETPATH"


def _response(status):
    return httpx.Response(status, request=httpx.Request("POST", SECRET_URL))


def test_a_tested_channel_is_verified(mocker, store):
    _channels(mocker, ALERT_WEBHOOK_URL=SECRET_URL)
    assert alerting.verified_channels() == []
    mocker.patch("app.core.alerting.httpx.post", return_value=_response(200))
    result = alerting.send_test_alert()
    assert result["channels"] == {"webhook": "ok"}
    assert alerting.verified_channels() == ["webhook"]


def test_a_refusing_webhook_is_not_verified_and_its_url_stays_out_of_the_logs(mocker, store, caplog):
    """httpx only raises on transport errors, so a deleted webhook's 404 looked delivered."""
    _channels(mocker, ALERT_WEBHOOK_URL=SECRET_URL)
    mocker.patch("app.core.alerting.httpx.post", return_value=_response(404))
    result = alerting.send_test_alert()
    assert "404" in result["channels"]["webhook"]
    assert alerting.verified_channels() == []
    assert "404" in caplog.text
    assert "SECRETPATH" not in caplog.text + str(result)


def test_a_failed_retest_or_a_removed_channel_is_no_longer_verified(mocker, store):
    _channels(mocker, ALERT_WEBHOOK_URL=SECRET_URL)
    post = mocker.patch("app.core.alerting.httpx.post", return_value=_response(200))
    alerting.send_test_alert()
    _channels(mocker)
    assert alerting.verified_channels() == []
    _channels(mocker, ALERT_WEBHOOK_URL=SECRET_URL)
    post.return_value = _response(500)
    alerting.send_test_alert()
    assert alerting.verified_channels() == []


def test_the_test_alert_covers_sms(mocker, store):
    _channels(mocker, TWILIO_ACCOUNT_SID="AC1", TWILIO_AUTH_TOKEN="t",
              TWILIO_FROM_NUMBER="+1", ALERT_SMS_TO="+2")
    mocker.patch("app.core.alerting.httpx.post", return_value=_response(201))
    assert alerting.send_test_alert()["channels"] == {"sms": "ok"}


def test_a_slow_channel_does_not_hold_up_the_caller(mocker):
    """The breakers alert before they flatten, so sending must not block them."""
    release = threading.Event()
    _channels(mocker, ALERT_WEBHOOK_URL=SECRET_URL)
    mocker.patch("app.core.alerting.httpx.post", side_effect=lambda *a, **k: release.wait(5))
    started = time.monotonic()
    send_alert("circuit breaker tripped", level="critical")
    waited = time.monotonic() - started
    release.set()
    _delivered()
    assert waited < 1
