# Phoenyx Music Toolkit

Phoenyx Music Toolkit is a terminal application for importing music files from an Android phone to a Windows music library. It is designed for a simple copy-based workflow: detect a connected device, scan the phone for supported audio files, and copy those files into a local library without deleting or moving the originals on the phone.

The application uses `adb` to talk to the phone, `Textual` to provide the terminal user interface, and `mutagen` to read metadata from imported files. Imported tracks are organized into artist and album folders when metadata is available. When metadata is missing, the app falls back to `Unknown Artist` and `Unknown Album`.

## What It Does

The application provides three main steps:

1. Detect an Android device that is available through `adb`
2. Scan one or more storage roots on the phone for supported audio files
3. Copy the scanned files into a local destination folder on the PC

During import, the application:

- keeps the original files on the phone unchanged
- hashes imported files to detect duplicates
- skips files that have already been imported
- writes an index database in the destination folder
- creates a playlist file for the tracks copied during the current run

Supported file types:

- `.aac`
- `.flac`
- `.m4a`
- `.mp3`
- `.ogg`
- `.opus`
- `.wav`
- `.wma`

## How It Works

The scan step runs `adb shell find` against the selected phone storage roots and filters the results to supported audio extensions. The default root is `/sdcard`, which is expanded internally to common Android shared-storage paths so the scan works more reliably across devices.

The copy step pulls files from the phone into a temporary staging folder under the destination directory. Each file is hashed, compared against the local import index, and either skipped as a duplicate or moved into the library structure. The destination path is built from the file metadata when available.

The import index is stored as `.phoenyx-index.sqlite3` in the destination folder. Temporary files are stored in `.phoenyx-staging` during the run and are removed afterward. The playlist written for the current run is named `Phoenyx Imports.m3u8`.

## Requirements

- Windows
- Python 3.12 to Latest Version
- `adb` installed and available on `PATH`
- An Android device with USB debugging enabled

The app can still open, but device detection and scanning will not work until `adb` is installed and the phone is authorized.

## Installation

If you are using `uv`:

```bash
uv sync
```

## Running the Application

You can start the app with either of the following:

```bash
uv run python main.py
```

or, after installation:

```bash
phoenyxmusictoolkit
```

## Notes

Scan roots can be entered as a semicolon-separated list. For example:

```text
/sdcard
```

or:

```text
/sdcard;/storage/1234-5678/Music
```

The destination folder defaults to a directory under the current user's Music folder. You can type the path directly or use the folder picker.

If one file fails during import, the run continues and the failure is reported in the activity log instead of aborting the entire batch.
