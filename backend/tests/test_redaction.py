from app.core.redaction import redact_sensitive_data


def test_redact_sensitive_data_redacts_url_query_credentials():
    assert redact_sensitive_data(
        "request failed: https://api.polygon.io/v3/trades?apiKey=polygon-secret&limit=250"
    ) == "request failed: https://api.polygon.io/v3/trades?apiKey=<redacted>&limit=250"


def test_redact_sensitive_data_redacts_common_non_url_forms():
    rendered = redact_sensitive_data(
        'Authorization: Bearer bearer-secret, body={"api_key":"json-secret"}'
    )
    assert "bearer-secret" not in rendered
    assert "json-secret" not in rendered
    assert "<redacted>" in rendered
