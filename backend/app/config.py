from pydantic_settings import BaseSettings, SettingsConfigDict
from functools import lru_cache


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),
        extra="ignore",
        env_file_encoding="utf-8",
    )

    DATABASE_URL: str = "postgresql://srinamo:srinamo_secret_change_me@localhost:5432/srinamo_pms"
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379
    JWT_SECRET: str = "change-me-to-a-long-random-string-min-32-chars"
    JWT_EXPIRES_IN: str = "1d"
    JWT_REFRESH_SECRET: str = "another-long-random-string-min-32-chars"
    JWT_REFRESH_EXPIRES_IN: str = "7d"
    MINIO_ENDPOINT: str = "localhost"
    MINIO_PORT: int = 9000
    MINIO_ROOT_USER: str = "srinamo_minio"
    MINIO_ROOT_PASSWORD: str = "minio_secret_change_me"
    MINIO_BUCKET: str = "srinamo-documents"
    MINIO_USE_SSL: bool = False
    RESORT_NAME: str = "SriNamo Farms Resort"
    N8N_WEBHOOK_BASE: str = "http://localhost:5678/webhook"
    N8N_WEBHOOK_SECRET: str = ""
    WHATSAPP_ENABLED: bool = False
    WHATSAPP_PHONE_NUMBER_ID: str = ""
    # Where WhatsApp messages go: "n8n" (Meta Cloud API through the n8n/ workflows) or "zoft" (the Zoft
    # flow "SriNamo CRM WhatsApp", which checks ZOFT_WHATSAPP_SECRET and sends through Twilio).
    WHATSAPP_PROVIDER: str = "n8n"
    ZOFT_WHATSAPP_WEBHOOK_URL: str = ""
    ZOFT_WHATSAPP_SECRET: str = ""
    # Testing only: every WhatsApp goes to this number instead of the guest's ("" = off).
    WHATSAPP_TEST_RECIPIENT: str = ""
    PUBLIC_BASE_URL: str = "http://localhost:8088"
    RESORT_MAP_URL: str = "https://maps.app.goo.gl/srinamofarms"
    REVIEW_URL: str = "https://g.page/r/srinamofarms/review"
    ICAL_FEED_TOKEN: str = "srinamo-ical-change-me"
    ICAL_IMPORT_URL: str = ""
    # TEMPORARY: owner must confirm the rate before real billing
    GST_TOTAL_PERCENT: float = 0
    CALL_RECORDING_MAX_BYTES: int = 25 * 1024 * 1024
    # Zoft AI assistant: the worker pulls its enquiries, calls, transcripts and recordings
    # with a read-only key (voice:view + tables:view, this resort's project only).
    ZOFT_SYNC_ENABLED: bool = False
    ZOFT_API_BASE: str = "https://api.flow.zoft.ai/api"
    ZOFT_API_KEY: str = ""
    ZOFT_PROJECT_ID: str = ""
    ZOFT_AGENT_ID: str = ""
    # More assistants in the same Zoft project (for example a day-before reminder caller), comma-separated.
    ZOFT_AGENT_IDS: str = ""
    ZOFT_ENQUIRY_TABLE_ID: str = ""
    # Zoft "Talk here" browser test calls are skipped unless this is true.
    ZOFT_SYNC_TEST_CALLS: bool = False
    # Largest recording downloaded from Zoft (WAV, about 5.6 MB a minute) before it is
    # turned into a small MP3. A file kept as WAV (no ffmpeg) is refused above this.
    ZOFT_RECORDING_MAX_BYTES: int = 400 * 1024 * 1024
    # The Zoft AI assistant's live calls into the CRM during a phone call: check room availability
    # and hold rooms (unpaid) for a caller who wants to book. Every call carries AGENT_API_KEY.
    AGENT_API_ENABLED: bool = False
    AGENT_API_KEY: str = ""
    # Smallest group the resort takes (adults and children together). The assistant's room check and
    # hold refuse smaller groups politely. 0 = no minimum.
    AGENT_MIN_GUESTS: int = 0
    # Emails (booking confirmation, day-before reminder, new-call alert) go out through the Zoft
    # "SriNamo CRM emails" flow, which checks ZOFT_EMAIL_SECRET and sends from its Gmail.
    EMAIL_ENABLED: bool = False
    ZOFT_EMAIL_WEBHOOK_URL: str = ""
    ZOFT_EMAIL_SECRET: str = ""
    EMAIL_SENDER_NAME: str = "SriNamo Farms"
    # While testing: every email goes to this inbox instead (subject says who it was for).
    EMAIL_TEST_RECIPIENT: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
