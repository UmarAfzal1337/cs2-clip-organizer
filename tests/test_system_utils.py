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


def test_git_blob_sha1_and_crlf_matching(tmp_path: Path):
    from cs2_clip_organizer.system_utils import _git_blob_sha1, _local_file_matches_git_sha

    lf_bytes = b"line1\nline2\n"
    crlf_bytes = b"line1\r\nline2\r\n"
    remote_sha = _git_blob_sha1(lf_bytes)

    lf_file = tmp_path / "lf.py"
    lf_file.write_bytes(lf_bytes)
    assert _local_file_matches_git_sha(lf_file, remote_sha) is True

    # Windows CRLF checkout should still match GitHub's LF blob hash
    crlf_file = tmp_path / "crlf.py"
    crlf_file.write_bytes(crlf_bytes)
    assert _local_file_matches_git_sha(crlf_file, remote_sha) is True

    # Modified content must not match
    crlf_file.write_bytes(b"line1\r\nchanged\r\n")
    assert _local_file_matches_git_sha(crlf_file, remote_sha) is False
    assert _local_file_matches_git_sha(tmp_path / "missing.py", remote_sha) is False


def test_check_for_updates_direct_github_directory(tmp_path: Path, monkeypatch):
    from cs2_clip_organizer.system_utils import _git_blob_sha1, check_for_updates

    (tmp_path / "app.py").write_bytes(b"print('v1')\n")
    (tmp_path / "README.md").write_bytes(b"# CS2\n")

    same_sha = _git_blob_sha1(b"print('v1')\n")
    readme_sha = _git_blob_sha1(b"# CS2\n")
    new_app_sha = _git_blob_sha1(b"print('v2')\n")
    extra_sha = _git_blob_sha1(b"new_module = True\n")

    # 1. Up to date case
    def fake_api_up_to_date(url: str, token: str = "", timeout: int = 15):
        if "/commits/" in url:
            return {"sha": "abc123456789", "commit": {"message": "Latest release\nbody"}}
        if "/git/trees/" in url:
            return {
                "tree": [
                    {"type": "blob", "path": "app.py", "sha": same_sha},
                    {"type": "blob", "path": "README.md", "sha": readme_sha},
                    {"type": "blob", "path": ".github/workflows/ci.yml", "sha": "ignored"},
                ]
            }
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr("cs2_clip_organizer.system_utils._github_api_json", fake_api_up_to_date)
    res_ok = check_for_updates(repo_dir=tmp_path, github_repo="owner/repo", github_branch="main")
    assert res_ok["update_available"] is False
    assert res_ok["changed_count"] == 0
    assert res_ok["checked_files_count"] == 2
    assert res_ok["latest_commit"] == "abc1234"
    assert "error" not in res_ok

    # 2. Modified + new file detected
    def fake_api_update_needed(url: str, token: str = "", timeout: int = 15):
        if "/commits/" in url:
            return {"sha": "def987654321", "commit": {"message": "Add cool feature"}}
        if "/git/trees/" in url:
            return {
                "tree": [
                    {"type": "blob", "path": "app.py", "sha": new_app_sha},
                    {"type": "blob", "path": "README.md", "sha": readme_sha},
                    {"type": "blob", "path": "sub/new_file.py", "sha": extra_sha},
                ]
            }
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr("cs2_clip_organizer.system_utils._github_api_json", fake_api_update_needed)
    res_upd = check_for_updates(repo_dir=tmp_path, github_repo="owner/repo", github_branch="main")
    assert res_upd["update_available"] is True
    assert res_upd["changed_count"] == 2
    by_path = {c["path"]: c["status"] for c in res_upd["changed_files"]}
    assert by_path == {"app.py": "modified", "sub/new_file.py": "new"}
    assert res_upd["latest_message"] == "Add cool feature"


def test_apply_github_update_incremental_zip_install(tmp_path: Path, monkeypatch):
    import base64

    from cs2_clip_organizer.system_utils import _git_blob_sha1, apply_github_update

    # Simulate a ZIP install (no .git folder) with one unchanged file and one outdated file
    unchanged_bytes = b"keep me untouched\n"
    old_bytes = b"version = 1\n"
    new_bytes = b"version = 2\n"
    added_bytes = b"added = True\n"

    (tmp_path / "unchanged.py").write_bytes(unchanged_bytes)
    (tmp_path / "app.py").write_bytes(old_bytes)

    unchanged_sha = _git_blob_sha1(unchanged_bytes)
    new_sha = _git_blob_sha1(new_bytes)
    added_sha = _git_blob_sha1(added_bytes)
    fetched_blobs: list[str] = []

    blobs = {
        new_sha: base64.b64encode(new_bytes).decode("ascii"),
        added_sha: base64.b64encode(added_bytes).decode("ascii"),
        "evil_sha": base64.b64encode(b"pwned").decode("ascii"),
    }

    def fake_api(url: str, token: str = "", timeout: int = 15):
        if "/commits/" in url:
            return {"sha": "9988776655", "commit": {"message": "Incremental update"}}
        if "/git/trees/" in url:
            return {
                "tree": [
                    {"type": "blob", "path": "unchanged.py", "sha": unchanged_sha},
                    {"type": "blob", "path": "app.py", "sha": new_sha},
                    {"type": "blob", "path": "nested/added.py", "sha": added_sha},
                    {"type": "blob", "path": "../outside_escape.txt", "sha": "evil_sha"},
                ]
            }
        if "/git/blobs/" in url:
            sha = url.rsplit("/", 1)[-1]
            fetched_blobs.append(sha)
            return {"content": blobs[sha], "encoding": "base64"}
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr("cs2_clip_organizer.system_utils._github_api_json", fake_api)

    result = apply_github_update(repo_dir=tmp_path, github_repo="owner/repo", github_branch="main")
    assert result["updated"] is True
    assert result["method"] == "github_api"
    assert sorted(result["updated_files"]) == ["app.py", "nested/added.py"]
    # Unchanged file blob must NOT have been fetched; path traversal must be ignored
    assert sorted(fetched_blobs) == sorted([new_sha, added_sha])
    assert (tmp_path / "unchanged.py").read_bytes() == unchanged_bytes
    assert (tmp_path / "app.py").read_bytes() == new_bytes
    assert (tmp_path / "nested" / "added.py").read_bytes() == added_bytes
    assert not (tmp_path.parent / "outside_escape.txt").exists()


def test_api_check_and_apply_update_routes(tmp_path: Path, monkeypatch):
    app = create_app(data_dir=tmp_path / "data", start_watcher=False)
    client = TestClient(app)

    # Save a custom github_token into config and confirm it is forwarded
    cfg = client.get("/api/config").json()
    cfg["github_token"] = "ghp_test_token_123"
    r_put = client.put("/api/config", json=cfg)
    assert r_put.status_code == 200

    seen_check: dict[str, str] = {}
    seen_apply: dict[str, str] = {}

    def fake_check(**kwargs):
        seen_check.update(kwargs)
        return {
            "update_available": True,
            "changed_count": 1,
            "changed_files": [{"path": "app.py", "sha": "abc", "status": "modified"}],
            "message": "Update available (abc1234): 1 file(s) changed on GitHub (app.py).",
        }

    def fake_apply(**kwargs):
        seen_apply.update(kwargs)
        return {
            "updated": True,
            "method": "github_api",
            "updated_files": ["app.py"],
            "message": "Updated 1 file(s) from GitHub (abc1234)!",
        }

    monkeypatch.setattr("cs2_clip_organizer.server.check_for_updates", fake_check)
    monkeypatch.setattr("cs2_clip_organizer.server.apply_github_update", fake_apply)

    r_check = client.get("/api/system/check-update")
    assert r_check.status_code == 200
    assert r_check.json()["update_available"] is True
    assert seen_check["github_token"] == "ghp_test_token_123"
    assert seen_check["github_repo"] == "UmarAfzal1337/cs2-clip-organizer"

    r_apply = client.post("/api/system/apply-update")
    assert r_apply.status_code == 200
    assert r_apply.json()["updated"] is True
    assert seen_apply["github_token"] == "ghp_test_token_123"


