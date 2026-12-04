from fastapi import FastAPI

from app.api.health import health_router
from app.api.router import api_router
from app.api.v1.router import v1_api_router
from app.core.errors.handlers import add_exception_handlers
from app.core.events import lifespan
from app.core.middlewares.handlers import add_middlewares
from app.core.settings import load_settings
from app.core.settings.app import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    application = FastAPI(title=settings.project_name, lifespan=lifespan)
    application.state.settings = settings
    add_exception_handlers(application)
    add_middlewares(application, settings)
    application.include_router(health_router)
    application.include_router(api_router, prefix=settings.ms_prefix)
    application.include_router(v1_api_router, include_in_schema=False)
    return application


app = create_app()
