#!/usr/bin/env python3
"""Standalone helper to auto-detect CS2 and install gamestate_integration_cliporganizer.cfg."""

from __future__ import annotations

import argparse
import sys

from cs2_clip_organizer.config import ConfigManager
from cs2_clip_organizer.gsi_cfg import detect_cs2_cfg_directories, install_gsi_cfg


def main() -> int:
    parser = argparse.ArgumentParser(description="Install CS2 Game State Integration config")
    parser.add_argument(
        "--cfg-dir",
        default=None,
        help="Optional explicit path to Counter-Strike Global Offensive/game/csgo/cfg",
    )
    args = parser.parse_args()

    cfg = ConfigManager().config
    if not args.cfg_dir:
        found = detect_cs2_cfg_directories()
        if found:
            print(f"Detected CS2 cfg directory: {found[0]}")

    try:
        installed = install_gsi_cfg(
            host=cfg.host,
            port=cfg.port,
            token=cfg.gsi_token,
            custom_cfg_dir=args.cfg_dir,
        )
        print(f"Successfully installed CS2 GSI config to:\n  {installed}")
        print("Restart CS2 if it is currently running so it loads the new GSI config.")
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
