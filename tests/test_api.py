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
    assert "CS2 Clip Organizer" in r.text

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
    assert '"CS2 Clip Organizer"' in cfg_resp.text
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
