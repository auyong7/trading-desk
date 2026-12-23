"""Task-failure helper: the alert must not depend on the dead-letter list."""
from app.tasks import failure_handling


def test_failure_alert_is_sent_when_redis_refuses_the_record(mocker):
    """Redis refuses writes when it is full, which also stops the breakers."""
    mocker.patch("app.core.redis_client.redis_client").lpush.side_effect = RuntimeError("OOM")
    alert = mocker.patch("app.core.alerting.send_alert")
    failure_handling._on_failure("risk_monitor", ValueError("boom"))
    assert "boom" in alert.call_args.args[0] and alert.call_args.kwargs["level"] == "error"
