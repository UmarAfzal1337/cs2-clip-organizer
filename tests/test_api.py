"""End-to-end API tests covering GSI, simulation, batch scan/analyze/apply, and undo."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from cs2_clip_organizer.server import create_app


def test_end_to_end_gsi_and_batch_workflow(tmp_path: Path):
    data_dir = tmp_path / "app_data"
    clips_dir = tmp_path / "clips"
    out_dir = tmp_path / "organized"
    clips_dir.mkdir()

    # Create a sample clip file
    sample_clip = clips_dir / "Counter-Strike 2 2026.12.25 - 15.30.00.01.DVR.mp4"
    sample_clip.write_bytes(b"not_a_real_mp4_but_valid_for_fallback_test")

    app = create_app(data_dir=data_dir, start_watcher=False)
    client = TestClient(app)

    # 1. Dashboard HTML loads
    r = client.get("/")
    assert r.status_code == 200
    assert "CS2 Clips Organizer 1.1" in r.text

    # 2. Simulate live 4K 1v2 Clutch GSI
    sim = client.post(
        "/api/gsi/simulate",
        json={"map_name": "de_mirage", "kills": 4, "weapon": "weapon_ak47", "clutch_1v": 2},
    )
    assert sim.status_code == 200
    sim_data = sim.json()
    assert sim_data["matched_metadata"]["map_name"] == "Mirage"
    assert sim_data["matched_metadata"]["kills"] == 4
    assert sim_data["matched_metadata"]["weapon"] == "AK47"
    assert sim_data["matched_metadata"]["clutch"] == "1v2Clutch"
    assert "Mirage_4K_AK47_1v2Clutch.mp4" in sim_data["preview_filename"]

    # 3. Download GSI .cfg
    cfg_resp = client.get("/api/gsi/cfg")
    assert cfg_resp.status_code == 200
    assert '"CS2 Clips Organizer 1.1"' in cfg_resp.text
    assert "/gsi" in cfg_resp.text

    # 4. Scan backlog folder
    scan = client.post("/api/batch/scan", json={"folder_path": str(clips_dir), "recursive": False})
    assert scan.status_code == 200
    assert scan.json()["count"] == 1

    # 5. Analyze backlog folder (offline mode)
    job_resp = client.post(
        "/api/batch/analyze",
        json={
            "file_paths": [str(sample_clip)],
            "engine": "offline",
            "mode": "copy",
            "output_dir": str(out_dir),
            "group_by_map": True,
        },
    )
    assert job_resp.status_code == 200
    job_id = job_resp.json()["job_id"]

    # Poll until completed
    final_job = None
    for _ in range(30):
        poll = client.get(f"/api/batch/jobs/{job_id}").json()
        if poll["status"] == "completed":
            final_job = poll
            break
        time.sleep(0.1)
    assert final_job is not None
    assert len(final_job["proposals"]) == 1

    # 6. Apply with user-edited metadata (simulating dry-run review edit)
    apply_resp = client.post(
        "/api/batch/apply",
        json={
            "items": [
                {
                    "source_path": str(sample_clip),
                    "metadata": {
                        "map_name": "Inferno",
                        "kills": 5,
                        "weapon": "AWP",
                        "date": "2026-12-25",
                        "clutch": "1v3Clutch",
                        "source": "manual",
                    },
                    "mode": "copy",
                    "output_dir": str(out_dir),
                    "group_by_map": True,
                }
            ]
        },
    )
    assert apply_resp.status_code == 200
    applied = apply_resp.json()["applied"]
    assert len(applied) == 1
    dest_path = Path(applied[0]["dest_path"])
    assert dest_path.exists()
    assert dest_path.name == "2026-12-25_Inferno_Ace_AWP_1v3Clutch.mp4"
    assert dest_path.parent.name == "Inferno"
    assert sample_clip.exists()  # copy mode kept original

    # 7. History & Undo
    hist = client.get("/api/history").json()["entries"]
    assert len(hist) == 1
    undo_resp = client.post(f"/api/history/{hist[0]['id']}/undo")
    assert undo_resp.status_code == 200
    assert undo_resp.json()["undone"] is True
    assert not dest_path.exists()
    assert sample_clip.exists()


def test_scan_skips_already_organized_and_cache_speeds_up_reanalysis(tmp_path: Path):
    data_dir = tmp_path / "app_data"
    clips_dir = tmp_path / "clips"
    clips_dir.mkdir()

    raw_clip = clips_dir / "Counter-Strike 2 2026.12.25 - 12.00.00.01.DVR.mp4"
    already_named = clips_dir / "2026-12-25_Mirage_4K_AK47_1v2Clutch.mp4"
    raw_clip.write_bytes(b"raw_clip")
    already_named.write_bytes(b"already_named_clip")

    app = create_app(data_dir=data_dir, start_watcher=False)
    client = TestClient(app)

    # Default skip_organized=True skips the already-organized clip
    scan_filtered = client.post(
        "/api/batch/scan",
        json={"folder_path": str(clips_dir), "skip_organized": True},
    ).json()
    assert scan_filtered["count"] == 1
    assert scan_filtered["skipped_organized_count"] == 1
    assert scan_filtered["clips"][0]["filename"] == raw_clip.name

    # skip_organized=False includes both
    scan_all = client.post(
        "/api/batch/scan",
        json={"folder_path": str(clips_dir), "skip_organized": False},
    ).json()
    assert scan_all["count"] == 2

    # Run analysis once (populates cache)
    job1_id = client.post(
        "/api/batch/analyze",
        json={"file_paths": [str(raw_clip)], "engine": "offline", "use_cache": True},
    ).json()["job_id"]
    for _ in range(30):
        j1 = client.get(f"/api/batch/jobs/{job1_id}").json()
        if j1["status"] == "completed":
            break
        time.sleep(0.05)
    assert j1["status"] == "completed"
    assert j1["cache_hits"] == 0

    # Run analysis a second time -> instant cache hit
    job2_id = client.post(
        "/api/batch/analyze",
        json={"file_paths": [str(raw_clip)], "engine": "offline", "use_cache": True},
    ).json()["job_id"]
    for _ in range(30):
        j2 = client.get(f"/api/batch/jobs/{job2_id}").json()
        if j2["status"] == "completed":
            break
        time.sleep(0.05)
    assert j2["status"] == "completed"
    assert j2["cache_hits"] == 1


def test_batch_analysis_stop_button_cancels_cleanly_and_keeps_progress(tmp_path: Path, monkeypatch):
    import threading
    from cs2_clip_organizer.models import ClipMetadata
    from cs2_clip_organizer.video_analyzer import AnalysisCancelledError, VideoAnalyzer

    data_dir = tmp_path / "app_data"
    clips_dir = tmp_path / "clips"
    clips_dir.mkdir()

    clips = []
    for i in range(6):
        p = clips_dir / f"clip_{i}.mp4"
        p.write_bytes(f"clip_{i}".encode())
        clips.append(str(p))

    first_done = threading.Event()

    def slow_analyze(self, video_path, engine="auto", speed_preset="fast", cancel_event=None):
        if Path(video_path).name == "clip_0.mp4":
            first_done.set()
            return ClipMetadata(map_name="Mirage", kills=3, weapon="AK47", date="2026-12-25", source="offline")
        # Wait up to 3s for cancel event
        if cancel_event is not None and cancel_event.wait(3.0):
            raise AnalysisCancelledError("Cancelled by user")
        return ClipMetadata(map_name="Dust2", kills=1, weapon="AWP", date="2026-12-25", source="offline")

    monkeypatch.setattr(VideoAnalyzer, "analyze", slow_analyze)

    app = create_app(data_dir=data_dir, start_watcher=False)
    client = TestClient(app)

    job_id = client.post(
        "/api/batch/analyze",
        json={
            "file_paths": clips,
            "engine": "offline",
            "concurrency": 1,
            "use_cache": False,
        },
    ).json()["job_id"]

    assert first_done.wait(3.0)
    # Wait briefly for clip_0 to register as completed, then hit Stop!
    for _ in range(30):
        cur = client.get(f"/api/batch/jobs/{job_id}").json()
        if cur["completed"] >= 1:
            break
        time.sleep(0.05)

    cancel_resp = client.post(f"/api/batch/jobs/{job_id}/cancel")
    assert cancel_resp.status_code == 200

    final_job = None
    for _ in range(40):
        poll = client.get(f"/api/batch/jobs/{job_id}").json()
        if poll["status"] in {"cancelled", "completed"}:
            final_job = poll
            break
        time.sleep(0.05)

    assert final_job is not None
    assert final_job["status"] == "cancelled"
    assert 1 <= final_job["completed"] < len(clips)
    assert len(final_job["proposals"]) == final_job["completed"]


def test_apply_async_tracks_transfer_progress(tmp_path: Path):
    data_dir = tmp_path / "app_data"
    clips_dir = tmp_path / "clips"
    out_dir = tmp_path / "out"
    clips_dir.mkdir()

    c1 = clips_dir / "raw_1.mp4"
    c2 = clips_dir / "raw_2.mp4"
    c1.write_bytes(b"video1")
    c2.write_bytes(b"video2")

    app = create_app(data_dir=data_dir, start_watcher=False)
    client = TestClient(app)

    start_resp = client.post(
        "/api/batch/apply-async",
        json={
            "items": [
                {
                    "source_path": str(c1),
                    "metadata": {"map_name": "Mirage", "kills": 3, "weapon": "AK47", "date": "2026-12-25", "source": "gemini"},
                    "mode": "copy",
                    "output_dir": str(out_dir),
                    "group_by_map": True,
                },
                {
                    "source_path": str(c2),
                    "metadata": {"map_name": "Inferno", "kills": 4, "weapon": "AWP", "date": "2026-12-25", "clutch": "1v2Clutch", "source": "gemini"},
                    "mode": "copy",
                    "output_dir": str(out_dir),
                    "group_by_map": True,
                },
            ]
        },
    )
    assert start_resp.status_code == 200
    job_id = start_resp.json()["job_id"]

    final = None
    for _ in range(40):
        poll = client.get(f"/api/batch/apply-jobs/{job_id}").json()
        if poll["status"] == "completed":
            final = poll
            break
        time.sleep(0.05)

    assert final is not None
    assert final["total"] == 2
    assert final["completed"] == 2
    assert final["applied_count"] == 2
    assert final["failed_count"] == 0
    assert set(final["applied_source_paths"]) == {str(c1), str(c2)}
    assert (out_dir / "Mirage" / "2026-12-25_Mirage_3K_AK47.mp4").exists()
    assert (out_dir / "Inferno" / "2026-12-25_Inferno_4K_AWP_1v2Clutch.mp4").exists()


def test_live_custom_output_folder_routes_live_clips(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "app_data"
    src_dir = tmp_path / "nvidia_raw"
    custom_live_out = tmp_path / "my_custom_live_clips"
    src_dir.mkdir()

    app = create_app(data_dir=data_dir, start_watcher=False)
    client = TestClient(app)

    # Configure custom live destination folder + custom watch folder via API
    cfg = client.get("/api/config").json()
    cfg["live_output_dir"] = str(custom_live_out)
    cfg["live_output_mode"] = "move"
    cfg["live_group_by_map"] = True
    cfg["watch_folders"] = [
        {
            "id": "custom-live",
            "name": "Custom Live Folder",
            "path": str(src_dir),
            "preset": "custom",
            "mode": "rename",
            "output_dir": "",
            "group_by_map": False,
            "enabled": True,
        }
    ]
    put_resp = client.put("/api/config", json=cfg)
    assert put_resp.status_code == 200
    assert put_resp.json()["live_output_dir"] == str(custom_live_out)

    # Simulate live 4K AK47 1v2 Clutch in CS2 GSI
    sim = client.post(
        "/api/gsi/simulate",
        json={"map_name": "de_mirage", "kills": 4, "weapon": "weapon_ak47", "clutch_1v": 2},
    )
    assert sim.status_code == 200

    # Trigger watcher clip processing directly with wait_for_file_ready bypassed
    clip = src_dir / "Counter-Strike 2 2026.12.25 - 21.00.00.01.DVR.mp4"
    clip.write_bytes(b"live_clip_bytes")
    monkeypatch.setattr("cs2_clip_organizer.watcher.wait_for_file_ready", lambda p: True)

    watcher = app.state.watcher
    folder_cfg = app.state.config_manager.config.watch_folders[0]
    watcher._process_new_clip(clip, folder_cfg, str(clip.resolve()))

    # Verify original was cut/moved into custom_live_out/Mirage/...
    assert not clip.exists()
    expected = custom_live_out / "Mirage" / "2026-12-25_Mirage_4K_AK47_1v2Clutch.mp4"
    assert expected.exists()



