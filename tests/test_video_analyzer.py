"""Tests for VideoAnalyzer: offline OpenCV red-bordered killfeed detector & Gemini JSON parser."""

from __future__ import annotations

from pathlib import Path

import pytest

from cs2_clip_organizer.video_analyzer import (
    HAS_OPENCV,
    VideoAnalyzer,
    parse_gemini_clip_response,
    probe_video_duration,
)


def test_parse_gemini_clip_response_normalizes_fields():
    raw = """```json
    {
      "map_name": "de_ancient",
      "kills": 4,
      "headshots": 3,
      "weapon": "Desert Eagle",
      "weapons": ["Desert Eagle", "AK-47"],
      "clutch": "1v3",
      "confidence": 0.94,
      "notes": "4K on Ancient A site with Deagle 1v3 clutch"
    }
    ```"""
    meta = parse_gemini_clip_response(raw, clip_date="2026-12-25")
    assert meta.map_name == "Ancient"
    assert meta.kills == 4
    assert meta.headshots == 3
    assert meta.weapon == "Deagle"
    assert meta.weapons == ["Deagle", "AK47"]
    assert meta.clutch == "1v3Clutch"
    assert meta.source == "gemini"
    assert meta.date == "2026-12-25"


@pytest.mark.skipif(not HAS_OPENCV, reason="OpenCV not installed")
def test_offline_analyzer_detects_synthetic_cs2_red_killfeed_boxes(tmp_path: Path):
    import cv2
    import numpy as np

    video_path = tmp_path / "Counter-Strike 2 2026.12.25 - 20.10.00.01.DVR.mp4"
    width, height, fps = 1280, 720, 10
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(video_path), fourcc, fps, (width, height))
    assert writer.isOpened()

    def draw_killfeed_box(img, slot_idx: int) -> None:
        # Top-right killfeed box with bright red border and dark translucent interior (BGR)
        x1, x2 = 920, 1255
        y1 = 42 + slot_idx * 36
        y2 = y1 + 26
        cv2.rectangle(img, (x1, y1), (x2, y2), (18, 22, 28), thickness=-1)
        cv2.rectangle(img, (x1, y1), (x2, y2), (25, 30, 235), thickness=2)

    # 8 seconds (80 frames): 0 kills -> 1 kill -> 2 kills -> 3 kills
    for f in range(80):
        frame = np.full((height, width, 3), 45, dtype=np.uint8)
        if f >= 15:
            draw_killfeed_box(frame, 0)
        if f >= 35:
            draw_killfeed_box(frame, 1)
        if f >= 55:
            draw_killfeed_box(frame, 2)
        writer.write(frame)
    writer.release()

    duration = probe_video_duration(video_path)
    assert duration is not None and 7.0 <= duration <= 9.0

    analyzer = VideoAnalyzer(gemini_api_key="")
    meta = analyzer.analyze(video_path, engine="offline")
    assert meta.source == "offline"
    assert meta.kills == 3
    assert meta.date == "2026-12-25"


def test_config_auto_migrates_retired_gemini_model(tmp_path: Path):
    import json
    from cs2_clip_organizer.config import ConfigManager

    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({"gemini_model": "gemini-2.5-flash"}), encoding="utf-8")

    mgr = ConfigManager(data_dir=tmp_path)
    assert mgr.config.gemini_model == "gemini-helium"
    # Saved back to disk so future loads stay migrated
    persisted = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert persisted["gemini_model"] == "gemini-helium"


def test_gemini_analyzer_falls_back_on_retired_model_error(tmp_path: Path, monkeypatch):
    clip = tmp_path / "clip_2026-12-25.mp4"
    clip.write_bytes(b"fake")

    called_models: list[str] = []

    class FakeModels:
        def generate_content(self, *, model, contents, config):
            called_models.append(model)
            if model == "gemini-2.5-flash":
                raise RuntimeError("404 NOT_FOUND: models/gemini-2.5-flash is no longer available")

            class Resp:
                text = '{"map_name": "Mirage", "kills": 4, "headshots": 2, "weapon": "AK47", "weapons": ["AK47"], "clutch": "1v2Clutch", "confidence": 0.95, "notes": "4K Mirage"}'

            return Resp()

    class FakeClient:
        def __init__(self, api_key):
            self.models = FakeModels()

    class FakePart:
        @staticmethod
        def from_bytes(data, mime_type):
            return {"data": data, "mime_type": mime_type}

    class FakeTypes:
        Part = FakePart
        GenerateContentConfig = lambda **kw: kw

    monkeypatch.setattr("cs2_clip_organizer.video_analyzer.genai", type("M", (), {"Client": FakeClient}))
    monkeypatch.setattr("cs2_clip_organizer.video_analyzer.genai_types", FakeTypes)
    monkeypatch.setattr(
        VideoAnalyzer,
        "_extract_fast_hud_payload",
        lambda self, p, cancel_event=None: [("Full scene frame:", b"jpg")],
    )

    analyzer = VideoAnalyzer(gemini_api_key="test-key", gemini_model="gemini-2.5-flash")
    meta = analyzer.analyze_with_gemini(clip, speed_preset="fast")

    assert called_models == ["gemini-2.5-flash", "gemini-helium"]
    assert meta.map_name == "Mirage"
    assert meta.kills == 4
    assert meta.clutch == "1v2Clutch"
    assert "[gemini-helium]" in meta.notes


@pytest.mark.skipif(not HAS_OPENCV, reason="OpenCV not installed")
def test_fast_hud_contact_sheet_extractor_produces_compact_images(tmp_path: Path):
    import cv2
    import numpy as np

    video_path = tmp_path / "fast_test.mp4"
    writer = cv2.VideoWriter(str(video_path), cv2.VideoWriter_fourcc(*"mp4v"), 10, (1280, 720))
    for i in range(60):
        frame = np.full((720, 1280, 3), 30 + (i % 50), dtype=np.uint8)
        writer.write(frame)
    writer.release()

    analyzer = VideoAnalyzer(gemini_api_key="dummy")
    parts = analyzer._extract_fast_hud_payload(video_path)
    # 2 full scene frames + 1 or 2 stitched HUD contact sheets = 3..4 compact images total
    assert 3 <= len(parts) <= 4
    assert any("Full scene frame" in caption for caption, _ in parts)
    assert any("top-HUD contact strip" in caption for caption, _ in parts)


