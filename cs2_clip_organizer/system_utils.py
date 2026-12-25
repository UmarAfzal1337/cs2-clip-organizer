"""Native folder picker dialog and NVIDIA Instant Replay / Medal TV folder auto-detection."""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any


def open_folder_dialog(initial_dir: str = "", title: str = "Select Clips Folder") -> str | None:
    """
    Open a native OS folder picker dialog using Tkinter inside a short subprocess
    so Tk always runs on its own main thread (safe alongside FastAPI/Uvicorn on Windows).
    Returns the chosen folder path, or None if cancelled.
    Raises RuntimeError if no GUI display / tkinter is available.
    """
    script = (
        "import sys, tkinter as tk\n"
        "from tkinter import filedialog\n"
        "root = tk.Tk()\n"
        "root.withdraw()\n"
        "try:\n"
        "    root.attributes('-topmost', True)\n"
        "except Exception:\n"
        "    pass\n"
        "initial = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else None\n"
        "title = sys.argv[2] if len(sys.argv) > 2 else 'Select Folder'\n"
        "chosen = filedialog.askdirectory(initialdir=initial, title=title)\n"
        "root.destroy()\n"
        "print(chosen or '')\n"
    )
    init_path = ""
    if initial_dir:
        p = Path(initial_dir).expanduser()
        if p.exists() and p.is_dir():
            init_path = str(p)

    try:
        proc = subprocess.run(
            [sys.executable, "-c", script, init_path, title],
            capture_output=True,
            text=True,
            timeout=180,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Folder picker dialog timed out.") from exc
    except OSError as exc:
        raise RuntimeError(f"Could not launch folder picker: {exc}") from exc

    if proc.returncode != 0:
        err = (proc.stderr or "").strip()
        raise RuntimeError(f"Native folder picker unavailable on this system: {err or 'tkinter error'}")

    selected = (proc.stdout or "").strip()
    return selected or None


def _decode_reg_path(value: Any) -> str:
    """Decode Windows registry value (which NVIDIA ShadowPlay sometimes stores as REG_BINARY UTF-16LE)."""
    if isinstance(value, bytes):
        try:
            return value.decode("utf-16-le").rstrip("\x00").strip()
        except Exception:
            return value.decode("utf-8", errors="ignore").rstrip("\x00").strip()
    if isinstance(value, str):
        return value.rstrip("\x00").strip()
    return ""


def _read_nvidia_registry_video_dir() -> Path | None:
    """Read NVIDIA ShadowPlay / Instant Replay base video folder from Windows Registry."""
    if platform.system() != "Windows":
        return None
    try:
        import winreg  # type: ignore
    except ImportError:
        return None

    key_paths = [
        (winreg.HKEY_CURRENT_USER, r"Software\NVIDIA Corporation\Global\ShadowPlay\NVSPCAPS", "DefaultPathW"),
        (winreg.HKEY_CURRENT_USER, r"Software\NVIDIA Corporation\Global\ShadowPlay\NVSPCAPS", "DefaultPath"),
    ]
    for hive, subkey, value_name in key_paths:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                raw_val, _ = winreg.QueryValueEx(key, value_name)
                decoded = _decode_reg_path(raw_val)
                if decoded:
                    p = Path(decoded)
                    if p.exists() and p.is_dir():
                        return p
        except OSError:
            continue
    return None


def parse_medal_settings_json(settings_path: Path) -> Path | None:
    """Extract Medal TV's configured clip directory from Medal's settings.json."""
    if not settings_path.exists():
        return None
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return None

    candidates: list[str] = []

    def _walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                kl = str(k).lower()
                if isinstance(v, str) and any(
                    tok in kl for tok in ("clipfolder", "clipsfolder", "videofolder", "capturefolder", "clip_folder")
                ):
                    candidates.append(v)
                else:
                    _walk(v)
        elif isinstance(obj, list):
            for item in obj:
                _walk(item)

    _walk(data)
    for raw in candidates:
        cleaned = raw.strip()
        if not cleaned:
            continue
        p = Path(cleaned).expanduser()
        if p.exists() and p.is_dir():
            return p
    return None


def parse_medal_clips_json(clips_path: Path) -> Path | None:
    """Infer Medal TV's clip folder from recorded file paths stored in Medal's clips.json."""
    if not clips_path.exists():
        return None
    try:
        data = json.loads(clips_path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return None

    paths_found: list[Path] = []

    def _walk(obj: Any) -> None:
        if len(paths_found) >= 20:
            return
        if isinstance(obj, dict):
            for k, v in obj.items():
                kl = str(k).lower()
                if isinstance(v, str) and kl in {"filepath", "file_path", "path", "rawfilepath", "location"}:
                    if v.lower().endswith((".mp4", ".mkv", ".mov")):
                        p = Path(v)
                        if p.parent.exists() and p.parent.is_dir():
                            paths_found.append(p.parent)
                else:
                    _walk(v)
        elif isinstance(obj, list):
            for item in obj:
                _walk(item)

    _walk(data)
    if not paths_found:
        return None

    # Prefer the shortest common parent inside Medal's Clips tree
    paths_found.sort(key=lambda p: len(p.parts))
    return paths_found[0]


def detect_nvidia_folder(extra_search_roots: list[Path] | None = None) -> dict[str, str] | None:
    """Detect the NVIDIA Instant Replay Counter-Strike 2 clips folder."""
    candidates: list[tuple[Path, str]] = []

    reg_base = _read_nvidia_registry_video_dir()
    if reg_base:
        for sub in ("Counter-Strike 2", "Counter-Strike Global Offensive", ""):
            p = reg_base / sub if sub else reg_base
            candidates.append((p, "NVIDIA ShadowPlay Registry"))

    home = Path.home()
    roots = list(extra_search_roots or [])
    roots.extend(
        [
            home / "Videos",
            home / "Videos" / "NVIDIA",
        ]
    )
    if platform.system() == "Windows":
        for drive in ("C:", "D:", "E:", "F:"):
            roots.append(Path(f"{drive}/Videos"))
            roots.append(Path(f"{drive}/Clips"))

    for root in roots:
        candidates.append((root / "Counter-Strike 2", "Common Videos Directory"))
        candidates.append((root / "Counter-Strike Global Offensive", "Common Videos Directory"))

    for path, source in candidates:
        try:
            if path.exists() and path.is_dir():
                return {"path": str(path), "source": source}
        except OSError:
            continue
    return None


def detect_medal_folder(
    appdata_dir: Path | None = None,
    localappdata_dir: Path | None = None,
    extra_search_dirs: list[Path] | None = None,
) -> dict[str, str] | None:
    """Detect the Medal TV clips folder from Medal's local store or common install paths."""
    store_dirs: list[Path] = []
    if appdata_dir:
        store_dirs.append(Path(appdata_dir) / "Medal" / "store")
    elif os.environ.get("APPDATA"):
        store_dirs.append(Path(os.environ["APPDATA"]) / "Medal" / "store")

    if localappdata_dir:
        store_dirs.append(Path(localappdata_dir) / "Medal" / "store")
    elif os.environ.get("LOCALAPPDATA"):
        store_dirs.append(Path(os.environ["LOCALAPPDATA"]) / "Medal" / "store")

    for sdir in store_dirs:
        from_settings = parse_medal_settings_json(sdir / "settings.json")
        if from_settings:
            return {"path": str(from_settings), "source": "Medal TV settings.json"}
        from_clips = parse_medal_clips_json(sdir / "clips.json")
        if from_clips:
            return {"path": str(from_clips), "source": "Medal TV clips.json"}

    fallbacks: list[Path] = list(extra_search_dirs or [])
    home = Path.home()
    fallbacks.extend(
        [
            home / "Videos" / "Medal",
            home / "Medal" / "Clips",
        ]
    )
    if platform.system() == "Windows":
        for drive in ("C:", "D:", "E:", "F:"):
            fallbacks.append(Path(f"{drive}/Medal/Clips"))
            fallbacks.append(Path(f"{drive}/Medal"))

    for path in fallbacks:
        try:
            if path.exists() and path.is_dir():
                return {"path": str(path), "source": "Common Medal Directory"}
        except OSError:
            continue
    return None


def detect_recorder_folders() -> dict[str, Any]:
    """Run auto-detection for both NVIDIA Instant Replay and Medal TV."""
    nvidia = detect_nvidia_folder()
    medal = detect_medal_folder()
    return {
        "nvidia": nvidia,
        "medal": medal,
    }
