from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


SUPPORTED_EXTENSIONS = {
    ".aac",
    ".flac",
    ".m4a",
    ".mp3",
    ".ogg",
    ".opus",
    ".wav",
    ".wma",
}


@dataclass(slots=True)
class DeviceInfo:
    serial: str
    state: str
    model: str | None = None

    @property
    def label(self) -> str:
        if self.model:
            return f"{self.serial} ({self.model})"
        return self.serial


@dataclass(slots=True)
class TrackCandidate:
    remote_path: str
    filename: str
    planned_relative_path: str


@dataclass(slots=True)
class CopyResult:
    remote_path: str
    final_path: Path | None
    status: str
    detail: str
