from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")  # .env carries reference-only vars (e.g. the claude.ai connector's Alpha Vantage key) that Settings doesn't declare a field for

    POSTGRES_PASSWORD: str = ""   # unused by app; consumed by docker-compose's ${POSTGRES_PASSWORD} interpolation
    DATABASE_URL: str
    DATABASE_SYNC_URL: str
    REDIS_URL: str
    TZ: str = "America/New_York"  # NYSE market-hours logic + Celery beat schedule are pinned to this; see README's Timezone section
    POLYGON_API_KEY: str
    POLYGON_API_KEY_2: str = ""  # second free-tier key; ingest/polygon_keys.py round-robins between both to raise effective throughput
    FRED_API_KEY: str
    JWT_SECRET: str
    SETTINGS_ENCRYPTION_KEY: str = ""  # Fernet key unlocking the system_settings table; generate: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    SETTINGS_ENCRYPTION_KEY_PREVIOUS: str = ""  # the old key, only while rotating (app/core/key_rotation.py)
    ALPHA_VANTAGE_API_KEY: str = ""
    ALPHA_VANTAGE_API_KEY_2: str = ""  # failover once ALPHA_VANTAGE_API_KEY hits its daily cap; see ingest/alpha_vantage_keys.py
    MARKETAUX_API_KEY: str = ""
    FMP_API_KEY: str = ""
    ANTHROPIC_API_KEY: str = ""
    OPENAI_API_KEY: str = ""
    AI_PROVIDER: str = "anthropic"   # "anthropic" | "openai"
    AI_MODEL: str = ""  # single model used for every AI call; blank = the active provider's default (ai.base.DEFAULT_MODELS)
    ALPACA_API_KEY: str = ""
    ALPACA_SECRET_KEY: str = ""
    ALPACA_PAPER: bool = True
    AUTO_EXECUTE_AI_SETUPS: bool = False
    AI_JOB_AUTO_TRADE_SETUPS_ENABLED: bool = True
    AI_JOB_WEEKLY_DIGEST_ENABLED: bool = True
    # This is a single-administrator appliance. Registration is an explicit,
    # one-time bootstrap escape hatch; leave it off in every deployed instance.
    REGISTRATION_ENABLED: bool = False
    ADMIN_EMAIL: str = ""     # if set with ADMIN_PASSWORD, seeded as the sole administrator on startup
    ADMIN_PASSWORD: str = ""
    ENVIRONMENT: str = "development"
    # Production startup fails closed unless the reverse-proxy/TLS contract is
    # explicitly declared. Comma-separated hostnames are consumed by
    # TrustedHostMiddleware in app.main.
    ALLOWED_HOSTS: str = ""
    PUBLIC_BASE_URL: str = ""
    TLS_TERMINATED: bool = False
    # Comma-separated CIDRs of the reverse proxy hop(s) allowed to set
    # X-Forwarded-For (e.g. the docker-compose network nginx runs on).
    # Empty (the default) trusts nothing — request.client.host stays the
    # raw TCP peer, exactly like before this existed. See app/core/proxy_trust.py.
    TRUSTED_PROXY_CIDRS: str = ""
    ALERT_WEBHOOK_URL: str = ""
    # Pinged after each successful risk-monitor run, so an outside service can
    # alert when the pings stop.
    HEARTBEAT_URL: str = ""
    AI_RATE_LIMIT_PER_MINUTE: int = 20        # per-user cap on /ai/* routes
    AI_DAILY_LIMIT_PER_USER: int = 300        # per-user daily cap on the same routes (spend ceiling)
    POLYGON_RATE_LIMIT_PER_MINUTE: int = 100  # provider cap; set 5 on the free tier
    # Alert channels (§8.6) — each channel activates when its settings are set
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    ALERT_EMAIL_FROM: str = ""
    ALERT_EMAIL_TO: str = ""
    TWILIO_ACCOUNT_SID: str = ""
    TWILIO_AUTH_TOKEN: str = ""
    TWILIO_FROM_NUMBER: str = ""
    ALERT_SMS_TO: str = ""


settings = Settings()  # type: ignore[call-arg]  # pydantic-settings supplies required fields from env/.env at runtime, not via constructor args
