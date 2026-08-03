"""Domain enums shared across models, schemas, and core logic."""

from __future__ import annotations

from enum import StrEnum


class UserRole(StrEnum):
    """RBAC roles (rules.md §3, skills.md §1)."""

    ADMIN = "ADMIN"  # Owner: schedules directly, absolute priority
    REGULAR = "REGULAR"  # Requests passes; bookings need Admin approval


class PassPriority(StrEnum):
    """Scheduling priority used by the conflict resolver.

    Derived from the *creator's* role at booking time so the overlap algorithm
    stays role-agnostic and independently testable.
    """

    ADMIN = "ADMIN"  # absolute priority — preempts REGULAR (rules.md §3)
    REGULAR = "REGULAR"

    @property
    def rank(self) -> int:
        """Lower rank == higher priority (wins contested hardware time)."""
        return 0 if self is PassPriority.ADMIN else 1


class PassStatus(StrEnum):
    """Lifecycle of a satellite pass booking."""

    PENDING_APPROVAL = "PENDING_APPROVAL"  # default for REGULAR users (rules.md §3)
    APPROVED = "APPROVED"  # only APPROVED passes are synced to the worker
    REJECTED = "REJECTED"  # Admin declined the request
    PREEMPTED = "PREEMPTED"  # dropped by a higher-priority (Admin) pass
    COMPLETED = "COMPLETED"  # worker reported successful execution
    FAILED = "FAILED"  # worker reported an execution failure

    @property
    def is_terminal(self) -> bool:
        return self in {PassStatus.REJECTED, PassStatus.COMPLETED, PassStatus.FAILED}


class LogLevel(StrEnum):
    """Severity for persisted SystemLog rows (mirrors loguru levels)."""

    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"
