"""User management router (Admin-only account provisioning).

Every mutating action is RBAC-gated (``AdminUser``) and recorded as a SystemLog
audit row (rules.md §3, §5). Plaintext credentials issued here are written only
to the permission-restricted admin login file — never logged, never returned.
"""

from __future__ import annotations

from collections.abc import Sequence

from fastapi import APIRouter, HTTPException, status
from sqlmodel import col, func, select

from .. import security
from ..core.scheduling import record_system_log
from ..models import User
from ..models.enums import LogLevel, UserRole
from ..schemas import MessageResponse, UserCreate, UserRead
from .deps import AdminUser, SessionDep, SettingsDep

router = APIRouter(prefix="/api/users", tags=["users"])


@router.post("", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: UserCreate, session: SessionDep, admin: AdminUser, settings: SettingsDep
) -> User:
    existing = (
        await session.exec(select(User).where(col(User.username) == payload.username))
    ).first()
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="username already exists")

    user = User(
        username=payload.username,
        hashed_password=security.hash_password(payload.password),
        role=payload.role,
    )
    session.add(user)
    await session.flush()  # assign id before we record the credential / audit log

    security.append_credential_record(
        settings.admin_login_file,
        user_id=user.id,
        username=user.username,
        role=user.role.value,
        password=payload.password,
    )
    await record_system_log(
        session,
        level=LogLevel.INFO,
        category="USER_ADMIN",
        message=f"User '{user.username}' created (role={user.role.value})",
        meta={"action": "create_user", "target_user_id": user.id, "target_username": user.username},
        actor_id=admin.id,
    )
    await session.commit()
    await session.refresh(user)
    return user


@router.get("", response_model=list[UserRead])
async def list_users(session: SessionDep, _admin: AdminUser) -> Sequence[User]:
    return (await session.exec(select(User).order_by(col(User.id)))).all()


async def _get_user_or_404(session: SessionDep, user_id: int) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="user not found")
    return user


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(user_id: int, session: SessionDep, admin: AdminUser) -> None:
    """Delete an account. Blocks self-deletion and removing the last active Admin."""
    user = await _get_user_or_404(session, user_id)
    if user.id == admin.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="admins cannot delete themselves"
        )
    if user.role is UserRole.ADMIN and user.is_active:
        active_admins = (
            await session.exec(
                select(func.count())
                .select_from(User)
                .where(col(User.role) == UserRole.ADMIN, col(User.is_active).is_(True))
            )
        ).one()
        if active_admins <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="cannot delete the last active admin",
            )

    await record_system_log(
        session,
        level=LogLevel.WARNING,
        category="USER_ADMIN",
        message=f"User '{user.username}' deleted",
        meta={"action": "delete_user", "target_user_id": user.id, "target_username": user.username},
        actor_id=admin.id,
    )
    await session.delete(user)
    await session.commit()


@router.post("/{user_id}/reset-password", response_model=MessageResponse)
async def reset_password(
    user_id: int, session: SessionDep, admin: AdminUser, settings: SettingsDep
) -> MessageResponse:
    """Admin issues a new random password for a user (written to the login file).

    The new plaintext is recorded ONLY in the permission-restricted admin login
    file (never in the response or logs). The user is forced to change it on next
    login, and any pending self-reset flag is cleared.
    """
    user = await _get_user_or_404(session, user_id)
    new_password = security.generate_password()
    user.hashed_password = security.hash_password(new_password)
    user.must_change_password = True
    user.reset_requested_at = None
    session.add(user)

    security.append_credential_record(
        settings.admin_login_file,
        user_id=user.id,
        username=user.username,
        role=user.role.value,
        password=new_password,
    )
    await record_system_log(
        session,
        level=LogLevel.WARNING,
        category="USER_ADMIN",
        message=f"Password reset for user '{user.username}'",
        meta={
            "action": "reset_password",
            "target_user_id": user.id,
            "target_username": user.username,
        },
        actor_id=admin.id,
    )
    await session.commit()
    return MessageResponse(
        detail=(
            f"password reset for '{user.username}'; "
            "new credentials written to the admin login file"
        )
    )
