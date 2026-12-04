from hashlib import sha256
from secrets import compare_digest
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import TypeAdapter, ValidationError

from app.api.errors.exceptions import InvalidCredentials, InvalidUserIdentity, PartnerAccessForbidden
from app.core.settings.prod import ProdSettings


user_id_adapter = TypeAdapter(UUID)
bearer = HTTPBearer(auto_error=False)


def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    header_user_id: Annotated[str | None, Header(
        alias="X-User-ID",
        description="Simulated user identity used in local and sandbox profiles.",
        examples=["8b36ec52-4848-4cf3-8cf0-623b020bc885"],
    )] = None,
) -> str:
    settings = request.app.state.settings
    if isinstance(settings, ProdSettings):
        if credentials:
            digest = sha256(credentials.credentials.encode("utf-8")).hexdigest()
            if owner := settings.user_token_hashes.get(digest):
                return str(owner)
        raise InvalidCredentials()

    try:
        return str(user_id_adapter.validate_python(header_user_id))
    except ValidationError:
        raise InvalidUserIdentity() from None


def require_partner(
    request: Request,
    partner_key: Annotated[str | None, Header(
        alias="X-Partner-Key",
        description="Required for partner lookup. Enter the configured partner API key.",
    )] = None,
) -> None:
    configured_key = request.app.state.settings.partner_api_key.get_secret_value()
    if not configured_key or not partner_key or not compare_digest(
        partner_key.encode("utf-8"), configured_key.encode("utf-8"),
    ):
        raise PartnerAccessForbidden()


Owner = Annotated[str, Depends(get_current_user)]
