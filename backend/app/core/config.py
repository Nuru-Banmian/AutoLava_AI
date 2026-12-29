from functools import lru_cache
from pathlib import Path
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AUTOLAVA_",
        env_file=ROOT_ENV_FILE,
        extra="ignore",
    )

    environment: str = "development"
    database_path: Path = Path("../.autolava-local/autolava.sqlite3")
    backup_directory: Path = Path("../.autolava-local/backups")
    backup_ssh_host: str = ""
    backup_ssh_user: str = ""
    backup_ssh_directory: str = ""
    backup_ssh_key_file: Path | None = None
    backup_ssh_known_hosts_file: Path | None = None
    backup_restore_report_file: Path | None = None
    maintenance_timezone: str = "Europe/Rome"
    jwt_secret: SecretStr = SecretStr("development-only-secret")
    bootstrap_username: str = ""
    cookie_secure: bool = False
    cors_origins: list[str] = ["http://localhost:5173"]
    deepseek_api_key: SecretStr = SecretStr("")
    deepseek_model: str = "deepseek-flash"
    deepseek_use_system_proxy: bool = True
    assistant_timeout_seconds: int = Field(default=85, ge=5, le=180)
    assistant_max_rounds: int = Field(default=10, ge=1, le=16)
    weather_max_inflight: int = Field(default=4, ge=1, le=32)
    @property
    def baidu_backup_root(self) -> Path:
        return self.database_path.parent / ".baidu-backup"

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        if self.environment.lower() != "production":
            return self
        secret = self.jwt_secret.get_secret_value().strip()
        weak_secret_markers = ("development", "example", "change-me", "changeme")
        if len(secret) < 32 or any(marker in secret.lower() for marker in weak_secret_markers):
            raise ValueError("production requires a random JWT secret of at least 32 characters")
        if str(self.database_path) == ":memory:":
            raise ValueError("production requires a file-backed SQLite database")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
