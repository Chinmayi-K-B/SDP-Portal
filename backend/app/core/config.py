from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ folder and backend/.env, resolved relative to this file so it works from any cwd
BACKEND_DIR = Path(__file__).resolve().parents[2]
ENV_FILE = BACKEND_DIR / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore"
    )

    app_name: str = "SDP Document Portal API"
    database_url: str  # required: no default on purpose, so a missing .env fails loudly
    cors_origins: str = "http://localhost:3000"

    # --- Phase 2: authentication ---
    secret_key: str  # required; signs JWT login tokens
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60

    # --- Authentication rate limits ---
    login_rate_limit_per_minute: int = 10
    ip_rate_limit_per_minute: int = 60
    otp_valid_minutes: int = 5
    otp_resend_cooldown_seconds: int = 60
    otp_max_attempts: int = 5
    otp_codes_per_hour: int = 10
    otp_email_backend: str = "console"
    otp_hmac_secret: str | None = None
    smtp_host: str = "localhost"
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_security: str = "starttls"
    auto_create_demo_students: bool = False

    # --- Phase 2: uploads ---
    upload_dir: str = "uploads"  # relative paths are resolved against backend/
    max_upload_mb: int = 5
    max_zip_upload_mb: int = 10  # per-file limit for ZIP bundles of PDFs (env: MAX_ZIP_UPLOAD_MB)
    # ZIP bundles (Phase 3 of the enhancement plan). The archive size limit is max_zip_upload_mb above.
    zip_max_entries: int = 20  # env: ZIP_MAX_ENTRIES
    zip_max_uncompressed_mb: int = 50  # env: ZIP_MAX_UNCOMPRESSED_MB (total unpacked size)
    zip_max_ratio: int = 100  # env: ZIP_MAX_RATIO (unpacked : packed; higher is treated as a zip bomb)
    ocr_max_pages_per_document: int = 30  # env: OCR_MAX_PAGES_PER_DOCUMENT
    # Malware scanning: "none" (default: NO scanning happens and nothing claims it did) or "clamd" (a ClamAV daemon you run).
    malware_scanner: str = "none"
    clamd_host: str | None = None
    clamd_port: int = 3310
    clamd_socket: str | None = None  # a unix socket path instead of host:port
    # Payment. Only "sandbox" exists today: there is no payment gateway integration, so no real money is ever taken or returned.
    payment_mode: str = "sandbox"  # env: PAYMENT_MODE
    max_transcript_copies: int = 10  # env: MAX_TRANSCRIPT_COPIES (the most copies one transcript application may ask for)
    # Excel reports (Phase 5). A report holds EVERY matching application; above this many the request is refused (never truncated), so the
    # administrator narrows the filters instead of silently getting a partial report.
    report_max_rows: int = 20000  # env: REPORT_MAX_ROWS
    max_files_per_application: int = 5  # the single place this limit is defined (env: MAX_FILES_PER_APPLICATION)

    @field_validator("secret_key")
    @classmethod
    def secret_key_must_be_real(cls, v: str) -> str:
        if v.startswith("CHANGE_ME") or len(v) < 32:
            raise ValueError(
                "SECRET_KEY must be a random value of at least 32 characters. Generate one with: "
                'python -c "import secrets; print(secrets.token_urlsafe(48))"'
            )
        return v

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def upload_path(self) -> Path:
        p = Path(self.upload_dir)
        return p if p.is_absolute() else BACKEND_DIR / p

    @property
    def max_zip_upload_bytes(self) -> int:
        return self.max_zip_upload_mb * 1024 * 1024

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


settings = Settings()
