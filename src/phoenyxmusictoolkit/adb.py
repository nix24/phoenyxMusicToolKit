from __future__ import annotations

import subprocess
from typing import Callable

from .models import DeviceInfo, SUPPORTED_EXTENSIONS, TrackCandidate


AdbLog = Callable[[str], None] | None
TrackSink = Callable[[TrackCandidate], None] | None


class AdbError(RuntimeError):
    pass


def adb_available() -> bool:
    try:
        completed = subprocess.run(
            ["adb", "version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=10,
        )
    except OSError:
        return False
    return completed.returncode == 0


def list_devices() -> list[DeviceInfo]:
    completed = subprocess.run(
        ["adb", "devices", "-l"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=15,
    )
    if completed.returncode != 0:
        raise AdbError(_clean_error(completed.stderr) or "Failed to list adb devices.")

    devices: list[DeviceInfo] = []
    for raw_line in completed.stdout.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices attached"):
            continue

        parts = line.split()
        if len(parts) < 2:
            continue

        serial = parts[0]
        state = parts[1]
        model: str | None = None
        for part in parts[2:]:
            if part.startswith("model:"):
                model = part.split(":", 1)[1].replace("_", " ")
                break
        devices.append(DeviceInfo(serial=serial, state=state, model=model))

    return devices


def scan_remote_tracks(
    device_serial: str,
    roots: list[str],
    log: AdbLog = None,
    on_track: TrackSink = None,
) -> list[TrackCandidate]:
    tracks: list[TrackCandidate] = []
    seen_paths: set[str] = set()

    for root in roots:
        expanded_roots = _expand_scan_roots(root)
        if not expanded_roots:
            continue

        for normalized_root in expanded_roots:
            if log:
                log(f"Scanning {normalized_root}")

            completed = subprocess.run(
                [
                    "adb",
                    "-s",
                    device_serial,
                    "shell",
                    "find",
                    normalized_root,
                    "-type",
                    "f",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=120,
            )
            stderr = _clean_error(completed.stderr)
            if completed.returncode != 0 and "No such file or directory" in stderr:
                if log:
                    log(f"Skipping missing root {normalized_root}")
                continue
            if completed.returncode != 0:
                raise AdbError(
                    stderr or f"Scan failed for root {normalized_root}."
                )

            for raw_path in completed.stdout.splitlines():
                remote_path = raw_path.strip()
                if not remote_path or remote_path in seen_paths:
                    continue

                lower_remote_path = remote_path.lower()
                if not any(lower_remote_path.endswith(ext) for ext in SUPPORTED_EXTENSIONS):
                    continue

                filename = remote_path.rsplit("/", 1)[-1]
                candidate = TrackCandidate(
                    remote_path=remote_path,
                    filename=filename,
                    planned_relative_path=f"Unknown Artist/Unknown Album/{filename}",
                )
                seen_paths.add(remote_path)
                tracks.append(candidate)
                if on_track:
                    on_track(candidate)

    return tracks


def _expand_scan_roots(root: str) -> list[str]:
    normalized_root = root.strip()
    if not normalized_root:
        return []

    canonical_root = normalized_root.rstrip("/") or "/"
    if canonical_root in {"/sdcard", "/storage/self/primary", "/storage/emulated/0"}:
        return ["/sdcard", "/storage/self/primary", "/storage/emulated/0"]

    return [normalized_root]


def pull_file(device_serial: str, remote_path: str, local_path: str) -> None:
    completed = subprocess.run(
        ["adb", "-s", device_serial, "pull", remote_path, local_path],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=300,
    )
    if completed.returncode != 0:
        raise AdbError(
            _clean_error(completed.stderr) or f"Failed to pull {remote_path}."
        )


def _clean_error(stderr: str) -> str:
    return "\n".join(line.strip() for line in stderr.splitlines() if line.strip())
