from pydantic_settings import SettingsConfigDict

from app.core.settings.app import DeploymentSettings


class SandboxSettings(DeploymentSettings):
    model_config = SettingsConfigDict(env_file=".env.sandbox")

    mongo_db: str = "cohort_sandbox"
