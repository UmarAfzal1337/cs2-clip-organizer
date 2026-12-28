"""Tests for Clip Gallery, thumbnails, Range streaming, lossless trim, ratings/tags, quarantine, duplicates, retry & updater."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cs2_clip_organizer.clip_library import (
    ClipLibraryIndex,
    infer_metadata_from_filename,
    normalize_special_tags,
)
from cs2_clip_organizer.file_organizer import FileOrganizer, build_clip_filename
from cs2_clip_organizer.media_utils import (
    find_duplicate_clips,
    find_ffmpeg_executable,
    get_or_create_thumbnail,
    trim_video_lossless,
)
from cs2_clip_organizer.models import ClipMetadata
from cs2_clip_organizer.server import create_app
from cs2_clip_organizer.video_analyzer import HAS_OPENCV, parse_gemini_clip_response


def _make_sample_mp4(path: Path, frames: int = 40, fps: int = 10) -> None:
    import cv2
    import numpy as np

    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (640, 360))
    assert writer.isOpened()
    for i in range(frames):
        frame = np.full((360, 640, 3), (30 + (i * 4) % 180, 60, 90), dtype=np.uint8)
        writer.write(frame)
    writer.release()


def test_gemini_parser_extracts_rating_tags_and_social_title():
    raw = """{
      "map_name": "de_mirage",
      "kills": 4,
      "headshots": 3,
      "weapon": "AWP",
      "weapons": ["AWP"],
      "clutch": "1v3Clutch",
      "tags": ["no scope", "Wallbang", "collat"],
      "rating": 9,
      "social_title": "Insane 1v3 AWP NoScope Clutch on Mirage! #cs2 #mirage #awp",
      "confidence": 0.96,
      "notes": "Crazy 1v3 AWP clutch with noscope finish"
    }"""
    meta = parse_gemini_clip_response(raw, clip_date="2026-12-27")
    assert meta.rating == 9
    assert meta.tags == ["NoScope", "Wallbang", "Collateral"]
    assert "NoScope Clutch on Mirage" in meta.social_title
    assert normalize_special_tags(["1tap", "jump shot"]) == ["OneTap", "Airshot"]


def test_zero_kill_quarantine_best_highlights_and_tokens(tmp_path: Path):
    org = FileOrganizer(data_dir=tmp_path / "data")
    src_dir = tmp_path / "raw"
    out_dir = tmp_path / "out"
    src_dir.mkdir()

    # 1. 0-kill clip gets routed to _0K_Review/
    zero_clip = src_dir / "accident.mp4"
    zero_clip.write_bytes(b"0k")
    meta_0k = ClipMetadata(map_name="Dust2", kills=0, date="2026-12-27", rating=2)
    e0 = org.apply_operation(
        zero_clip,
        meta_0k,
        mode="move",
        output_dir=str(out_dir),
        group_by_map=True,
        quarantine_zero_kill_clips=True,
        quarantine_folder_name="_0K_Review",
    )
    assert Path(e0.dest_path).parent == out_dir / "_0K_Review"

    # 2. High-rated 9/10 highlight gets routed to Best_Highlights/Mirage/
    best_clip = src_dir / "ace.mp4"
    best_clip.write_bytes(b"ace")
    meta_best = ClipMetadata(
        map_name="Mirage",
        kills=5,
        weapon="AWP",
        date="2026-12-27",
        clutch="1v3Clutch",
        rating=9,
        tags=["NoScope", "Flick"],
    )
    rendered = build_clip_filename(
        meta_best,
        ".mp4",
        template="{date}_{map}_{kills}_{weapon}_{rating}_{tags}",
    )
    assert rendered == "2026-12-27_Mirage_Ace_AWP_9of10_NoScope_Flick.mp4"

    e1 = org.apply_operation(
        best_clip,
        meta_best,
        mode="move",
        output_dir=str(out_dir),
        group_by_map=True,
        route_best_highlights=True,
        best_highlights_min_rating=8,
        best_highlights_folder_name="Best_Highlights",
    )
    assert Path(e1.dest_path).parent == out_dir / "Best_Highlights" / "Mirage"


def test_clip_library_index_and_filename_inference(tmp_path: Path):
    clip = tmp_path / "2026-12-27_Inferno_4K_AK47_1v2Clutch_9of10_Wallbang.mp4"
    clip.write_bytes(b"data")

    inferred = infer_metadata_from_filename(clip)
    assert inferred.map_name == "Inferno"
    assert inferred.kills == 4
    assert inferred.weapon == "AK47"
    assert inferred.clutch == "1v2Clutch"
    assert inferred.rating == 9
    assert "Wallbang" in inferred.tags

    idx = ClipLibraryIndex(data_dir=tmp_path / "data")
    resolved = idx.resolve_metadata(clip)
    assert "#cs2" in resolved.social_title


@pytest.mark.skipif(not HAS_OPENCV, reason="OpenCV not installed")
def test_gallery_thumbnails_range_streaming_and_lossless_trim(tmp_path: Path):
    clips_dir = tmp_path / "clips"
    clips_dir.mkdir()
    clip_path = clips_dir / "2026-12-27_Mirage_4K_AK47.mp4"
    _make_sample_mp4(clip_path, frames=40, fps=10)  # 4.0 seconds

    # Thumbnail generation
    thumb = get_or_create_thumbnail(clip_path, tmp_path / "thumbs")
    assert thumb is not None and thumb.exists() and thumb.stat().st_size > 100

    app = create_app(data_dir=tmp_path / "data", start_watcher=False)
    client = TestClient(app)

    # Library list
    lib_resp = client.post("/api/library/list", json={"folder_path": str(clips_dir), "recursive": True})
    assert lib_resp.status_code == 200
    assert lib_resp.json()["count"] == 1
    item = lib_resp.json()["clips"][0]
    assert item["metadata"]["map_name"] == "Mirage"
    assert item["metadata"]["kills"] == 4

    # Thumbnail endpoint
    t_resp = client.get(item["thumbnail_url"])
    assert t_resp.status_code == 200
    assert t_resp.headers["content-type"].startswith("image/jpeg")

    # HTTP Range video streaming (206 Partial Content)
    s_resp = client.get(item["stream_url"], headers={"Range": "bytes=0-1023"})
    assert s_resp.status_code == 206
    assert s_resp.headers["content-range"].startswith("bytes 0-1023/")
    assert len(s_resp.content) == 1024

    # Lossless FFmpeg trim (if ffmpeg or imageio-ffmpeg is present)
    if find_ffmpeg_executable():
        trim_resp = client.post(
            "/api/media/trim",
            json={"path": str(clip_path), "start_sec": 0.5, "end_sec": 2.5, "replace_original": False},
        )
        assert trim_resp.status_code == 200
        trimmed = Path(trim_resp.json()["output_path"])
        assert trimmed.exists() and trimmed.name.endswith("_trimmed.mp4")


def test_duplicate_detector_exact_and_cross_recorder_overlap(tmp_path: Path):
    nv_dir = tmp_path / "NVIDIA"
    medal_dir = tmp_path / "Medal"
    nv_dir.mkdir()
    medal_dir.mkdir()

    # Exact duplicate pair
    a = nv_dir / "Counter-Strike 2 2026.12.27 - 14.00.00.01.DVR.mp4"
    b = nv_dir / "Counter-Strike 2 2026.12.27 - 14.00.00.01.DVR_copy.mp4"
    payload = b"x" * 20000
    a.write_bytes(payload)
    b.write_bytes(payload)

    # Same-round NVIDIA + Medal overlap (25 seconds apart, different file sizes)
    nv_play = nv_dir / "Counter-Strike 2 2026.12.27 - 16.30.10.01.DVR.mp4"
    medal_play = medal_dir / "MedalTVCounterStrike220261227163035.mp4"
    nv_play.write_bytes(b"n" * 40000)
    medal_play.write_bytes(b"m" * 18000)

    res = find_duplicate_clips([nv_dir, medal_dir], overlap_window_seconds=90.0)
    assert res["scanned_files"] == 4
    assert res["duplicate_groups_count"] == 2
    kinds = {g["kind"] for g in res["groups"]}
    assert kinds == {"exact", "overlap"}


def test_reanalyze_one_watcher_pause_and_update_check_endpoints(tmp_path: Path):
    clips_dir = tmp_path / "clips"
    clips_dir.mkdir()
    clip = clips_dir / "Counter-Strike 2 2026.12.27 - 19.00.00.01.DVR.mp4"
    clip.write_bytes(b"placeholder")

    app = create_app(data_dir=tmp_path / "data", start_watcher=False)
    client = TestClient(app)

    # Per-clip retry endpoint
    retry = client.post(
        "/api/batch/reanalyze-one",
        json={"source_path": str(clip), "engine": "offline", "speed_preset": "thorough"},
    )
    assert retry.status_code == 200
    assert retry.json()["original_filename"] == clip.name
    assert retry.json()["metadata"]["date"] == "2026-12-27"

    # Pause & resume live watcher
    p1 = client.post("/api/watcher/toggle-pause")
    assert p1.status_code == 200 and p1.json()["paused"] is True
    p2 = client.post("/api/watcher/toggle-pause")
    assert p2.status_code == 200 and p2.json()["paused"] is False

    # Update check endpoint returns structured JSON cleanly
    upd = client.get("/api/system/check-update")
    assert upd.status_code == 200
    assert "update_available" in upd.json()
