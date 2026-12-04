from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    project_name: str = "Cohort Insights API"
    ms_prefix: str = ""

    allowed_hosts: list[str] = Field(default_factory=lambda: ["*"], min_length=1)
    force_https: bool = False
    cors_origins: list[str] = Field(default_factory=list)
    cors_origin_regex: str | None = None
    cors_credentials: bool = False
    cors_methods: list[str] = Field(default_factory=lambda: ["GET"])
    cors_headers: list[str] = Field(default_factory=list)

    mongo_uri: str = "mongodb://localhost:27017"
    mongo_db: str = "cohort"
    redis_url: str = "redis://localhost:6379/0"
    partner_api_key: SecretStr = SecretStr("")
    cache_ttl: int = Field(3600, gt=0)
    active_count_ttl: int = Field(60, gt=0)
    worker_concurrency: int = Field(4, gt=0)
    worker_poll_seconds: float = Field(0.5, gt=0)
    worker_lease_seconds: int = Field(60, ge=30)
    stage_attempts: int = Field(3, ge=1, le=10)
    failure_probability: float = Field(0.1, ge=0, le=1)
    simulation_time_scale: float = Field(1, ge=0, le=1)

    @field_validator("ms_prefix")
    @classmethod
    def normalize_prefix(cls, value: str) -> str:
        return f"/{value.strip('/')}" if value.strip("/") else ""


class DeploymentSettings(Settings):
    model_config = SettingsConfigDict(env_file=None)

    allowed_hosts: list[str] = Field(min_length=1)
    force_https: bool = True
    mongo_uri: str = Field(min_length=1)
    redis_url: str = Field(min_length=1)

    @field_validator("allowed_hosts")
    @classmethod
    def validate_allowed_hosts(cls, value: list[str]) -> list[str]:
        if "*" in value or any(not host.strip() for host in value):
            raise ValueError("Specify allowed hosts explicitly")
        return value
