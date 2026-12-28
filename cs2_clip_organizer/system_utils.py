"""Native folder picker dialog and NVIDIA Instant Replay / Medal TV folder auto-detection."""

from __future__ import annotations

import json
import os
import platform
import shutil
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


def reveal_in_file_manager(file_path: Path) -> None:
    """Open Windows Explorer / macOS Finder / Linux file manager with the clip selected."""
    target = Path(file_path).expanduser()
    if not target.exists():
        raise FileNotFoundError(f"File not found: {target}")

    system = platform.system()
    if system == "Windows":
        subprocess.Popen(["explorer", "/select,", str(target.resolve())])
    elif system == "Darwin":
        subprocess.Popen(["open", "-R", str(target.resolve())])
    else:
        subprocess.Popen(["xdg-open", str(target.parent.resolve())])


_TRAY_NOTIFIER: Any = None


def register_tray_notifier(callback: Any) -> None:
    """Register an active pystray notification callback when running in tray mode."""
    global _TRAY_NOTIFIER
    _TRAY_NOTIFIER = callback


def send_desktop_notification(title: str, message: str) -> bool:
    """Show a subtle, non-blocking native OS notification (Windows / Linux / macOS)."""
    if _TRAY_NOTIFIER is not None:
        try:
            _TRAY_NOTIFIER(message, title)
            return True
        except Exception:
            pass

    system = platform.system()
    try:
        if system == "Windows":
            safe_title = title.replace("'", "''")
            safe_msg = message.replace("'", "''")
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$n = New-Object System.Windows.Forms.NotifyIcon; "
                "$n.Icon = [System.Drawing.SystemIcons]::Information; "
                "$n.Visible = $true; "
                f"$n.ShowBalloonTip(4000, '{safe_title}', '{safe_msg}', [System.Windows.Forms.ToolTipIcon]::Info); "
                "Start-Sleep -Milliseconds 4500; $n.Dispose()"
            )
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
                creationflags=creation_flags,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        if system == "Darwin":
            safe_title = title.replace('"', '\\"')
            safe_msg = message.replace('"', '\\"')
            subprocess.Popen(
                ["osascript", "-e", f'display notification "{safe_msg}" with title "{safe_title}"'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        # Linux desktop fallback
        if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
            subprocess.Popen(
                ["notify-send", title, message],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
    except Exception:
        pass
    return False


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def check_for_updates(repo_dir: Path | None = None) -> dict[str, Any]:
    """Check whether newer commits are available on the tracked Git remote branch."""
    root = Path(repo_dir) if repo_dir else _repo_root()
    if not (root / ".git").exists():
        return {
            "is_git_repo": False,
            "update_available": False,
            "behind_count": 0,
            "current_commit": "",
            "latest_commit": "",
            "commits": [],
            "message": "Installed from ZIP (no .git directory). Re-download the latest ZIP from GitHub to update.",
        }

    try:
        subprocess.run(
            ["git", "fetch", "--quiet"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=20,
        )
        cur = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=str(root), text=True, timeout=10
        ).strip()
        upstream = subprocess.check_output(
            ["git", "rev-parse", "--short", "@{u}"], cwd=str(root), text=True, stderr=subprocess.DEVNULL, timeout=10
        ).strip()
        behind_str = subprocess.check_output(
            ["git", "rev-list", "--count", "HEAD..@{u}"], cwd=str(root), text=True, timeout=10
        ).strip()
        behind = int(behind_str or "0")

        commits: list[str] = []
        if behind > 0:
            log_out = subprocess.check_output(
                ["git", "log", "--oneline", "-n", "10", "HEAD..@{u}"],
                cwd=str(root),
                text=True,
                timeout=10,
            )
            commits = [line.strip() for line in log_out.splitlines() if line.strip()]

        return {
            "is_git_repo": True,
            "update_available": behind > 0,
            "behind_count": behind,
            "current_commit": cur,
            "latest_commit": upstream,
            "commits": commits,
            "message": (
                f"{behind} new update(s) available ({cur} → {upstream})."
                if behind > 0
                else f"You are up to date ({cur})."
            ),
        }
    except Exception as exc:
        return {
            "is_git_repo": True,
            "update_available": False,
            "behind_count": 0,
            "current_commit": "",
            "latest_commit": "",
            "commits": [],
            "message": f"Could not check remote updates: {exc}",
        }


def apply_git_update(repo_dir: Path | None = None) -> dict[str, Any]:
    """Pull fast-forward updates from origin using git pull --ff-only."""
    root = Path(repo_dir) if repo_dir else _repo_root()
    if not (root / ".git").exists():
        raise RuntimeError("This copy was installed from a ZIP archive, not Git. Download the latest ZIP from GitHub.")

    proc = subprocess.run(
        ["git", "pull", "--ff-only"],
        cwd=str(root),
        capture_output=True,
        text=True,
        timeout=45,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"git pull failed: {err}")

    cur = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=str(root), text=True, timeout=10
    ).strip()
    return {
        "updated": True,
        "current_commit": cur,
        "output": (proc.stdout or "").strip(),
        "message": f"Updated to {cur}! Restart CS2 Clip Organizer to load any backend changes.",
    }


def _find_chromium_app_browser() -> str | None:
    """Locate Microsoft Edge or Google Chrome to launch the dashboard as a chromeless desktop app window."""
    candidates: list[Path] = []
    if platform.system() == "Windows":
        pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        local = os.environ.get("LOCALAPPDATA", "")
        candidates.extend(
            [
                Path(pf86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                Path(pf) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(pf86) / "Google" / "Chrome" / "Application" / "chrome.exe",
            ]
        )
        if local:
            candidates.append(Path(local) / "Google" / "Chrome" / "Application" / "chrome.exe")
            candidates.append(Path(local) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe")
    else:
        for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"):
            found = shutil.which(name)
            if found:
                return found

    for path in candidates:
        if path.exists():
            return str(path)
    return None


def open_dashboard_window(url: str, prefer_app_window: bool = True) -> str:
    """
    Open the dashboard in a clean standalone desktop app window (Edge/Chrome --app mode,
    no tabs or address bar), falling back to the system default browser.
    """
    import webbrowser

    if prefer_app_window:
        browser_exe = _find_chromium_app_browser()
        if browser_exe:
            try:
                creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.Popen(
                    [browser_exe, f"--app={url}", "--window-size=1380,860"],
                    creationflags=creation_flags,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return "app_window"
            except Exception:
                pass

    webbrowser.open(url)
    return "browser"


def generate_cs2_ico(target_path: Path) -> Path | None:
    """Generate a crisp multi-size CS2 gold .ico icon using Pillow for Windows Desktop shortcuts."""
    try:
        from PIL import Image, ImageDraw  # type: ignore
    except ImportError:
        return None

    target_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (256, 256), (11, 15, 22, 0))
    draw = ImageDraw.Draw(img)
    # Amber-gold rounded badge
    draw.rounded_rectangle([12, 12, 244, 244], radius=54, fill=(222, 155, 53, 255), outline=(251, 191, 36, 255), width=8)
    # Dark tactical inner slash
    draw.polygon([(38, 192), (72, 64), (218, 64), (184, 192)], fill=(11, 15, 22, 255))
    # Crosshair ticks
    draw.line([(128, 28), (128, 52)], fill=(11, 15, 22, 255), width=8)
    draw.line([(128, 204), (128, 228)], fill=(11, 15, 22, 255), width=8)
    draw.line([(28, 128), (50, 128)], fill=(11, 15, 22, 255), width=8)
    draw.line([(206, 128), (228, 128)], fill=(11, 15, 22, 255), width=8)
    img.save(str(target_path), format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    return target_path


def create_windows_desktop_shortcut(data_dir: Path, repo_dir: Path | None = None) -> dict[str, str]:
    """
    Create a Windows Desktop .lnk shortcut that launches CS2 Clip Organizer silently
    (via pythonw.exe --tray, zero CMD window) with a custom CS2 .ico icon.
    """
    if platform.system() != "Windows":
        raise RuntimeError("Desktop shortcut creation is only supported on Windows.")

    root = Path(repo_dir) if repo_dir else _repo_root()
    venv_pythonw = root / ".venv" / "Scripts" / "pythonw.exe"
    target_exe = str(venv_pythonw) if venv_pythonw.exists() else sys.executable.replace("python.exe", "pythonw.exe")
    arguments = "-m cs2_clip_organizer.main --tray"

    ico_path = generate_cs2_ico(Path(data_dir) / "cs2_clip_organizer.ico")
    desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
    # Handle OneDrive redirected Desktop if present
    onedrive_desktop = Path(os.environ.get("OneDrive", "")) / "Desktop"
    if not desktop.exists() and onedrive_desktop.exists():
        desktop = onedrive_desktop

    shortcut_path = desktop / "CS2 Clip Organizer.lnk"

    def _ps_esc(val: str) -> str:
        return val.replace("'", "''")

    icon_line = f"$s.IconLocation = '{_ps_esc(str(ico_path))},0'; " if ico_path and ico_path.exists() else ""
    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{_ps_esc(str(shortcut_path))}'); "
        f"$s.TargetPath = '{_ps_esc(target_exe)}'; "
        f"$s.Arguments = '{_ps_esc(arguments)}'; "
        f"$s.WorkingDirectory = '{_ps_esc(str(root))}'; "
        "$s.Description = 'CS2 Clip Organizer — Live GSI & Backlog Video Renamer'; "
        f"{icon_line}"
        "$s.Save()"
    )
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
        creationflags=creation_flags,
        capture_output=True,
        text=True,
        timeout=20,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"Failed creating Desktop shortcut: {err}")

    return {
        "shortcut_path": str(shortcut_path),
        "icon_path": str(ico_path) if ico_path else "",
        "message": f"Created Desktop shortcut: {shortcut_path}",
    }


