"""Unit tests for the conflict-resolution engine (Master Directive 4).

Proves absolute Admin preemption, the 60s guard band, truncation, deterministic
tie-breaking, and idempotence — all without a database or network.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from src.core.overlap import (
    ResolutionOutcome,
    SchedulingPass,
    resolve_schedule,
)
from src.models.enums import PassPriority

BASE = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def _at(minutes: float) -> datetime:
    return BASE + timedelta(minutes=minutes)


def mk(
    pass_id: int,
    start_min: float,
    end_min: float,
    priority: PassPriority,
    order: int = 0,
) -> SchedulingPass:
    return SchedulingPass(
        id=pass_id, aos=_at(start_min), los=_at(end_min), priority=priority, order=order
    )


def _by_id(passes):
    return {r.id: r for r in passes}


def test_no_conflict_keeps_everything_unchanged():
    passes = [
        mk(1, 0, 10, PassPriority.REGULAR),
        mk(2, 20, 30, PassPriority.ADMIN),  # well clear of #1 + guard
    ]
    result = _by_id(resolve_schedule(passes))
    assert result[1].outcome is ResolutionOutcome.KEPT
    assert result[2].outcome is ResolutionOutcome.KEPT
    assert result[1].aos == _at(0) and result[1].los == _at(10)


def test_admin_fully_covers_regular_preempts_it():
    passes = [
        mk(1, 2, 8, PassPriority.REGULAR),  # entirely inside admin window
        mk(2, 0, 10, PassPriority.ADMIN),
    ]
    result = _by_id(resolve_schedule(passes))
    assert result[2].outcome is ResolutionOutcome.KEPT, "admin must always survive"
    assert result[1].outcome is ResolutionOutcome.PREEMPTED
    assert result[1].aos is None and result[1].los is None


def test_admin_partial_overlap_truncates_regular_with_guard():
    # Admin 12:00-12:10; regular 12:09-12:20 -> regular pushed to admin.los + 60s.
    passes = [
        mk(1, 9, 20, PassPriority.REGULAR),
        mk(2, 0, 10, PassPriority.ADMIN),
    ]
    result = _by_id(resolve_schedule(passes, guard_band_seconds=60))
    assert result[2].outcome is ResolutionOutcome.KEPT
    assert result[1].outcome is ResolutionOutcome.TRUNCATED
    assert result[1].aos == _at(10) + timedelta(seconds=60)
    assert result[1].los == _at(20)


def test_guard_band_enforced_between_equal_priority_passes():
    # Two regulars 30s apart -> second truncated so gap >= 60s guard.
    passes = [
        mk(1, 0, 10, PassPriority.REGULAR, order=1),
        mk(2, 10.5, 20, PassPriority.REGULAR, order=2),
    ]
    result = _by_id(resolve_schedule(passes, guard_band_seconds=60))
    assert result[1].outcome is ResolutionOutcome.KEPT
    assert result[2].outcome is ResolutionOutcome.TRUNCATED
    gap = (result[2].aos - result[1].los).total_seconds()
    assert gap >= 60, f"guard band violated: gap={gap}s"


def test_admin_beats_regular_regardless_of_order_or_earlier_aos():
    # Regular starts earlier but Admin still wins the contested time.
    passes = [
        mk(1, 0, 10, PassPriority.REGULAR),
        mk(2, 5, 15, PassPriority.ADMIN),
    ]
    result = _by_id(resolve_schedule(passes, guard_band_seconds=60))
    assert result[2].outcome is ResolutionOutcome.KEPT
    assert result[2].aos == _at(5) and result[2].los == _at(15)
    # Regular truncated to end >= 60s before admin AOS.
    assert result[1].outcome is ResolutionOutcome.TRUNCATED
    assert result[1].los <= _at(5) - timedelta(seconds=60)


def test_admin_vs_admin_earlier_aos_wins():
    passes = [
        mk(1, 0, 10, PassPriority.ADMIN),
        mk(2, 5, 15, PassPriority.ADMIN),
    ]
    result = _by_id(resolve_schedule(passes, guard_band_seconds=60))
    assert result[1].outcome is ResolutionOutcome.KEPT
    assert result[2].outcome is ResolutionOutcome.TRUNCATED
    assert result[2].aos >= result[1].los + timedelta(seconds=60)


def test_truncated_remnant_below_minimum_is_preempted():
    # Admin 0-10m; regular 10.5-11.2m -> only ~12s free after the 60s guard,
    # which is below the 60s minimum, so the truncated remnant is dropped.
    passes = [
        mk(2, 0, 10, PassPriority.ADMIN),
        mk(1, 10.5, 11.2, PassPriority.REGULAR),
    ]
    result = _by_id(resolve_schedule(passes, guard_band_seconds=60, min_pass_seconds=60))
    assert result[2].outcome is ResolutionOutcome.KEPT
    assert result[1].outcome is ResolutionOutcome.PREEMPTED


def test_short_pass_without_conflict_is_kept():
    # A lone 30s pass (below the 60s minimum) must be KEPT — the minimum only
    # culls truncation remnants, never an un-conflicted booking.
    passes = [mk(1, 0, 0.5, PassPriority.REGULAR)]
    result = _by_id(resolve_schedule(passes, min_pass_seconds=60))
    assert result[1].outcome is ResolutionOutcome.KEPT
    assert result[1].aos == _at(0) and result[1].los == _at(0.5)


def test_result_is_order_independent():
    forward = [
        mk(1, 2, 8, PassPriority.REGULAR),
        mk(2, 0, 10, PassPriority.ADMIN),
        mk(3, 9, 20, PassPriority.REGULAR),
    ]
    reverse = list(reversed(forward))
    assert {r.id: r.outcome for r in resolve_schedule(forward)} == {
        r.id: r.outcome for r in resolve_schedule(reverse)
    }


def test_resolution_is_idempotent():
    passes = [
        mk(1, 2, 8, PassPriority.REGULAR),
        mk(2, 0, 10, PassPriority.ADMIN),
        mk(3, 9, 25, PassPriority.REGULAR),
    ]
    first = resolve_schedule(passes)
    # Feed the *original* windows again (mirrors re-running against requested_*).
    second = resolve_schedule(passes)
    assert [(r.id, r.outcome, r.aos, r.los) for r in first] == [
        (r.id, r.outcome, r.aos, r.los) for r in second
    ]


def test_equal_priority_and_aos_breaks_tie_by_order():
    passes = [
        mk(1, 0, 10, PassPriority.REGULAR, order=5),
        mk(2, 0, 10, PassPriority.REGULAR, order=1),  # lower order wins
    ]
    result = _by_id(resolve_schedule(passes, guard_band_seconds=60))
    assert result[2].outcome is ResolutionOutcome.KEPT
    assert result[1].outcome is ResolutionOutcome.PREEMPTED


def test_output_preserves_input_order():
    passes = [
        mk(3, 20, 30, PassPriority.REGULAR),
        mk(1, 0, 10, PassPriority.ADMIN),
        mk(2, 40, 50, PassPriority.REGULAR),
    ]
    assert [r.id for r in resolve_schedule(passes)] == [3, 1, 2]
