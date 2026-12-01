import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from app.auth.passwords import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH

# Passwords are used exactly as typed: no trimming (other text fields are trimmed).
Password = Annotated[str, StringConstraints(strip_whitespace=False)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RegisterIn(_Strict):
    email: EmailStr
    password: Password = Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)
    display_name: str = Field(min_length=1, max_length=120)
    business_name: str = Field(min_length=2, max_length=160)
    industry: str = Field(default="other", min_length=2, max_length=80)


class LoginIn(_Strict):
    email: EmailStr
    password: Password = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    tenant_id: uuid.UUID | None = None


class SwitchTenantIn(_Strict):
    tenant_id: uuid.UUID


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_in: int
    user_id: uuid.UUID
    tenant_id: uuid.UUID


class MembershipOut(BaseModel):
    tenant_id: uuid.UUID
    tenant_name: str
    role: str


class MeOut(BaseModel):
    user_id: uuid.UUID
    email: str
    display_name: str
    active_tenant_id: uuid.UUID
    role: str
    memberships: list[MembershipOut]
