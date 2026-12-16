from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "DataHarvest"
    environment: str = "development"

    database_url: str = "postgresql+psycopg://dataharvest:dataharvest@localhost:5432/dataharvest"
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"

    secret_key: str = "dev-secret-key-replace-in-production"
    api_key_hash_salt: str = "dev-api-key-salt"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 480

    admin_username: str = "admin"
    admin_password: str = "admin123"

    crawler_user_agent: str = "DataHarvestBot/1.0 (+https://example.com/bot)"
    default_request_delay_seconds: float = 2.0
    playwright_pool_size: int = 3
    playwright_timeout_ms: int = 30000
    respect_robots_txt: bool = True
    enable_ssrf_protection: bool = True
    max_response_bytes: int = 10 * 1024 * 1024
    max_crawl_retries: int = 2
    login_rate_limit_attempts: int = 10
    login_rate_limit_window_seconds: int = 60

    price_anomaly_pct_threshold: float = 50.0
    dedup_similarity_threshold: float = 0.92
    cors_origins: list[str] = ["*"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
