"""Entrypoint for running CS2 Clip Organizer locally (console or Windows System Tray mode)."""

from __future__ import annotations

import argparse
import threading
import time
import webbrowser

import uvicorn

from .config import ConfigManager
from .server import create_app
from .tray import HAS_TRAY, run_tray_icon


def _open_browser_later(url: str, delay: float = 1.2) -> None:
    time.sleep(delay)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="CS2 Clip Organizer — Live GSI & Backlog Clip Renamer")
    parser.add_argument("--host", default=None, help="Bind host (default from config, usually 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (default from config, usually 47200)")
    parser.add_argument("--no-browser", action="store_true", help="Do not automatically open dashboard in browser")
    parser.add_argument("--tray", action="store_true", help="Run silently in the Windows/Desktop System Tray")
    args = parser.parse_args()

    cfg = ConfigManager().config
    host = args.host or cfg.host
    port = args.port or cfg.port
    url = f"http://{host}:{port}"

    app = create_app(start_watcher=True)

    if args.tray and HAS_TRAY:
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning"))
        srv_thread = threading.Thread(target=server.run, daemon=True)
        srv_thread.start()

        if not args.no_browser:
            threading.Thread(target=_open_browser_later, args=(url, 1.4), daemon=True).start()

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
    print("  CS2 Clip Organizer")
    print(f"  Dashboard:    {url}")
    print(f"  CS2 GSI URL:  {url}/gsi")
    print("============================================================")

    if not args.no_browser:
        threading.Thread(target=_open_browser_later, args=(url,), daemon=True).start()

    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
