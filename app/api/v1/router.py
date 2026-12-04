from fastapi import APIRouter

from app.api.v1.documents import documents_router, users_router

v1_api_router = APIRouter()
v1_api_router.include_router(documents_router, prefix="/documents", tags=["Documents"])
v1_api_router.include_router(users_router, prefix="/users", tags=["Users"])
