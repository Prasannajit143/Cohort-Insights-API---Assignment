from typing import Annotated
from uuid import UUID

from pydantic import Field, StringConstraints
from pydantic_settings import SettingsConfigDict

from app.core.settings.app import DeploymentSettings


class ProdSettings(DeploymentSettings):
    model_config = SettingsConfigDict(env_file=".env.prod")

    user_token_hashes: dict[Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")], UUID] = Field(
        default_factory=dict
    )
    partner_ref_writers: set[UUID] = Field(default_factory=set)
    force_https: bool = True
    mongo_db: str = "cohort"
    failure_probability: float = Field(0, ge=0, le=1)
    simulation_time_scale: float = Field(0, ge=0, le=1)
