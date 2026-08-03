"""Server-side storage for worker-uploaded SatDump capture artifacts.

The worker (hardware tier) uploads finished capture files over HTTP after a pass;
this module persists them per-pass on the server's filesystem and lists/locates
them for download. It performs NO hardware or orbital work (rules.md §1) — it is
pure, path-safe file management.

Layout: ``{artifact_dir}/{pass_id}/<filename>``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from loguru import logger

# Conservative allow-list for stored names; blocks path traversal / separators.
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]")


class ArtifactError(ValueError):
    """A rejected artifact request (unsafe name, missing file, etc.)."""


@dataclass(frozen=True)
class ArtifactMeta:
    """Filesystem metadata for one stored artifact (maps to schemas.ArtifactInfo)."""

    name: str
    size_bytes: int
    modified_at: datetime


def sanitize_filename(name: str) -> str:
    """Reduce an uploaded filename to a safe basename (no dirs, no traversal)."""
    base = Path(name).name  # strip any directory components
    cleaned = _SAFE_NAME.sub("_", base).lstrip(".")
    if not cleaned:
        raise ArtifactError("invalid artifact filename")
    return cleaned


def _pass_dir(artifact_dir: Path, pass_id: int) -> Path:
    return artifact_dir / str(pass_id)


def store_artifact(artifact_dir: Path, pass_id: int, filename: str, data: bytes) -> Path:
    """Persist one artifact for ``pass_id`` and return its path."""
    safe = sanitize_filename(filename)
    target_dir = _pass_dir(artifact_dir, pass_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    destination = target_dir / safe
    destination.write_bytes(data)
    logger.bind(pass_id=pass_id, artifact=safe, size=len(data)).info("Stored pass artifact")
    return destination


def list_artifacts(artifact_dir: Path, pass_id: int) -> list[ArtifactMeta]:
    """Return metadata for every artifact stored for ``pass_id`` (sorted by name)."""
    target_dir = _pass_dir(artifact_dir, pass_id)
    if not target_dir.is_dir():
        return []
    items: list[ArtifactMeta] = []
    for entry in sorted(target_dir.iterdir()):
        if not entry.is_file():
            continue
        stat = entry.stat()
        items.append(
            ArtifactMeta(
                name=entry.name,
                size_bytes=stat.st_size,
                modified_at=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
            )
        )
    return items


def resolve_artifact(artifact_dir: Path, pass_id: int, filename: str) -> Path:
    """Return the on-disk path for a single artifact, or raise ``ArtifactError``.

    Re-sanitises the requested name and confirms the resolved path stays inside
    the pass directory (defence-in-depth against traversal).
    """
    safe = sanitize_filename(filename)
    target_dir = _pass_dir(artifact_dir, pass_id).resolve()
    candidate = (target_dir / safe).resolve()
    if target_dir not in candidate.parents or not candidate.is_file():
        raise ArtifactError("artifact not found")
    return candidate
