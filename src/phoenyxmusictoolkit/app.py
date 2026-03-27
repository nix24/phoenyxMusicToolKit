from __future__ import annotations

from pathlib import Path
import tkinter as tk
from tkinter import filedialog

from textual import events, on, work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Log, Static

from .adb import AdbError, adb_available, list_devices, scan_remote_tracks
from .library import copy_tracks_from_device, default_destination_root
from .models import CopyResult, DeviceInfo, TrackCandidate


class PhoenyxMusicToolkitApp(App[None]):
    CSS_PATH = "app.tcss"
    ESCAPE_TO_MINIMIZE = True

    BINDINGS = [
        ("d", "detect_devices", "Detect"),
        ("s", "scan", "Scan"),
        ("c", "copy", "Copy"),
        ("b", "browse_destination", "Browse"),
        ("l", "toggle_log", "Toggle Log"),
        ("escape", "leave_maximized", "Back"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.adb_ready = False
        self.devices: list[DeviceInfo] = []
        self.scan_results: list[TrackCandidate] = []
        self.copy_results: list[CopyResult] = []
        self.log_visible = True

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(id="page"):
            with Vertical(id="hero", classes="panel"):
                yield Static("Phoenyx Music Toolkit", id="hero_title")
                yield Static(
                    "Easy Steps: 1. Detect your phone, 2. Scan the storage roots you want, 3. Copy to PC.",
                    id="hero_subtitle",
                )
                yield Static(
                    "Use /sdcard to scan the phone's shared storage, or enter multiple roots separated by semicolons.",
                    id="hero_workflow",
                )

            with Horizontal(id="action_strip"):
                yield Button("1 Detect Device", id="detect", variant="primary")
                yield Button("2 Scan Phone", id="scan", variant="warning")
                yield Button("3 Copy to PC", id="copy", variant="success")
                yield Button("Hide Log", id="toggle_log")

            yield Static(id="status")

            with Horizontal(id="content_area"):
                with Vertical(id="main_column"):
                    with Horizontal(id="workspace"):
                        with Vertical(id="connection_panel", classes="panel"):
                            yield Static("Connection", classes="panel_title")
                            with Horizontal(classes="field_row"):
                                yield Label("Device Serial", classes="field_label")
                                yield Input(
                                    placeholder="Click Detect Device or paste adb serial",
                                    id="device_serial",
                                )
                            with Horizontal(classes="field_row"):
                                yield Label("Scan Roots", classes="field_label")
                                yield Input(
                                    value="/sdcard",
                                    placeholder="Use /sdcard for the whole shared phone storage; separate extra roots with ;",
                                    id="scan_roots",
                                )
                            with Horizontal(classes="field_row"):
                                yield Label("Destination", classes="field_label")
                                with Horizontal(id="destination_picker"):
                                    yield Input(
                                        value=str(default_destination_root()),
                                        id="destination_root",
                                    )
                                    yield Button("Browse...", id="browse_destination")

                        with Vertical(id="next_panel", classes="panel"):
                            yield Static("What happens next", classes="panel_title")
                            yield Static(id="next_step")
                            yield Static(id="device_summary")

                    with Vertical(id="results_panel", classes="panel"):
                        yield Static("Found files", classes="panel_title")
                        yield DataTable(id="tracks")

                with Vertical(id="log_panel", classes="panel"):
                    yield Static("Activity", classes="panel_title")
                    yield Static(
                        "Live scan and copy events appear here. Press L to hide or show the panel.",
                        id="log_hint",
                    )
                    yield Log(id="log", highlight=True)
        yield Footer()

    def on_mount(self) -> None:
        self.adb_ready = adb_available()

        table = self.query_one("#tracks", DataTable)
        table.add_columns("Remote Path", "Planned Destination")
        table.ALLOW_MAXIMIZE = False
        self.query_one("#log", Log).ALLOW_MAXIMIZE = False
        self._sync_log_panel()
        self._sync_responsive_layout(self.size.width)

        if self.adb_ready:
            self._log("adb is available.")
            self.detect_devices()
        else:
            self._log("adb is not available on PATH.")
            self._set_status("ADB is not available. Connect the phone and install adb.")
            self._refresh_guidance()
            self._sync_action_states()

    def action_detect_devices(self) -> None:
        self.detect_devices()

    def action_scan(self) -> None:
        self.scan_phone()

    def action_copy(self) -> None:
        self.copy_files()

    def action_browse_destination(self) -> None:
        self.browse_destination()

    def action_toggle_log(self) -> None:
        self.toggle_log()

    def action_leave_maximized(self) -> None:
        if self.screen.maximized is not None:
            self.screen.minimize()

    @on(Button.Pressed, "#detect")
    def handle_detect(self) -> None:
        self.detect_devices()

    @on(Button.Pressed, "#scan")
    def handle_scan(self) -> None:
        self.scan_phone()

    @on(Button.Pressed, "#copy")
    def handle_copy(self) -> None:
        self.copy_files()

    @on(Button.Pressed, "#browse_destination")
    def handle_browse_destination(self) -> None:
        self.browse_destination()

    @on(Button.Pressed, "#toggle_log")
    def handle_toggle_log(self) -> None:
        self.toggle_log()

    @on(Input.Changed, "#device_serial")
    def handle_device_serial_change(self) -> None:
        self._sync_action_states()
        self._refresh_guidance()

    @on(Input.Changed, "#destination_root")
    def handle_destination_change(self) -> None:
        self._refresh_guidance()

    def on_resize(self, event: events.Resize) -> None:
        self._sync_responsive_layout(event.size.width)

    def browse_destination(self) -> None:
        current_value = self.query_one("#destination_root", Input).value.strip()
        initial_path = Path(current_value).expanduser() if current_value else default_destination_root()
        self._set_status("Waiting for destination folder selection...")
        self.pick_destination_worker(initial_path)

    def detect_devices(self) -> None:
        self._set_status("Detecting devices...")
        self._sync_action_states()
        self.detect_devices_worker()

    def toggle_log(self) -> None:
        self.log_visible = not self.log_visible
        self._sync_log_panel()
        self._set_status("Activity log shown." if self.log_visible else "Activity log hidden. Press L to show it again.")

    def scan_phone(self) -> None:
        serial = self.query_one("#device_serial", Input).value.strip()
        if not serial:
            self._log("No device serial selected.")
            self._set_status("Set a device serial before scanning.")
            self._refresh_guidance()
            return

        roots = self._roots_from_input()
        if not roots:
            self._set_status("Set at least one scan root.")
            return

        self.scan_results.clear()
        table = self.query_one("#tracks", DataTable)
        table.clear(columns=False)
        self._set_status("Scanning device...")
        self._sync_action_states()
        self.scan_phone_worker(serial, roots)

    def copy_files(self) -> None:
        serial = self.query_one("#device_serial", Input).value.strip()
        if not serial:
            self._set_status("Set a device serial before copying.")
            return
        if not self.scan_results:
            self._set_status("Scan for files before copying.")
            return

        destination_text = self.query_one("#destination_root", Input).value.strip()
        destination_root = Path(destination_text).expanduser()
        self._set_status("Copying files...")
        self._sync_action_states()
        self.copy_files_worker(serial, destination_root)

    @work(thread=True, exclusive=True, group="devices")
    def detect_devices_worker(self) -> None:
        try:
            devices = list_devices()
        except Exception as exc:
            self.call_from_thread(self._log, f"Device detection failed: {exc}")
            self.call_from_thread(self._set_status, "Device detection failed.")
            self.call_from_thread(self._refresh_guidance)
            self.call_from_thread(self._sync_action_states)
            return

        self.devices = devices
        if not devices:
            self.call_from_thread(self._log, "No adb devices detected.")
            self.call_from_thread(self._set_status, "No devices detected.")
            self.call_from_thread(self._refresh_guidance)
            self.call_from_thread(self._sync_action_states)
            return

        self.call_from_thread(self._set_device_serial, devices[0].serial)
        labels = ", ".join(device.label for device in devices)
        self.call_from_thread(self._log, f"Detected: {labels}")
        self.call_from_thread(self._set_status, f"Detected {len(devices)} device(s).")
        self.call_from_thread(self._refresh_guidance)
        self.call_from_thread(self._sync_action_states)

    @work(thread=True, exclusive=True, group="picker")
    def pick_destination_worker(self, initial_path: Path) -> None:
        try:
            selected_path = choose_directory(initial_path)
        except Exception as exc:
            self.call_from_thread(self._log, f"Destination picker failed: {exc}")
            self.call_from_thread(self._set_status, "Could not open the destination picker.")
            return

        if selected_path is None:
            self.call_from_thread(self._set_status, "Destination selection canceled.")
            return

        self.call_from_thread(self._set_destination_root, str(selected_path))
        self.call_from_thread(self._log, f"Destination selected: {selected_path}")
        self.call_from_thread(self._set_status, f"Destination ready: {selected_path}")
        self.call_from_thread(self._refresh_guidance)

    @work(thread=True, exclusive=True, group="scan")
    def scan_phone_worker(self, serial: str, roots: list[str]) -> None:
        try:
            tracks = scan_remote_tracks(
                serial,
                roots,
                log=lambda message: self.call_from_thread(self._log, message),
                on_track=lambda track: self.call_from_thread(self._append_track, track),
            )
        except AdbError as exc:
            self.call_from_thread(self._log, f"Scan failed: {exc}")
            self.call_from_thread(self._set_status, "Scan failed.")
            self.call_from_thread(self._refresh_guidance)
            self.call_from_thread(self._sync_action_states)
            return

        self.scan_results = tracks
        self.call_from_thread(self._set_status, f"Scan complete. Found {len(tracks)} file(s).")
        self.call_from_thread(self._log, f"Scan complete. Found {len(tracks)} supported audio files.")
        self.call_from_thread(self._refresh_guidance)
        self.call_from_thread(self._sync_action_states)

    @work(thread=True, exclusive=True, group="copy")
    def copy_files_worker(self, serial: str, destination_root: Path) -> None:
        try:
            results, copied_paths = copy_tracks_from_device(
                serial,
                self.scan_results,
                destination_root,
                log=lambda message: self.call_from_thread(self._log, message),
            )
        except Exception as exc:
            self.call_from_thread(self._log, f"Copy failed: {exc}")
            self.call_from_thread(self._set_status, "Copy failed.")
            self.call_from_thread(self._refresh_guidance)
            self.call_from_thread(self._sync_action_states)
            return

        self.copy_results = results
        copied_count = sum(1 for result in results if result.status == "copied")
        skipped_count = sum(1 for result in results if result.status == "skipped")
        failed_count = sum(1 for result in results if result.status == "failed")
        self.call_from_thread(
            self._set_status,
            f"Copy complete. Copied {copied_count}, skipped {skipped_count}, failed {failed_count}.",
        )
        self.call_from_thread(
            self._log,
            f"Copy complete. Copied {copied_count}, skipped {skipped_count}, failed {failed_count}, total processed {len(results)}.",
        )
        if copied_paths:
            self.call_from_thread(self._log, f"Imported into {destination_root}")
        self.call_from_thread(self._refresh_guidance)
        self.call_from_thread(self._sync_action_states)

    def _roots_from_input(self) -> list[str]:
        raw_value = self.query_one("#scan_roots", Input).value
        return [item.strip() for item in raw_value.split(";") if item.strip()]

    def _append_track(self, track: TrackCandidate) -> None:
        self.scan_results.append(track)
        table = self.query_one("#tracks", DataTable)
        table.add_row(track.remote_path, track.planned_relative_path)

    def _set_status(self, message: str) -> None:
        self.query_one("#status", Static).update(message)

    def _log(self, message: str) -> None:
        if not self.log_visible and any(token in message.lower() for token in ("failed", "error")):
            self.log_visible = True
            self._sync_log_panel()
        self.query_one("#log", Log).write_line(message)

    def _set_device_serial(self, serial: str) -> None:
        self.query_one("#device_serial", Input).value = serial

    def _set_destination_root(self, destination: str) -> None:
        self.query_one("#destination_root", Input).value = destination

    def _refresh_guidance(self) -> None:
        next_step = self.query_one("#next_step", Static)
        device_summary = self.query_one("#device_summary", Static)

        serial = self.query_one("#device_serial", Input).value.strip()
        destination = self.query_one("#destination_root", Input).value.strip()

        if not self.adb_ready:
            next_step.update("ADB is not available yet. Install adb, connect the phone, then click Detect Device.")
        elif not serial:
            next_step.update("Click Detect Device first so the app can fill in your connected phone.")
        elif not self.scan_results:
            next_step.update("Click Scan Phone to review the files before copying. Use /sdcard to scan the whole shared storage, or enter specific roots separated by ;.")
        else:
            next_step.update("Click Copy to PC when you are ready to import the scanned files.")

        summary_lines = [f"Detected devices: {len(self.devices)}", f"Scanned files: {len(self.scan_results)}", f"Destination: {destination}"]
        if serial:
            summary_lines.insert(0, f"Selected device: {serial}")
        device_summary.update("\n".join(summary_lines))

    def _sync_action_states(self) -> None:
        detect_button = self.query_one("#detect", Button)
        scan_button = self.query_one("#scan", Button)
        copy_button = self.query_one("#copy", Button)
        serial = self.query_one("#device_serial", Input).value.strip()

        detect_button.disabled = not self.adb_ready
        scan_button.disabled = not bool(serial)
        copy_button.disabled = not bool(self.scan_results)

    def _sync_log_panel(self) -> None:
        self.query_one("#log_panel", Vertical).display = self.log_visible
        self.query_one("#toggle_log", Button).label = "Hide Log" if self.log_visible else "Show Log"

    def _sync_responsive_layout(self, width: int) -> None:
        self.query_one("#content_area", Horizontal).set_class(width < 150, "compact")
        self.query_one("#workspace", Horizontal).set_class(width < 150, "compact")
        self.query_one("#action_strip", Horizontal).set_class(width < 110, "compact")


def main() -> None:
    PhoenyxMusicToolkitApp().run()


def choose_directory(initial_path: Path) -> Path | None:
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        selection = filedialog.askdirectory(
            initialdir=str(initial_path),
            mustexist=False,
            title="Choose a destination folder",
        )
    finally:
        root.destroy()

    if not selection:
        return None
    return Path(selection).expanduser()
