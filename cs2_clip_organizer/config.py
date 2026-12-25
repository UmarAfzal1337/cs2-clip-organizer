"""Persistent JSON configuration manager with sensible Windows/cross-platform defaults."""

from __future__ import annotations

import json
import os
import platform
from pathlib import Path

from .models import AppConfig, WatchFolderConfig
from .system_utils import detect_recorder_folders

DEFAULT_DATA_DIR = Path(
    os.environ.get("CS2_CLIP_ORGANIZER_DATA_DIR")
    or (Path.home() / ".cs2_clip_organizer")
)


def default_watch_folders() -> list[WatchFolderConfig]:
    """Build sensible default folder presets for NVIDIA Instant Replay and Medal TV."""
    home = Path.home()
    detected = detect_recorder_folders()
    if platform.system() == "Windows":
        nvidia_path = (detected["nvidia"] or {}).get("path") or str(home / "Videos" / "Counter-Strike 2")
        medal_path = (detected["medal"] or {}).get("path") or str(Path("C:/Medal/Clips"))
        medal_out = str(home / "Videos" / "CS2_Organized_Medal")
    else:
        nvidia_path = (detected["nvidia"] or {}).get("path") or str(home / "Videos" / "Counter-Strike 2")
        medal_path = (detected["medal"] or {}).get("path") or str(home / "Videos" / "Medal")
        medal_out = str(home / "Videos" / "CS2_Organized_Medal")

    return [
        WatchFolderConfig(
            id="nvidia-default",
            name="NVIDIA Instant Replay",
            path=nvidia_path,
            preset="nvidia",
            mode="rename",
            output_dir="",
            group_by_map=False,
            enabled=True,
        ),
        WatchFolderConfig(
            id="medal-default",
            name="Medal TV Clips (Safe Copy)",
            path=medal_path,
            preset="medal",
            mode="copy",
            output_dir=medal_out,
            group_by_map=True,
            enabled=True,
        ),
    ]


DEPRECATED_GEMINI_MODEL_MAP: dict[str, str] = {
    "gemini-2.5-flash": "gemini-helium",
    "gemini-2.5-pro": "gemini-3.8-flash",
    "gemini-2.0-flash": "gemini-3.5-flash-lite",
    "gemini-2.0-flash-lite": "gemini-3.5-flash-lite",
    "gemini-1.5-flash": "gemini-3.5-flash-lite",
    "gemini-1.5-pro": "gemini-helium",
    "gemini-3-pro-preview": "gemini-4-neon",
    "gemini-3.1-flash-lite-preview": "gemini-3.5-flash-lite",
    "gemini-4-argon": "gemini-4-carbon",
}


class ConfigManager:
    """Loads and saves AppConfig as JSON."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / "config.json"
        self._config: AppConfig = self._load()

    def _load(self) -> AppConfig:
        if self.config_path.exists():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                cfg = AppConfig.model_validate(raw)
                migrated = False
                # Auto-upgrade retired Gemini model IDs saved in an older config.json
                replacement = DEPRECATED_GEMINI_MODEL_MAP.get(cfg.gemini_model.strip())
                if replacement:
                    cfg.gemini_model = replacement
                    migrated = True
                # Populate Gemini key from env var if unset in file
                if not cfg.gemini_api_key and os.environ.get("GEMINI_API_KEY"):
                    cfg.gemini_api_key = os.environ["GEMINI_API_KEY"]
                if migrated:
                    self.save(cfg)
                return cfg
            except Exception:
                pass

        cfg = AppConfig(
            gemini_api_key=os.environ.get("GEMINI_API_KEY", ""),
            watch_folders=default_watch_folders(),
        )
        self.save(cfg)
        return cfg

    @property
    def config(self) -> AppConfig:
        return self._config

    def save(self, config: AppConfig) -> AppConfig:
        self._config = config
        self.config_path.write_text(
            config.model_dump_json(indent=2),
            encoding="utf-8",
        )
        return self._config

    def update(self, new_config: AppConfig) -> AppConfig:
        return self.save(new_config)
