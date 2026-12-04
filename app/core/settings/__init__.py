from pydantic_settings import BaseSettings

from app.core.settings.app import Settings
from app.core.settings.prod import ProdSettings
from app.core.settings.sandbox import SandboxSettings


class EnvironmentSettings(BaseSettings):
    model_config = Settings.model_config

    app_env: str = "local"


def load_settings() -> Settings:
    environment = EnvironmentSettings().app_env.strip().lower()
    profiles = {"local": Settings, "sandbox": SandboxSettings, "prod": ProdSettings}
    if environment not in profiles:
        raise ValueError("APP_ENV must be local, sandbox, or prod")
    return profiles[environment]()
