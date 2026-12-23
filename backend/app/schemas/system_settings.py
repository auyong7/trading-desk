from typing import Annotated

from pydantic import BaseModel, StringConstraints


class SettingStatus(BaseModel):
    key: str
    configured: bool  # effective value (DB row or env fallback) is non-empty
    has_db_row: bool  # a system_settings row exists — this is what DELETE actually clears
    value: str | None  # populated for non-secret keys only
    masked_value: str | None  # populated for secret keys only
    updated_at: str | None
    updated_by: str | None


class SettingUpdate(BaseModel):
    value: str


class GoLiveCheck(BaseModel):
    check: str
    passed: bool
    detail: str


class GoLiveReadiness(BaseModel):
    ready: bool
    checks: list[GoLiveCheck]


_Required = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class GoLiveRequest(BaseModel):
    api_key: _Required
    secret_key: _Required
    code: _Required  # current authenticator code
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=500)]
