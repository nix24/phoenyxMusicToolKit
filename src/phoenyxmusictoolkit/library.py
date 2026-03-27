from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path
from typing import Callable, Iterable

import xxhash
from mutagen import File as MutagenFile

from .adb import pull_file
from .models import CopyResult, TrackCandidate


INVALID_WINDOWS_CHARS = '<>:"/\\|?*'
INDEX_DB_NAME = ".phoenyx-index.sqlite3"
STAGING_DIR_NAME = ".phoenyx-staging"


def default_destination_root() -> Path:
    return Path.home() / "Music" / "Imports"


def ensure_index(destination_root: Path) -> sqlite3.Connection:
    destination_root.mkdir(parents=True, exist_ok=True)
    db_path = destination_root / INDEX_DB_NAME
    connection = sqlite3.connect(db_path)
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS imports (
            path TEXT PRIMARY KEY,
            size_bytes INTEGER NOT NULL,
            content_hash TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_imports_hash_size
        ON imports (content_hash, size_bytes)
        """
    )
    connection.commit()
    return connection


def copy_tracks_from_device(
    device_serial: str,
    tracks: Iterable[TrackCandidate],
    destination_root: Path,
    log: Callable[[str], None] | None = None,
) -> tuple[list[CopyResult], list[Path]]:
    destination_root.mkdir(parents=True, exist_ok=True)
    staging_dir = destination_root / STAGING_DIR_NAME
    staging_dir.mkdir(parents=True, exist_ok=True)

    copied_paths: list[Path] = []
    results: list[CopyResult] = []

    connection = ensure_index(destination_root)
    try:
        for index, track in enumerate(tracks, start=1):
            temp_name = f"{index:05d}_{sanitize_component(track.filename)}"
            temp_path = staging_dir / temp_name
            try:
                if temp_path.exists():
                    temp_path.unlink()

                if log:
                    log(f"Pulling {track.remote_path}")
                pull_file(device_serial, track.remote_path, str(temp_path))

                size_bytes = temp_path.stat().st_size
                content_hash = hash_file(temp_path)

                duplicate_path = find_existing_by_hash(connection, size_bytes, content_hash)
                if duplicate_path is not None:
                    if log:
                        log(f"Skipping duplicate: {duplicate_path}")
                    temp_path.unlink(missing_ok=True)
                    results.append(
                        CopyResult(
                            remote_path=track.remote_path,
                            final_path=duplicate_path,
                            status="skipped",
                            detail="Already imported",
                        )
                    )
                    continue

                relative_path = build_relative_library_path(temp_path, track.filename)
                final_path = ensure_unique_destination(destination_root / relative_path, content_hash)
                final_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(temp_path), str(final_path))
                record_import(connection, final_path, size_bytes, content_hash)
                copied_paths.append(final_path)
                results.append(
                    CopyResult(
                        remote_path=track.remote_path,
                        final_path=final_path,
                        status="copied",
                        detail="Copied successfully",
                    )
                )
                if log:
                    log(f"Copied to {final_path}")
            except Exception as exc:
                temp_path.unlink(missing_ok=True)
                if log:
                    log(f"Failed to copy {track.remote_path}: {exc}")
                results.append(
                    CopyResult(
                        remote_path=track.remote_path,
                        final_path=None,
                        status="failed",
                        detail=str(exc),
                    )
                )
    finally:
        connection.close()
        shutil.rmtree(staging_dir, ignore_errors=True)

    playlist_path = write_playlist(destination_root, copied_paths)
    if log and playlist_path is not None:
        log(f"Playlist written: {playlist_path}")
    return results, copied_paths


def write_playlist(destination_root: Path, tracks: list[Path]) -> Path | None:
    if not tracks:
        return None

    playlist_path = destination_root / "Phoenyx Imports.m3u8"
    ordered_tracks = sorted(tracks, key=lambda path: path.as_posix().lower())
    with playlist_path.open("w", encoding="utf-8") as handle:
        handle.write("#EXTM3U\n")
        for track_path in ordered_tracks:
            metadata = read_metadata(track_path, fallback_name=track_path.stem)
            title_line = f"{metadata['artist']} - {metadata['title']}".strip(" -")
            duration = metadata["duration"]
            handle.write(f"#EXTINF:{duration},{title_line}\n")
            handle.write(f"{track_path.relative_to(destination_root).as_posix()}\n")
    return playlist_path


def sanitize_component(value: str) -> str:
    cleaned = "".join("_" if char in INVALID_WINDOWS_CHARS else char for char in value)
    cleaned = cleaned.strip().rstrip(".")
    cleaned = cleaned or "Unknown"
    if cleaned.upper() in RESERVED_WINDOWS_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned[:120]


def build_relative_library_path(file_path: Path, fallback_filename: str) -> Path:
    metadata = read_metadata(file_path, fallback_name=Path(fallback_filename).stem)
    extension = file_path.suffix.lower() or Path(fallback_filename).suffix.lower()
    artist = sanitize_component(metadata["artist"])
    album = sanitize_component(metadata["album"])
    track_number = metadata["track_number"]
    title = sanitize_component(metadata["title"])

    if track_number:
        filename = f"{track_number:02d} - {title}{extension}"
    else:
        filename = f"{title}{extension}"

    return Path(artist) / album / filename


def read_metadata(file_path: Path, fallback_name: str) -> dict[str, int | str]:
    audio = MutagenFile(file_path, easy=True)
    artist = fallback_name
    album = "Unknown Album"
    title = fallback_name
    track_number = 0
    duration = -1

    if audio is not None:
        tags = audio.tags or {}
        artist = first_value(tags.get("artist")) or "Unknown Artist"
        album = first_value(tags.get("album")) or "Unknown Album"
        title = first_value(tags.get("title")) or fallback_name
        track_number = parse_track_number(first_value(tags.get("tracknumber")))
        if getattr(audio, "info", None) is not None and getattr(audio.info, "length", None):
            duration = int(audio.info.length)
    else:
        artist = "Unknown Artist"

    return {
        "artist": artist,
        "album": album,
        "title": title,
        "track_number": track_number,
        "duration": duration,
    }


def first_value(values: object) -> str | None:
    if isinstance(values, list) and values:
        return str(values[0])
    if isinstance(values, str):
        return values
    return None


def parse_track_number(raw_value: str | None) -> int:
    if not raw_value:
        return 0
    token = raw_value.split("/", 1)[0].strip()
    try:
        return max(0, int(token))
    except ValueError:
        return 0


def hash_file(file_path: Path) -> str:
    digest = xxhash.xxh64()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_existing_by_hash(
    connection: sqlite3.Connection, size_bytes: int, content_hash: str
) -> Path | None:
    rows = connection.execute(
        """
        SELECT path
        FROM imports
        WHERE size_bytes = ? AND content_hash = ?
        """,
        (size_bytes, content_hash),
    ).fetchall()
    for (path_str,) in rows:
        path = Path(path_str)
        if path.exists():
            return path
    return None


def record_import(
    connection: sqlite3.Connection, final_path: Path, size_bytes: int, content_hash: str
) -> None:
    connection.execute(
        """
        INSERT OR REPLACE INTO imports (path, size_bytes, content_hash)
        VALUES (?, ?, ?)
        """,
        (str(final_path), size_bytes, content_hash),
    )
    connection.commit()


def ensure_unique_destination(target_path: Path, incoming_hash: str) -> Path:
    if not target_path.exists():
        return target_path

    existing_hash = hash_file(target_path)
    if existing_hash == incoming_hash:
        return target_path

    stem = target_path.stem
    suffix = target_path.suffix
    counter = 2
    while True:
        candidate = target_path.with_name(f"{stem} (phone-copy-{counter}){suffix}")
        if not candidate.exists():
            return candidate
        counter += 1


RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    "COM1",
    "COM2",
    "COM3",
    "COM4",
    "COM5",
    "COM6",
    "COM7",
    "COM8",
    "COM9",
    "LPT1",
    "LPT2",
    "LPT3",
    "LPT4",
    "LPT5",
    "LPT6",
    "LPT7",
    "LPT8",
    "LPT9",
}
