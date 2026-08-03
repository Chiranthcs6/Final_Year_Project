"""Conflict-resolution engine (refactor of legacy ``detect_overlap.py``).

Pure, dependency-light, and independently unit-testable (Phase 4
``test_overlap.py``). It knows nothing about the database or Skyfield — callers
map DB rows to :class:`SchedulingPass` and apply the :class:`ResolvedPass`
results back.

Rules enforced (rules.md §3, §4 / skills.md §1):
  * **Absolute Admin preemption** — an Admin pass always wins contested time; a
    conflicting REGULAR pass is silently truncated, or dropped (PREEMPTED) if no
    usable window remains.
  * **60-second hardware guard band** — consecutive kept passes are separated by
    at least ``guard_band_seconds`` so the rotor can reset.

Tie-breaking (highest priority first): ``priority`` rank, then earlier AOS, then
lower ``order`` (creation order / id).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from ..models.enums import PassPriority

Interval = tuple[datetime, datetime]


class ResolutionOutcome(StrEnum):
    KEPT = "KEPT"  # unchanged
    TRUNCATED = "TRUNCATED"  # window shortened to avoid a higher-priority pass
    PREEMPTED = "PREEMPTED"  # dropped entirely (no usable window remained)


@dataclass(frozen=True)
class SchedulingPass:
    """Minimal view of a pass fed into the resolver."""

    id: int
    aos: datetime
    los: datetime
    priority: PassPriority
    order: int = 0  # tie-break among equal (priority, aos); lower wins


@dataclass(frozen=True)
class ResolvedPass:
    """Result for one input pass."""

    id: int
    outcome: ResolutionOutcome
    aos: datetime | None  # effective window (None when PREEMPTED)
    los: datetime | None
    reason: str


def _largest_free_subinterval(
    start: datetime, end: datetime, blocked: list[Interval]
) -> Interval | None:
    """Return the largest contiguous sub-window of ``[start, end]`` not covered
    by any blocked interval, or ``None`` if fully covered."""
    if end <= start:
        return None

    # Clamp blocked spans to the window and drop those that don't intersect.
    clamped = sorted(
        (max(b0, start), min(b1, end)) for b0, b1 in blocked if b1 > start and b0 < end
    )
    # Merge overlapping/adjacent blocked spans.
    merged: list[Interval] = []
    for span in clamped:
        if merged and span[0] <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], span[1]))
        else:
            merged.append(span)

    best: Interval | None = None
    cursor = start
    for span_start, span_end in merged:
        if span_start > cursor:
            gap = (cursor, span_start)
            if best is None or (gap[1] - gap[0]) > (best[1] - best[0]):
                best = gap
        cursor = max(cursor, span_end)
    if cursor < end:
        gap = (cursor, end)
        if best is None or (gap[1] - gap[0]) > (best[1] - best[0]):
            best = gap
    return best


def resolve_schedule(
    passes: list[SchedulingPass],
    *,
    guard_band_seconds: int = 60,
    min_pass_seconds: int = 60,
) -> list[ResolvedPass]:
    """Resolve overlaps + guard bands. Returns one result per input pass.

    Deterministic: independent of input ordering.
    """
    guard = timedelta(seconds=guard_band_seconds)
    min_duration = timedelta(seconds=min_pass_seconds)

    # Highest priority first, then earliest AOS, then creation order, then id.
    ordered = sorted(passes, key=lambda p: (p.priority.rank, p.aos, p.order, p.id))

    committed: list[Interval] = []
    results: list[ResolvedPass] = []

    def _preempted(pass_id: int) -> ResolvedPass:
        return ResolvedPass(
            id=pass_id,
            outcome=ResolutionOutcome.PREEMPTED,
            aos=None,
            los=None,
            reason=(
                "no usable window remained after higher-priority passes "
                "and guard bands were applied"
            ),
        )

    for candidate in ordered:
        # Each committed pass reserves guard on BOTH sides so a placed candidate
        # keeps >= guard distance from its neighbours.
        blocked = [(c0 - guard, c1 + guard) for c0, c1 in committed]
        free = _largest_free_subinterval(candidate.aos, candidate.los, blocked)

        # Fully overlapped by higher/equal-priority passes -> dropped.
        if free is None:
            results.append(_preempted(candidate.id))
            continue

        # Un-conflicted pass is kept as-is, even if shorter than min_pass_seconds
        # (the minimum only culls truncation *remnants*, not whole short passes).
        if free == (candidate.aos, candidate.los):
            committed.append(free)
            results.append(
                ResolvedPass(candidate.id, ResolutionOutcome.KEPT, free[0], free[1], "kept")
            )
            continue

        # Truncated: keep only if the surviving window is still usable.
        if (free[1] - free[0]) < min_duration:
            results.append(_preempted(candidate.id))
            continue
        committed.append(free)
        results.append(
            ResolvedPass(
                id=candidate.id,
                outcome=ResolutionOutcome.TRUNCATED,
                aos=free[0],
                los=free[1],
                reason="truncated to respect a higher-priority pass and/or guard band",
            )
        )

    # Preserve the caller's input order in the returned list.
    by_id = {r.id: r for r in results}
    return [by_id[p.id] for p in passes]
