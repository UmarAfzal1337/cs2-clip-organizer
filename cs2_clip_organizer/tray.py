"""Windows/Desktop System Tray integration using pystray + Pillow."""

from __future__ import annotations

import webbrowser
from typing import Any, Callable

from .system_utils import open_dashboard_window, register_tray_notifier

try:
    import pystray  # type: ignore
    from PIL import Image, ImageDraw  # type: ignore

    HAS_TRAY = True
except ImportError:
    pystray = None  # type: ignore
    Image = None  # type: ignore
    ImageDraw = None  # type: ignore
    HAS_TRAY = False


def _create_tray_icon_image() -> Any:
    """Generate a crisp 64x64 CS2 amber-gold icon with a tactical 'CS2' badge."""
    img = Image.new("RGBA", (64, 64), (11, 15, 22, 255))
    draw = ImageDraw.Draw(img)
    # Rounded amber-gold outer frame
    draw.rounded_rectangle([3, 3, 60, 60], radius=14, fill=(222, 155, 53, 255), outline=(251, 191, 36, 255), width=2)
    # Dark inner slash accent
    draw.polygon([(10, 48), (18, 16), (54, 16), (46, 48)], fill=(11, 15, 22, 255))
    # Minimal crosshair ticks
    draw.line([(32, 8), (32, 14)], fill=(11, 15, 22, 255), width=2)
    draw.line([(32, 50), (32, 56)], fill=(11, 15, 22, 255), width=2)
    draw.text((19, 25), "CS2", fill=(251, 191, 36, 255))
    return img


def run_tray_icon(
    dashboard_url: str,
    is_paused_fn: Callable[[], bool],
    toggle_pause_fn: Callable[[], bool],
    on_quit: Callable[[], None],
) -> bool:
    """
    Block on the system tray event loop until Quit is selected.
    Returns True if tray ran, False if pystray/Pillow is unavailable.
    """
    if not HAS_TRAY:
        return False

    def _open_app(_icon: Any, _item: Any) -> None:
        open_dashboard_window(dashboard_url, prefer_app_window=True)

    def _open_browser(_icon: Any, _item: Any) -> None:
        webbrowser.open(dashboard_url)

    def _toggle_pause(icon: Any, _item: Any) -> None:
        paused = toggle_pause_fn()
        icon.update_menu()
        try:
            icon.notify(
                "Live clip watching paused." if paused else "Live clip watching resumed.",
                "CS2 Clips Organizer 1.1",
            )
        except Exception:
            pass

    def _quit(icon: Any, _item: Any) -> None:
        register_tray_notifier(None)
        icon.stop()
        on_quit()

    menu = pystray.Menu(
        pystray.MenuItem("Open CS2 Clips Organizer 1.1", _open_app, default=True),
        pystray.MenuItem("Open in Regular Browser", _open_browser),
        pystray.MenuItem(
            lambda _item: "Resume Live Watching" if is_paused_fn() else "Pause Live Watching",
            _toggle_pause,
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit CS2 Clips Organizer 1.1", _quit),
    )

    icon = pystray.Icon(
        "cs2_clip_organizer",
        _create_tray_icon_image(),
        "CS2 Clips Organizer 1.1",
        menu=menu,
    )
    register_tray_notifier(lambda msg, title="CS2 Clips Organizer 1.1": icon.notify(msg, title))
    icon.run()
    return True
