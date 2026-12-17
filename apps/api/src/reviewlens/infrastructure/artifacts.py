from __future__ import annotations

import json
import logging
import os
import re
import shutil
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from reviewlens.config import Settings
from reviewlens.errors import ReviewLensError

logger = logging.getLogger(__name__)

_SAFE_KEY = re.compile(r"^[a-f0-9-]{36}$")


class ArtifactError(ReviewLensError):
    code = "artifact_error"


class ArtifactStore:
    def __init__(self, settings: Settings) -> None:
        self.base = settings.artifact_path.resolve()
        self.base.mkdir(parents=True, exist_ok=True)

    def _path(self, workspace_id: uuid.UUID, run_id: uuid.UUID) -> Path:
        if not _SAFE_KEY.match(str(workspace_id)) or not _SAFE_KEY.match(str(run_id)):
            raise ArtifactError("invalid artifact key")
        directory = self.base / str(workspace_id)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
        return directory / f"{run_id}.json"

    def save(self, workspace_id: uuid.UUID, run_id: uuid.UUID, artifact: dict[str, Any]) -> None:
        path = self._path(workspace_id, run_id)
        resolved = path.resolve()
        if not resolved.is_relative_to(self.base.resolve()):
            raise ArtifactError("artifact path escaped root")
        tmp = path.with_suffix(".json.tmp")
        data = json.dumps(artifact, separators=(",", ":"), sort_keys=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(data)
        finally:
            os.chmod(tmp, 0o600)
        os.replace(tmp, path)

    def load(self, workspace_id: uuid.UUID, run_id: uuid.UUID) -> dict[str, Any] | None:
        path = self._path(workspace_id, run_id)
        if not path.exists():
            return None
        if not path.resolve().is_relative_to(self.base.resolve()):
            raise ArtifactError("artifact path escaped root")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ArtifactError("artifact unreadable") from exc
        if not isinstance(payload, dict):
            raise ArtifactError("artifact malformed")
        return payload

    def exists(self, workspace_id: uuid.UUID, run_id: uuid.UUID) -> bool:
        return self._path(workspace_id, run_id).exists()

    def delete(self, workspace_id: uuid.UUID, run_id: uuid.UUID) -> bool:
        path = self._path(workspace_id, run_id)
        if path.exists() and path.resolve().is_relative_to(self.base.resolve()):
            path.unlink(missing_ok=True)
            return True
        return False

    def count(self) -> int:
        if not self.base.exists():
            return 0
        return sum(1 for path in self.base.glob("*/*.json") if path.is_file())

    def purge_older_than(self, cutoff: datetime | None = None, *, days: int = 30) -> int:
        threshold = cutoff or (datetime.now(UTC) - timedelta(days=days))
        removed = 0
        if not self.base.exists():
            return 0
        for path in self.base.glob("*/*.json"):
            try:
                if not path.resolve().is_relative_to(self.base.resolve()):
                    continue
                modified = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
                if modified < threshold:
                    path.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                continue
        return removed

    def cleanup_workspace(self, workspace_id: uuid.UUID) -> int:
        directory = self.base / str(workspace_id)
        if directory.exists() and directory.resolve().is_relative_to(self.base.resolve()):
            shutil.rmtree(directory, ignore_errors=True)
            return 1
        return 0
