"""Authentication router: OAuth2 password login → JWT.

Login is protected against brute force by a per-username lockout (rules.md §3):
after ``login_max_failed_attempts`` failures within the window the account is
temporarily locked and returns HTTP 429. A self-service forgot-password endpoint
flags the account without revealing whether the username exists.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from loguru import logger
from sqlmodel import col, select

from .. import security
from ..models import User
from ..rate_limit import get_login_rate_limiter
from ..schemas import ForgotPasswordRequest, MessageResponse, PasswordChange, Token, UserRead
from .deps import CurrentUser, SessionDep, SettingsDep

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _locked_out_error(seconds: float) -> HTTPException:
    retry = max(1, math.ceil(seconds))
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=f"too many failed login attempts; try again in {retry}s",
        headers={"Retry-After": str(retry)},
    )


@router.post("/login", response_model=Token)
async def login(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    session: SessionDep,
    settings: SettingsDep,
) -> Token:
    limiter = get_login_rate_limiter()
    username = form_data.username

    locked_for = limiter.seconds_until_unlock(username)
    if locked_for > 0:
        raise _locked_out_error(locked_for)

    result = await session.exec(select(User).where(col(User.username) == username))
    user = result.first()
    if (
        user is None
        or not user.is_active
        or not security.verify_password(form_data.password, user.hashed_password)
    ):
        lockout = limiter.record_failure(username)
        if lockout > 0:
            logger.bind(username=username).warning(
                "Account locked after repeated failed logins ({}s)", int(lockout)
            )
            raise _locked_out_error(lockout)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    limiter.record_success(username)
    token = security.create_access_token(username=user.username, role=user.role, settings=settings)
    return Token(access_token=token)


@router.post("/forgot-password", response_model=MessageResponse)
async def forgot_password(
    payload: ForgotPasswordRequest, session: SessionDep
) -> MessageResponse:
    """Flag an account for admin-assisted reset. Never reveals account existence."""
    result = await session.exec(select(User).where(col(User.username) == payload.username))
    user = result.first()
    if user is not None:
        user.reset_requested_at = datetime.now(UTC).replace(tzinfo=None)
        session.add(user)
        await session.commit()
        logger.bind(username=payload.username).info("Password reset requested")
    # Identical response whether or not the username exists (no user enumeration).
    return MessageResponse(
        detail="if the account exists, an administrator has been notified to reset it"
    )


@router.get("/me", response_model=UserRead)
async def read_me(current_user: CurrentUser) -> User:
    return current_user


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    payload: PasswordChange, session: SessionDep, current_user: CurrentUser
) -> None:
    """Change the caller's password and clear the must-change flag."""
    if not security.verify_password(payload.current_password, current_user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="current password is incorrect"
        )
    if payload.new_password == payload.current_password:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="new password must differ from the current password",
        )
    current_user.hashed_password = security.hash_password(payload.new_password)
    current_user.must_change_password = False
    session.add(current_user)
    await session.commit()
