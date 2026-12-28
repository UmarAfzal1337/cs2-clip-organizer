"""Multi-folder live clip watcher for NVIDIA Instant Replay and Medal TV."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Callable

from .clip_library import ClipLibraryIndex
from .config import ConfigManager
from .cs2_constants import VIDEO_EXTENSIONS
from .file_organizer import FileOrganizer, extract_date_from_file
from .gsi_tracker import GSITracker
from .models import HistoryEntry, WatchFolderConfig
from .system_utils import send_desktop_notification
from .video_analyzer import VideoAnalyzer, probe_video_duration

logger = logging.getLogger(__name__)

try:
    from watchdog.events import FileSystemEvent, FileSystemEventHandler  # type: ignore
    from watchdog.observers import Observer  # type: ignore

    HAS_WATCHDOG = True
except ImportError:
    FileSystemEvent = object  # type: ignore
    FileSystemEventHandler = object  # type: ignore
    Observer = None  # type: ignore
    HAS_WATCHDOG = False


def wait_for_file_ready(path: Path, stable_checks: int = 3, interval: float = 0.6, timeout: float = 35.0) -> bool:
    """
    Wait until a newly saved NVIDIA/Medal clip finishes writing to disk
    (non-zero size unchanged across `stable_checks` consecutive polls).
    """
    deadline = time.time() + timeout
    last_size = -1
    stable_count = 0

    while time.time() < deadline:
        if not path.exists():
            return False
        try:
            size = path.stat().st_size
        except OSError:
            time.sleep(interval)
            continue

        if size > 0 and size == last_size:
            stable_count += 1
            if stable_count >= stable_checks:
                # Verify we can open the file for reading without sharing violation
                try:
                    with path.open("rb"):
                        return True
                except OSError:
                    stable_count = 0
        else:
            last_size = size
            stable_count = 0

        time.sleep(interval)
    return path.exists() and last_size > 0


class _FolderHandler(FileSystemEventHandler):  # type: ignore[misc]
    def __init__(self, folder_cfg: WatchFolderConfig, on_file: Callable[[Path, WatchFolderConfig], None]) -> None:
        super().__init__()
        self.folder_cfg = folder_cfg
        self.on_file = on_file

    def on_created(self, event: FileSystemEvent) -> None:
        if getattr(event, "is_directory", False):
            return
        src = Path(getattr(event, "src_path", ""))
        if src.suffix.lower() in VIDEO_EXTENSIONS and not src.name.startswith("."):
            self.on_file(src, self.folder_cfg)

    def on_moved(self, event: FileSystemEvent) -> None:
        if getattr(event, "is_directory", False):
            return
        dest = Path(getattr(event, "dest_path", ""))
        if dest.suffix.lower() in VIDEO_EXTENSIONS and not dest.name.startswith("."):
            self.on_file(dest, self.folder_cfg)


class ClipWatcherService:
    """Watches configured clip folders and auto-organizes new clips using live CS2 GSI."""

    def __init__(
        self,
        config_manager: ConfigManager,
        gsi_tracker: GSITracker,
        file_organizer: FileOrganizer,
        library_index: ClipLibraryIndex | None = None,
        on_clip_processed: Callable[[HistoryEntry], None] | None = None,
    ) -> None:
        self.config_manager = config_manager
        self.gsi_tracker = gsi_tracker
        self.file_organizer = file_organizer
        self.library_index = library_index
        self.on_clip_processed = on_clip_processed

        self._observer: Any = None
        self._lock = threading.Lock()
        self._paused: bool = False
        self._active_folders: list[dict[str, str]] = []
        self._in_flight: set[str] = set()
        self._ignored_paths: dict[str, float] = {}  # resolved path -> expiry timestamp
        self._recent_events: list[dict[str, str]] = []

    @property
    def paused(self) -> bool:
        with self._lock:
            return self._paused

    def set_paused(self, paused: bool) -> bool:
        with self._lock:
            self._paused = bool(paused)
        self._log_event(
            "Live clip watching paused." if self._paused else "Live clip watching resumed.",
            level="warn" if self._paused else "info",
        )
        return self._paused

    def toggle_pause(self) -> bool:
        return self.set_paused(not self.paused)

    def mark_ignored(self, path: Path, ttl_seconds: float = 30.0) -> None:
        """Prevent re-processing files that this app itself just renamed or copied."""
        key = str(Path(path).resolve())
        with self._lock:
            self._ignored_paths[key] = time.time() + ttl_seconds

    def _is_ignored(self, path: Path) -> bool:
        now = time.time()
        key = str(Path(path).resolve())
        with self._lock:
            expired = [k for k, exp in self._ignored_paths.items() if exp < now]
            for k in expired:
                self._ignored_paths.pop(k, None)
            return key in self._ignored_paths

    def start(self) -> None:
        """Start watching all enabled folders that currently exist on disk."""
        self.stop()
        if not HAS_WATCHDOG:
            logger.warning("watchdog is not installed; live folder watching is disabled.")
            return

        observer = Observer()
        active: list[dict[str, str]] = []

        cfg = self.config_manager.config
        global_out = cfg.live_output_dir.strip()

        for folder in cfg.watch_folders:
            if not folder.enabled or not folder.path.strip():
                continue
            target = Path(folder.path).expanduser()
            eff_mode = (
                ("move" if cfg.live_output_mode == "rename" else cfg.live_output_mode)
                if global_out
                else folder.mode
            )
            eff_out = global_out or folder.output_dir
            if not target.exists() or not target.is_dir():
                active.append(
                    {
                        "id": folder.id,
                        "name": folder.name,
                        "path": str(target),
                        "output_dir": eff_out,
                        "status": "folder_missing",
                        "mode": eff_mode,
                    }
                )
                continue

            handler = _FolderHandler(folder, self._enqueue_clip)
            # Medal sometimes organizes raw clips in nested subfolders
            recursive = folder.preset == "medal"
            observer.schedule(handler, str(target), recursive=recursive)
            active.append(
                {
                    "id": folder.id,
                    "name": folder.name,
                    "path": str(target),
                    "output_dir": eff_out,
                    "status": "watching",
                    "mode": eff_mode,
                }
            )

        observer.daemon = True
        observer.start()
        with self._lock:
            self._observer = observer
            self._active_folders = active

    def stop(self) -> None:
        with self._lock:
            obs = self._observer
            self._observer = None
            self._active_folders = []
        if obs is not None:
            try:
                obs.stop()
                obs.join(timeout=3)
            except Exception:
                pass

    def restart(self) -> None:
        self.start()

    def get_status(self) -> dict[str, object]:
        with self._lock:
            return {
                "watchdog_available": HAS_WATCHDOG,
                "running": self._observer is not None,
                "paused": self._paused,
                "folders": list(self._active_folders),
                "recent_events": list(self._recent_events[-15:]),
            }

    def _log_event(self, message: str, level: str = "info") -> None:
        with self._lock:
            self._recent_events.append(
                {
                    "time": time.strftime("%H:%M:%S"),
                    "level": level,
                    "message": message,
                }
            )
            if len(self._recent_events) > 50:
                self._recent_events = self._recent_events[-50:]

    def _enqueue_clip(self, clip_path: Path, folder_cfg: WatchFolderConfig) -> None:
        if self.paused or not self.config_manager.config.auto_process_live_clips:
            return
        if self._is_ignored(clip_path):
            return

        key = str(clip_path.resolve())
        with self._lock:
            if key in self._in_flight:
                return
            self._in_flight.add(key)

        thread = threading.Thread(
            target=self._process_new_clip,
            args=(clip_path, folder_cfg, key),
            daemon=True,
        )
        thread.start()

    def _process_new_clip(self, clip_path: Path, folder_cfg: WatchFolderConfig, key: str) -> None:
        try:
            self._log_event(f"Detected new clip: {clip_path.name} ({folder_cfg.name})")
            if not wait_for_file_ready(clip_path):
                self._log_event(f"Skipped incomplete file: {clip_path.name}", level="warn")
                return

            cfg = self.config_manager.config
            duration = probe_video_duration(clip_path) or float(cfg.default_clip_lookback_seconds)
            clip_end_ts = time.time()
            clip_date = extract_date_from_file(clip_path, date_format=cfg.date_format)

            metadata = self.gsi_tracker.query_clip_window(
                clip_end_ts=clip_end_ts,
                duration_seconds=duration,
                clip_date=clip_date,
            )

            if metadata is None and cfg.fallback_to_video_analyzer_on_live_miss:
                analyzer = VideoAnalyzer(
                    gemini_api_key=cfg.gemini_api_key,
                    gemini_model=cfg.gemini_model,
                    player_name=cfg.player_name,
                    date_format=cfg.date_format,
                )
                metadata = analyzer.analyze(clip_path, engine=cfg.analyzer_engine)

            if metadata is None:
                self._log_event(
                    f"No live CS2 GSI data matched {clip_path.name}; left untouched (analyze in Batch tab).",
                    level="warn",
                )
                return

            global_out = cfg.live_output_dir.strip()
            if global_out:
                effective_mode = "move" if cfg.live_output_mode == "rename" else cfg.live_output_mode
                effective_output_dir = global_out
                effective_group_by_map = bool(cfg.live_group_by_map or folder_cfg.group_by_map)
            else:
                effective_mode = folder_cfg.mode
                effective_output_dir = folder_cfg.output_dir
                effective_group_by_map = folder_cfg.group_by_map

            entry = self.file_organizer.apply_operation(
                source_path=clip_path,
                metadata=metadata,
                mode=effective_mode,
                output_dir=effective_output_dir,
                group_by_map=effective_group_by_map,
                template=cfg.filename_template,
                date_format=cfg.date_format,
                folder_name=folder_cfg.name,
                quarantine_zero_kill_clips=cfg.quarantine_zero_kill_clips,
                quarantine_folder_name=cfg.quarantine_folder_name,
                route_best_highlights=cfg.route_best_highlights,
                best_highlights_min_rating=cfg.best_highlights_min_rating,
                best_highlights_folder_name=cfg.best_highlights_folder_name,
            )
            dest_path = Path(entry.dest_path)
            self.mark_ignored(dest_path)
            if self.library_index is not None:
                self.library_index.upsert(dest_path, metadata)

            action_verb = (
                "Copied"
                if effective_mode == "copy"
                else ("Moved" if effective_mode == "move" else "Renamed")
            )
            self._log_event(
                f"{action_verb} {clip_path.name} → {dest_path.name}",
                level="success",
            )
            if cfg.desktop_notifications:
                send_desktop_notification("CS2 Clips Organizer 1.1", f"{action_verb}: {dest_path.name}")
            if self.on_clip_processed:
                self.on_clip_processed(entry)
        except Exception as exc:
            logger.exception("Error processing new clip %s", clip_path)
            self._log_event(f"Failed processing {clip_path.name}: {exc}", level="error")
        finally:
            with self._lock:
                self._in_flight.discard(key)
