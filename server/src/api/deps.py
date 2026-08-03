"""Shared FastAPI dependencies: DB session, settings, and RBAC gatekeepers.

RBAC is enforced here at the routing layer (rules.md §3): ``require_admin``
guards Admin-only operations, and ``verify_worker_key`` guards the worker sync
endpoint with a constant-time shared-key check.
"""

from __future__ import annotations

import secrets
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from .. import security
from ..config import ServerSettings, get_settings
from ..database import get_session
from ..models import User
from ..models.enums import UserRole

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")

SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[ServerSettings, Depends(get_settings)]


async def get_current_user(
    token: Annotated[str, Depends(oauth2_scheme)],
    session: SessionDep,
    settings: SettingsDep,
) -> User:
    credentials_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = security.decode_access_token(token, settings)
    except ValueError:
        raise credentials_error from None

    result = await session.exec(select(User).where(col(User.username) == payload.sub))
    user = result.first()
    if user is None or not user.is_active:
        raise credentials_error
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def require_admin(user: CurrentUser) -> User:
    """Ensure the caller is an Admin (Owner)."""
    if user.role is not UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required"
        )
    return user


AdminUser = Annotated[User, Depends(require_admin)]


async def verify_worker_key(
    settings: SettingsDep,
    x_worker_key: Annotated[str | None, Header(alias="X-Worker-Key")] = None,
) -> None:
    """Authenticate the worker via a shared API key (constant-time compare)."""
    expected = settings.worker_api_key.get_secret_value()
    if not x_worker_key or not secrets.compare_digest(x_worker_key, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing worker API key"
        )
