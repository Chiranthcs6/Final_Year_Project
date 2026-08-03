"""FastAPI application entrypoint (High-Computation Mediator).

Run with:  ``uvicorn src.main:app --reload``  (from within ``/server``).

Lifespan wires up structured logging, initialises the database, and seeds the
bootstrap Admin (Owner) on first start. Routers are mounted for auth, users,
pass management, and the worker sync API.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger
from sqlmodel import select

from . import security
from .api import admin, auth, catalog, passes, users, worker_sync
from .config import ServerSettings, get_settings
from .database import dispose_engine, init_db, session_scope
from .logging_config import configure_logging
from .models import User
from .models.enums import UserRole

settings = get_settings()


async def _seed_bootstrap_admin(config: ServerSettings) -> None:
    """Create the initial Admin account if the user table is empty.

    With no password configured, a random one is generated, written to
    ``admin_login_file``, and the account is flagged ``must_change_password``.
    """
    async with session_scope() as session:
        existing = (await session.exec(select(User))).first()
        if existing is not None:
            return

        if config.bootstrap_admin_password is not None:
            password = config.bootstrap_admin_password.get_secret_value()
            must_change = False
        else:
            password = security.generate_password()
            must_change = True

        admin = User(
            username=config.bootstrap_admin_username,
            hashed_password=security.hash_password(password),
            role=UserRole.ADMIN,
            must_change_password=must_change,
        )
        session.add(admin)
        await session.commit()

        if must_change:
            security.write_admin_login_file(
                config.admin_login_file,
                username=config.bootstrap_admin_username,
                password=password,
            )
            logger.warning(
                "Seeded admin '{}' with a RANDOM password — written to {}. "
                "Log in and change it immediately.",
                config.bootstrap_admin_username,
                config.admin_login_file,
            )
        else:
            logger.warning(
                "Seeded admin '{}' from the configured password — change it soon.",
                config.bootstrap_admin_username,
            )


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    configure_logging(settings)
    logger.info("Starting {} [{}]", settings.app_name, settings.environment)
    await init_db()
    await _seed_bootstrap_admin(settings)
    logger.info("Server ready")
    try:
        yield
    finally:
        await dispose_engine()
        logger.info("Server shutdown complete")


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(catalog.router)
app.include_router(passes.router)
app.include_router(worker_sync.router)
app.include_router(admin.router)


@app.get("/health", tags=["meta"])
async def health() -> dict[str, str]:
    return {"status": "ok", "service": settings.app_name}


@app.get("/", tags=["meta"])
async def root() -> dict[str, str]:
    return {"service": settings.app_name, "docs": "/docs"}
