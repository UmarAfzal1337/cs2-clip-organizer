"""Generate and auto-install the CS2 Game State Integration .cfg file."""

from __future__ import annotations

import os
import platform
import re
from pathlib import Path

GSI_CFG_FILENAME = "gamestate_integration_cliporganizer.cfg"


def render_gsi_cfg(host: str = "127.0.0.1", port: int = 47200, token: str = "cs2_clip_organizer_secret") -> str:
    """Render Valve KeyValues format GSI config for Counter-Strike 2."""
    uri = f"http://{host}:{port}/gsi"
    return f'''"CS2 Clips Organizer 1.1"
{{
 "uri" "{uri}"
 "timeout" "5.0"
 "buffer"  "0.1"
 "throttle" "0.2"
 "heartbeat" "15.0"
 "auth"
 {{
   "token" "{token}"
 }}
 "data"
 {{
   "provider"            "1"
   "map"                 "1"
   "round"               "1"
   "player_id"           "1"
   "player_state"        "1"
   "player_weapons"      "1"
   "player_match_stats"  "1"
   "allplayers_id"       "1"
   "allplayers_state"    "1"
   "bomb"                "1"
 }}
}}
'''


def _parse_steam_library_folders(steam_root: Path) -> list[Path]:
    """Parse Steam's libraryfolders.vdf to discover CS2 installed on secondary drives (D:, E:, etc.)."""
    libs = [steam_root]
    vdf = steam_root / "steamapps" / "libraryfolders.vdf"
    if not vdf.exists():
        return libs
    try:
        text = vdf.read_text(encoding="utf-8", errors="ignore")
        for match in re.finditer(r'"path"\s+"([^"]+)"', text):
            raw = match.group(1).replace("\\\\", "\\")
            candidate = Path(raw)
            if candidate.exists() and candidate not in libs:
                libs.append(candidate)
    except OSError:
        pass
    return libs


def detect_cs2_cfg_directories() -> list[Path]:
    """Auto-detect Counter-Strike 2 `game/csgo/cfg` directories on Windows or Linux."""
    candidates: list[Path] = []
    steam_roots: list[Path] = []

    if platform.system() == "Windows":
        program_files_x86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        program_files = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        for base in [
            Path(program_files_x86) / "Steam",
            Path(program_files) / "Steam",
            Path("D:/Steam"),
            Path("D:/SteamLibrary"),
            Path("E:/Steam"),
            Path("E:/SteamLibrary"),
        ]:
            if base.exists():
                steam_roots.append(base)
    else:
        home = Path.home()
        for base in [
            home / ".local" / "share" / "Steam",
            home / ".steam" / "steam",
            home / ".steam" / "debian-installation",
        ]:
            if base.exists():
                steam_roots.append(base)

    all_libs: list[Path] = []
    for root in steam_roots:
        for lib in _parse_steam_library_folders(root):
            if lib not in all_libs:
                all_libs.append(lib)

    for lib in all_libs:
        cfg_dir = lib / "steamapps" / "common" / "Counter-Strike Global Offensive" / "game" / "csgo" / "cfg"
        if cfg_dir.exists() and cfg_dir.is_dir():
            candidates.append(cfg_dir)

    return candidates


def install_gsi_cfg(
    host: str = "127.0.0.1",
    port: int = 47200,
    token: str = "cs2_clip_organizer_secret",
    custom_cfg_dir: str | Path | None = None,
) -> Path:
    """Write `gamestate_integration_cliporganizer.cfg` into CS2's cfg folder."""
    content = render_gsi_cfg(host=host, port=port, token=token)
    if custom_cfg_dir:
        target_dir = Path(custom_cfg_dir).expanduser()
        target_dir.mkdir(parents=True, exist_ok=True)
    else:
        detected = detect_cs2_cfg_directories()
        if not detected:
            raise FileNotFoundError(
                "Could not auto-detect CS2's 'game/csgo/cfg' directory. "
                "Download the .cfg file and place it manually inside "
                "<SteamLibrary>/steamapps/common/Counter-Strike Global Offensive/game/csgo/cfg/"
            )
        target_dir = detected[0]

    target_file = target_dir / GSI_CFG_FILENAME
    target_file.write_text(content, encoding="utf-8")
    return target_file
