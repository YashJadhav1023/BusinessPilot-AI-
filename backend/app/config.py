"""Application settings, loaded from environment variables (see .env.example)."""

from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PLACEHOLDER_MARKER = "REPLACE_WITH"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore", case_sensitive=True)

    APP_ENV: str = "development"
    APP_NAME: str = "BusinessPilot AI"
    APP_VERSION: str = "0.1.0"
    LOG_LEVEL: str = "INFO"
    CORS_ALLOWED_ORIGINS: str = "http://localhost:3000"

    DATABASE_URL: str
    REDIS_URL: str = ""
    CELERY_BROKER_URL: str = "memory://"
    CELERY_RESULT_BACKEND: str = ""
    CELERY_TASK_ALWAYS_EAGER: bool = False

    APP_SECRET_KEY: str = Field(min_length=32)
    JWT_SIGNING_KEY: str = Field(min_length=32)
    JWT_ISSUER: str = "http://localhost:8000"
    JWT_AUDIENCE: str = "businesspilot-api"
    ACCESS_TOKEN_TTL_SECONDS: int = 900
    REFRESH_TOKEN_TTL_SECONDS: int = 2_592_000
    AUTH_COOKIE_SECURE: bool = True

    APP_PUBLIC_URL: str = "http://127.0.0.1:3000"  # used to build invitation links
    API_PUBLIC_URL: str = "http://127.0.0.1:8000"  # used to build public enquiry-form links
    FORM_SUBMISSIONS_PER_IP_PER_15MIN: int = 10

    # Google Calendar (Milestone 4). Empty client id = Google connection switched off.
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    GOOGLE_REDIRECT_URI: str = "http://127.0.0.1:8000/v1/integrations/google/callback"
    GOOGLE_CALENDAR_SCOPES: str = (
        "https://www.googleapis.com/auth/calendar.events "
        "https://www.googleapis.com/auth/calendar.freebusy"
    )
    INVITE_TTL_HOURS: int = 72

    MAX_IMPORT_BYTES: int = 5 * 1024 * 1024
    MAX_IMPORT_ROWS: int = 10_000

    # Base64 of 32 random bytes. Encrypts marketplace API keys at rest (AES-256-GCM).
    TOKEN_ENCRYPTION_KEY: str = ""
    INDIAMART_API_URL: str = "https://mapi.indiamart.com/wservce/crm/crmListing/v2/"
    TRADEINDIA_API_URL: str = "https://www.tradeindia.com/utils/my_inquiry.html"
    LEAD_SYNC_INTERVAL_SECONDS: int = 300  # IndiaMART allows one call per 5 minutes
    # Local runs without Celery beat: poll connected lead sources from inside the API.
    LEAD_SYNC_LOCAL_POLLER: bool = False

    # AI provider (Milestone 3). "disabled" until the owner chooses a provider and key.
    # openai_compatible covers OpenAI, Gemini (https://generativelanguage.googleapis.com/v1beta/openai)
    # and other OpenAI-compatible APIs. "fake" is for tests and demos; it calls nothing.
    LLM_PROVIDER: str = "disabled"
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = "https://api.openai.com/v1"
    LLM_MODEL: str = ""
    LLM_TIMEOUT_SECONDS: float = 45
    LLM_MAX_RETRIES: int = 2
    LLM_MONTHLY_BUDGET_INR: float = 1000
    LLM_DAILY_BUDGET_INR: float = 50
    # Always enforced, even if token prices are left at 0.
    LLM_MAX_CALLS_PER_DAY: int = 200
    # Price per million tokens, in INR, for cost metering. Set from the provider's price list.
    LLM_INPUT_COST_PER_MTOK_INR: float = 0
    LLM_OUTPUT_COST_PER_MTOK_INR: float = 0
    # Off by default: phone numbers and emails are not sent to the AI provider.
    LLM_SHARE_CONTACT_DETAILS: bool = False

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.CORS_ALLOWED_ORIGINS.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"

    @model_validator(mode="after")
    def _refuse_placeholders_in_production(self) -> "Settings":
        if self.is_production:
            for name in (
                "DATABASE_URL",
                "APP_SECRET_KEY",
                "JWT_SIGNING_KEY",
                "REDIS_URL",
                "TOKEN_ENCRYPTION_KEY",
            ):
                if _PLACEHOLDER_MARKER in getattr(self, name):
                    raise ValueError(f"{name} still holds a placeholder value")
            if not self.AUTH_COOKIE_SECURE:
                raise ValueError("AUTH_COOKIE_SECURE must be true in production")
            if "*" in self.cors_origins:
                raise ValueError("CORS wildcard origin is not allowed in production")
            if self.LLM_PROVIDER == "openai_compatible" and (
                self.LLM_INPUT_COST_PER_MTOK_INR <= 0 or self.LLM_OUTPUT_COST_PER_MTOK_INR <= 0
            ):
                raise ValueError(
                    "Set LLM_INPUT_COST_PER_MTOK_INR and LLM_OUTPUT_COST_PER_MTOK_INR so the "
                    "AI budget caps can work"
                )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
