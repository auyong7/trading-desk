from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, EmailStr, Field


def _bcrypt_length(value: str) -> str:
    if len(value.encode()) > 72:
        raise ValueError("password must be at most 72 bytes")
    return value


NewPassword = Annotated[str, Field(min_length=12), AfterValidator(_bcrypt_length)]


class RegisterRequest(BaseModel):
    email: EmailStr
    password: NewPassword


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class LoginResponse(BaseModel):
    access_token: str | None = None
    token_type: str = "bearer"
    mfa_required: bool = False
    mfa_token: str | None = None


class Verify2FARequest(BaseModel):
    mfa_token: str
    code: str = Field(min_length=6, max_length=9)  # 6-digit TOTP or XXXX-XXXX backup code


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: NewPassword
    code: str | None = None  # required while 2FA is on


class TotpStatusResponse(BaseModel):
    enabled: bool


class TotpSetupRequest(BaseModel):
    password: str | None = None
    code: str | None = None


class TotpSetupResponse(BaseModel):
    secret: str
    otpauth_uri: str
    qr_code_data_uri: str


class TotpEnableRequest(BaseModel):
    code: str = Field(min_length=6, max_length=6)


class TotpEnableResponse(BaseModel):
    backup_codes: list[str]


class TotpDisableRequest(BaseModel):
    password: str
    code: str | None = None


class MeResponse(BaseModel):
    id: int
    email: str
    avatar_url: str | None
    is_admin: bool
    preferred_language: Literal["en", "zh-TW"] = "en"


class LanguagePreference(BaseModel):
    language: Literal["en", "zh-TW"]
