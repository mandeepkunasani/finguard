from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "FinGuard"
    environment: str = "development"
    database_url: str = "sqlite:///./data/finguard.db"

    jwt_secret: str = "change-me-in-.env"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 30
    refresh_token_days: int = 7
    # Fernet key used to encrypt sensitive settings at rest. Generate with:
    # python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    fernet_key: str = ""

    redis_url: str = ""  # empty -> in-memory fallbacks (tests / bare local run)

    kafka_enabled: bool = False
    kafka_bootstrap: str = "localhost:9092"
    kafka_topic_raw: str = "transactions.raw"
    kafka_topic_dlq: str = "transactions.dlq"
    kafka_group_id: str = "finguard-scoring"
    kafka_max_retries: int = 3

    opensearch_url: str = ""  # empty -> SQL search fallback
    opensearch_index_prefix: str = "finguard"

    mlflow_tracking_uri: str = ""  # empty -> skip MLflow logging, local registry only
    model_dir: str = "./data/models"
    upload_dir: str = "./data/uploads"
    max_upload_mb: int = 10

    rate_limit_per_minute: int = 300
    auth_rate_limit_per_minute: int = 20

    seed_on_startup: bool = True
    seed_transactions: int = 3000
    cors_origins: str = "http://localhost:5173"

    @property
    def model_path(self) -> Path:
        p = Path(self.model_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def upload_path(self) -> Path:
        p = Path(self.upload_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p


@lru_cache
def get_settings() -> Settings:
    return Settings()
