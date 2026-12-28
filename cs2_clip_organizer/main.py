"""Entrypoint for running CS2 Clips Organizer 1.1 locally (App Window + System Tray, zero CMD)."""

from __future__ import annotations

import argparse
import sys
import threading
import time

import uvicorn

from .config import ConfigManager
from .server import create_app
from .system_utils import open_dashboard_window
from .tray import HAS_TRAY, run_tray_icon


def _ensure_streams_for_windowless(data_dir) -> bool:
    """
    Under Windows `pythonw.exe` or PyInstaller `--noconsole`, sys.stdout/sys.stderr are None.
    Redirect them cleanly to `~/.cs2_clip_organizer/app.log` so Uvicorn never crashes on `.isatty()`.
    Returns True if running windowless.
    """
    windowless = sys.stdout is None or sys.stderr is None
    if windowless:
        log_path = data_dir / "app.log"
        log_file = log_path.open("a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_file  # type: ignore[assignment]
        if sys.stderr is None:
            sys.stderr = log_file  # type: ignore[assignment]
    return windowless


def _open_window_later(url: str, prefer_app_window: bool = True, delay: float = 1.1) -> None:
    time.sleep(delay)
    try:
        open_dashboard_window(url, prefer_app_window=prefer_app_window)
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="CS2 Clips Organizer 1.1 — Live GSI & Backlog Clip Renamer")
    parser.add_argument("--host", default=None, help="Bind host (default from config, usually 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (default from config, usually 47200)")
    parser.add_argument("--no-browser", action="store_true", help="Do not automatically open dashboard window")
    parser.add_argument("--browser", action="store_true", help="Open in regular browser tab instead of standalone App Window")
    parser.add_argument("--tray", action="store_true", help="Run silently in the Windows/Desktop System Tray")
    args = parser.parse_args()

    cfg_mgr = ConfigManager()
    windowless = _ensure_streams_for_windowless(cfg_mgr.data_dir)

    cfg = cfg_mgr.config
    host = args.host or cfg.host
    port = args.port or cfg.port
    url = f"http://{host}:{port}"
    prefer_app_window = not args.browser

    app = create_app(start_watcher=True)
    use_tray = (args.tray or windowless or getattr(sys, "frozen", False)) and HAS_TRAY

    if use_tray:
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host=host,
                port=port,
                log_level="warning",
                log_config=None,  # Safe under pythonw.exe / --noconsole
            )
        )
        srv_thread = threading.Thread(target=server.run, daemon=True)
        srv_thread.start()

        if not args.no_browser:
            threading.Thread(
                target=_open_window_later,
                args=(url, prefer_app_window, 1.2),
                daemon=True,
            ).start()

        def _quit() -> None:
            app.state.watcher.stop()
            server.should_exit = True

        run_tray_icon(
            dashboard_url=url,
            is_paused_fn=lambda: app.state.watcher.paused,
            toggle_pause_fn=app.state.watcher.toggle_pause,
            on_quit=_quit,
        )
        srv_thread.join(timeout=3)
        return

    print("============================================================")
    print("  CS2 Clips Organizer 1.1")
    print(f"  Dashboard:    {url}")
    print(f"  CS2 GSI URL:  {url}/gsi")
    print("============================================================")

    if not args.no_browser:
        threading.Thread(
            target=_open_window_later,
            args=(url, prefer_app_window, 1.1),
            daemon=True,
        ).start()

    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level="warning",
        log_config=None if windowless else uvicorn.config.LOGGING_CONFIG,
    )


if __name__ == "__main__":
    main()
