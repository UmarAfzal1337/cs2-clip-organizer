"""Tests for NVIDIA/Medal folder auto-detection and system folder picker routes."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from cs2_clip_organizer.server import create_app
from cs2_clip_organizer.system_utils import (
    _decode_reg_path,
    detect_medal_folder,
    detect_nvidia_folder,
    parse_medal_clips_json,
    parse_medal_settings_json,
)


def test_decode_nvidia_utf16le_registry_bytes():
    raw = "D:\\Clips\\NVIDIA".encode("utf-16-le") + b"\x00\x00"
    assert _decode_reg_path(raw) == "D:\\Clips\\NVIDIA"


def test_detect_nvidia_folder_from_search_root(tmp_path: Path):
    cs2_dir = tmp_path / "Counter-Strike 2"
    cs2_dir.mkdir()
    found = detect_nvidia_folder(extra_search_roots=[tmp_path])
    assert found is not None
    assert Path(found["path"]) == cs2_dir


def test_detect_medal_folder_from_settings_json(tmp_path: Path):
    medal_clips = tmp_path / "MyMedalClips"
    medal_clips.mkdir()

    appdata = tmp_path / "AppData"
    store = appdata / "Medal" / "store"
    store.mkdir(parents=True)
    (store / "settings.json").write_text(
        json.dumps({"recorder": {"clipFolder": str(medal_clips)}}),
        encoding="utf-8",
    )

    assert parse_medal_settings_json(store / "settings.json") == medal_clips
    found = detect_medal_folder(appdata_dir=appdata)
    assert found is not None
    assert Path(found["path"]) == medal_clips
    assert "settings.json" in found["source"]


def test_detect_medal_folder_from_clips_json(tmp_path: Path):
    clips_dir = tmp_path / "MedalRaw" / "CS2"
    clips_dir.mkdir(parents=True)
    sample_clip = clips_dir / "MedalTVCounterStrike220261225180000.mp4"
    sample_clip.write_bytes(b"clip")

    appdata = tmp_path / "AppData"
    store = appdata / "Medal" / "store"
    store.mkdir(parents=True)
    (store / "clips.json").write_text(
        json.dumps([{"id": "1", "filePath": str(sample_clip)}]),
        encoding="utf-8",
    )

    assert parse_medal_clips_json(store / "clips.json") == clips_dir
    found = detect_medal_folder(appdata_dir=appdata)
    assert found is not None
    assert Path(found["path"]) == clips_dir
    assert "clips.json" in found["source"]


def test_api_detect_and_browse_routes(tmp_path: Path, monkeypatch):
    app = create_app(data_dir=tmp_path / "data", start_watcher=False)
    client = TestClient(app)

    r_detect = client.get("/api/system/detect-folders")
    assert r_detect.status_code == 200
    assert "nvidia" in r_detect.json()
    assert "medal" in r_detect.json()

    monkeypatch.setattr(
        "cs2_clip_organizer.server.open_folder_dialog",
        lambda initial_dir="", title="": "D:/Clips/Counter-Strike 2",
    )
    r_browse = client.post("/api/system/browse-folder", json={"title": "Pick Folder"})
    assert r_browse.status_code == 200
    assert r_browse.json() == {"path": "D:/Clips/Counter-Strike 2", "cancelled": False}


def test_generate_cs2_ico_and_app_window_launcher(tmp_path: Path, monkeypatch):
    from cs2_clip_organizer.system_utils import generate_cs2_ico, open_dashboard_window

    ico = generate_cs2_ico(tmp_path / "cs2.ico")
    assert ico is not None and ico.exists() and ico.stat().st_size > 200

    launched = []

    def fake_popen(cmd, **kwargs):
        launched.append(cmd)
        return None

    monkeypatch.setattr("cs2_clip_organizer.system_utils._find_chromium_app_browser", lambda: "msedge.exe")
    monkeypatch.setattr("cs2_clip_organizer.system_utils.subprocess.Popen", fake_popen)

    mode = open_dashboard_window("http://127.0.0.1:47200", prefer_app_window=True)
    assert mode == "app_window"
    assert launched == [["msedge.exe", "--app=http://127.0.0.1:47200", "--window-size=1380,860"]]

