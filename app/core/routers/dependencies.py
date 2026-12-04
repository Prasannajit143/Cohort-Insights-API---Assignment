from typing import Annotated

from fastapi import Depends, Request

from app.db.storage import Storage


def get_storage(request: Request) -> Storage:
    return request.app.state.storage


DB = Annotated[Storage, Depends(get_storage)]
