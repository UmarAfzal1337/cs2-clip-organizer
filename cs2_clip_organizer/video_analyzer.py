"""Backlog clip analyzer: Gemini Vision AI (primary) + Offline OpenCV killfeed detector (fallback)."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from .cs2_constants import (
    KNOWN_MAPS_LIST,
    MAP_DISPLAY_NAMES,
    WEAPON_DISPLAY_NAMES,
    format_clutch_label,
    normalize_map_name,
    normalize_weapon_name,
)
from .file_organizer import extract_date_from_file
from .models import AnalyzerEngine, ClipMetadata

try:
    import cv2  # type: ignore
    import numpy as np  # type: ignore

    HAS_OPENCV = True
except ImportError:
    cv2 = None  # type: ignore
    np = None  # type: ignore
    HAS_OPENCV = False

try:
    from google import genai  # type: ignore
    from google.genai import types as genai_types  # type: ignore

    HAS_GENAI = True
except ImportError:
    genai = None  # type: ignore
    genai_types = None  # type: ignore
    HAS_GENAI = False


def probe_video_duration(video_path: Path) -> float | None:
    """Return video duration in seconds using OpenCV, falling back to ffprobe."""
    if HAS_OPENCV:
        cap = cv2.VideoCapture(str(video_path))
        try:
            if cap.isOpened():
                fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
                frame_count = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0
                if fps > 0 and frame_count > 0:
                    return round(float(frame_count / fps), 2)
        finally:
            cap.release()

    try:
        out = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(video_path),
            ],
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
        val = float(out.decode("utf-8").strip())
        if val > 0:
            return round(val, 2)
    except Exception:
        pass
    return None


def _detect_red_killfeed_boxes(frame: Any) -> list[tuple[int, int, int, int]]:
    """
    Detect CS2 POV player's own kills in the top-right killfeed.
    In CS2, kills made by the local/POV player are highlighted with a bright red border
    around the killfeed row in the top-right corner of the screen.
    Returns list of bounding boxes (x, y, w, h) sorted top-to-bottom.
    """
    if not HAS_OPENCV or frame is None:
        return []

    h, w = frame.shape[:2]
    if h < 120 or w < 200:
        return []

    # Top-right killfeed ROI: top 42%, right 48%
    roi_x = int(w * 0.52)
    roi_y = 0
    roi_w = w - roi_x
    roi_h = int(h * 0.42)
    roi = frame[roi_y : roi_y + roi_h, roi_x : roi_x + roi_w]

    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    # CS2 killfeed red border spans hue [0..10] and [168..180] with strong saturation & value
    mask1 = cv2.inRange(hsv, np.array([0, 125, 110]), np.array([10, 255, 255]))
    mask2 = cv2.inRange(hsv, np.array([168, 125, 110]), np.array([180, 255, 255]))
    red_mask = cv2.bitwise_or(mask1, mask2)

    # Slightly dilate horizontally to connect thin 1-2px border lines
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 3))
    closed = cv2.morphologyEx(red_mask, cv2.MORPH_CLOSE, kernel)

    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes: list[tuple[int, int, int, int]] = []

    min_box_w = max(55, int(w * 0.06))
    max_box_w = int(w * 0.46)
    min_box_h = max(12, int(h * 0.015))
    max_box_h = max(48, int(h * 0.075))

    for cnt in contours:
        x, y, bw, bh = cv2.boundingRect(cnt)
        if not (min_box_w <= bw <= max_box_w and min_box_h <= bh <= max_box_h):
            continue
        aspect = bw / max(bh, 1)
        if aspect < 2.2 or aspect > 22.0:
            continue

        # Verify border-like geometry: perimeter pixels have strong red density,
        # while the interior is mostly dark/text (not a solid red wall/explosion)
        patch = red_mask[y : y + bh, x : x + bw]
        border_thickness = max(2, min(4, bh // 4))
        top_edge = patch[:border_thickness, :]
        bottom_edge = patch[bh - border_thickness :, :]
        left_edge = patch[:, :border_thickness]
        right_edge = patch[:, bw - border_thickness :]

        edge_ratios = [
            float(np.count_nonzero(top_edge)) / max(top_edge.size, 1),
            float(np.count_nonzero(bottom_edge)) / max(bottom_edge.size, 1),
            float(np.count_nonzero(left_edge)) / max(left_edge.size, 1),
            float(np.count_nonzero(right_edge)) / max(right_edge.size, 1),
        ]
        if sum(1 for r in edge_ratios if r >= 0.25) < 3:
            continue

        if bh > border_thickness * 2 + 2 and bw > border_thickness * 2 + 2:
            interior = patch[
                border_thickness : bh - border_thickness,
                border_thickness : bw - border_thickness,
            ]
            interior_red_ratio = float(np.count_nonzero(interior)) / max(interior.size, 1)
            if interior_red_ratio > 0.45:
                continue

        boxes.append((roi_x + x, roi_y + y, bw, bh))

    # Deduplicate overlapping boxes & sort top-to-bottom
    boxes.sort(key=lambda b: b[1])
    merged: list[tuple[int, int, int, int]] = []
    for box in boxes:
        if not merged or abs(box[1] - merged[-1][1]) > max(8, int(h * 0.012)):
            merged.append(box)
    return merged


def _hint_from_filename(video_path: Path) -> tuple[str, str]:
    """Check if the existing filename already contains a map or weapon hint."""
    stem_low = video_path.stem.lower()
    found_map = ""
    for raw_map, display in MAP_DISPLAY_NAMES.items():
        if raw_map in stem_low or display.lower() in stem_low:
            found_map = display
            break

    found_weapon = ""
    for raw_w, display in WEAPON_DISPLAY_NAMES.items():
        token = raw_w.replace("weapon_", "")
        if re.search(rf"(?:^|[^a-z0-9]){re.escape(display.lower())}(?:$|[^a-z0-9])", stem_low) or (
            len(token) >= 3 and re.search(rf"(?:^|[^a-z0-9]){re.escape(token)}(?:$|[^a-z0-9])", stem_low)
        ):
            found_weapon = display
            break

    return found_map, found_weapon


def _resize_jpeg(frame: Any, max_width: int = 1024, quality: int = 82) -> bytes:
    """Resize OpenCV BGR frame and encode to JPEG bytes."""
    h, w = frame.shape[:2]
    if w > max_width:
        scale = max_width / float(w)
        frame = cv2.resize(frame, (max_width, int(h * scale)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise RuntimeError("Failed to encode frame to JPEG")
    return buf.tobytes()


DEFAULT_GEMINI_MODEL = "gemini-helium"

FALLBACK_GEMINI_MODELS: tuple[str, ...] = (
    "gemini-helium",
    "gemini-3.5-flash-lite",
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
)

RECOMMENDED_GEMINI_MODELS: list[dict[str, str]] = [
    {"id": "gemini-helium", "label": "Gemini Helium (Fast & Smart, Free/Paid — Recommended)"},
    {"id": "gemini-3.5-flash-lite", "label": "Gemini 3.5 Flash-Lite (Fastest & Lowest Cost, Free/Paid)"},
    {"id": "gemini-4-hydrogen", "label": "Gemini Hydrogen (Fast Multimodal, Free/Paid)"},
    {"id": "gemini-3.8-flash", "label": "Gemini 3.8 Flash (High Accuracy Flash)"},
    {"id": "gemini-4-neon", "label": "Gemini Neon (Frontier Reasoning — Paid Tier)"},
    {"id": "gemini-4-carbon", "label": "Gemini Carbon (Strongest Reasoning — Paid Tier)"},
]


def _is_model_unavailable_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in (
            "not found",
            "no longer available",
            "not available",
            "deprecated",
            "is not supported",
            "404",
            "model_not_found",
        )
    )


def list_available_gemini_models(api_key: str) -> list[str]:
    """Query the Gemini API for models supporting generateContent available to this API key."""
    if not api_key.strip():
        raise ValueError("Gemini API key is required to fetch available models.")
    if not HAS_GENAI:
        raise RuntimeError("google-genai package is not installed.")

    client = genai.Client(api_key=api_key.strip())
    found: list[str] = []
    for m in client.models.list():
        name = str(getattr(m, "name", "") or "")
        if name.startswith("models/"):
            name = name[len("models/") :]
        if not name or not name.startswith("gemini-"):
            continue
        # Skip specialized audio-only, embedding, TTS, live-only, or image-only endpoints
        if any(skip in name for skip in ("embedding", "tts", "live", "transcribe", "imagen", "image", "robotics", "decision")):
            continue
        actions = getattr(m, "supported_actions", None) or []
        if actions and "generateContent" not in actions:
            continue
        found.append(name)
    return sorted(set(found))


class VideoAnalyzer:
    """Analyzes existing CS2 clip files using Gemini Vision AI or offline OpenCV fallback."""

    def __init__(
        self,
        gemini_api_key: str = "",
        gemini_model: str = DEFAULT_GEMINI_MODEL,
        player_name: str = "",
        date_format: str = "%Y-%m-%d",
    ) -> None:
        self.gemini_api_key = gemini_api_key or os.environ.get("GEMINI_API_KEY", "")
        self.gemini_model = gemini_model or DEFAULT_GEMINI_MODEL
        self.player_name = player_name
        self.date_format = date_format

    @property
    def gemini_available(self) -> bool:
        return bool(self.gemini_api_key and HAS_GENAI and HAS_OPENCV)

    def analyze(
        self,
        video_path: Path,
        engine: AnalyzerEngine = "auto",
    ) -> ClipMetadata:
        """Analyze a clip using the requested engine (auto -> Gemini if configured, else offline)."""
        path = Path(video_path)
        if not path.exists():
            raise FileNotFoundError(f"Clip not found: {path}")

        if engine == "gemini":
            if not self.gemini_api_key:
                raise ValueError("Gemini API key is not configured.")
            if not HAS_GENAI:
                raise RuntimeError("google-genai package is not installed.")
            return self.analyze_with_gemini(path)

        if engine == "auto" and self.gemini_available:
            try:
                return self.analyze_with_gemini(path)
            except Exception as exc:
                fallback = self.analyze_offline(path)
                fallback.notes = f"Gemini failed ({exc}); fell back to offline analysis. {fallback.notes}"
                return fallback

        return self.analyze_offline(path)

    def analyze_offline(self, video_path: Path) -> ClipMetadata:
        """
        100% offline analysis using OpenCV red-bordered killfeed detection
        and filename/timestamp metadata extraction.
        """
        clip_date = extract_date_from_file(video_path, date_format=self.date_format)
        hint_map, hint_weapon = _hint_from_filename(video_path)

        if not HAS_OPENCV:
            return ClipMetadata(
                map_name=hint_map or "Unknown",
                kills=0,
                weapon=hint_weapon,
                date=clip_date,
                clutch="",
                source="offline",
                confidence=0.25,
                notes="OpenCV not installed; extracted date/hints from filename only.",
            )

        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            return ClipMetadata(
                map_name=hint_map or "Unknown",
                kills=0,
                weapon=hint_weapon,
                date=clip_date,
                clutch="",
                source="offline",
                confidence=0.2,
                notes="Could not decode video stream; extracted date from filename.",
            )

        try:
            fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            # Sample at ~2 frames per second
            step = max(1, int(round(fps / 2.0)))

            # Track simultaneous red-bordered killfeed rows over time.
            # Because CS2 killfeed entries stay visible ~5 seconds and stack vertically:
            # - Increases in visible red box count directly indicate new kills.
            # - Re-appearance after count drops to 0 (with >=1.5s gap) also indicates a new kill.
            counts_timeline: list[tuple[float, int]] = []
            frame_idx = 0
            while True:
                if total_frames > 0 and frame_idx >= total_frames:
                    break
                cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
                ok, frame = cap.read()
                if not ok:
                    break
                boxes = _detect_red_killfeed_boxes(frame)
                counts_timeline.append((frame_idx / max(fps, 1.0), len(boxes)))
                frame_idx += step
        finally:
            cap.release()

        # Smooth single-frame detection flickers (median of 3 if >= 3 samples)
        counts = [c for _, c in counts_timeline]
        if len(counts) >= 3:
            smoothed: list[int] = [counts[0]]
            for i in range(1, len(counts) - 1):
                triplet = sorted((counts[i - 1], counts[i], counts[i + 1]))
                smoothed.append(triplet[1])
            smoothed.append(counts[-1])
        else:
            smoothed = counts

        estimated_kills = 0
        prev = 0
        for c in smoothed:
            if c > prev:
                estimated_kills += c - prev
            prev = c

        # Sanity cap for standard 5v5 CS2 clips unless clearly higher
        if estimated_kills > 7:
            estimated_kills = min(estimated_kills, 5)

        notes_parts = [f"Offline OpenCV detected {estimated_kills} red-bordered POV kill(s)."]
        if not hint_map:
            notes_parts.append("Add a Gemini API key for automatic Map, Weapon & Clutch detection.")

        return ClipMetadata(
            map_name=hint_map or "Unknown",
            kills=estimated_kills,
            weapon=hint_weapon,
            weapons=[hint_weapon] if hint_weapon else [],
            date=clip_date,
            clutch="",
            source="offline",
            confidence=0.6 if estimated_kills > 0 else 0.35,
            notes=" ".join(notes_parts),
        )

    def _extract_gemini_frames(self, video_path: Path, max_frames: int = 16) -> list[tuple[float, bytes, bytes | None]]:
        """
        Extract evenly spaced full frames plus zoomed top-right killfeed crops
        whenever red-bordered kills are spotted.
        Returns list of (timestamp_sec, full_jpeg, optional_killfeed_crop_jpeg).
        """
        if not HAS_OPENCV:
            raise RuntimeError("OpenCV (opencv-python-headless) is required for frame extraction.")

        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            raise RuntimeError(f"Failed to open video file: {video_path}")

        extracted: list[tuple[float, bytes, bytes | None]] = []
        try:
            fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if total_frames <= 0:
                # Stream read fallback
                frames_buf = []
                while len(frames_buf) < 600:
                    ok, fr = cap.read()
                    if not ok:
                        break
                    frames_buf.append(fr)
                total_frames = len(frames_buf)
                if total_frames == 0:
                    return []
                indices = np.linspace(0, total_frames - 1, min(max_frames, total_frames), dtype=int)
                for idx in indices:
                    fr = frames_buf[int(idx)]
                    full_jpg = _resize_jpeg(fr, max_width=960)
                    extracted.append((round(float(idx) / max(fps, 1.0), 1), full_jpg, None))
                return extracted

            sample_count = min(max_frames, max(4, int((total_frames / max(fps, 1.0)) / 1.8)))
            indices = np.linspace(0, max(0, total_frames - 1), sample_count, dtype=int)

            for idx in indices:
                cap.set(cv2.CAP_PROP_POS_FRAMES, int(idx))
                ok, fr = cap.read()
                if not ok or fr is None:
                    continue
                t_sec = round(float(idx) / max(fps, 1.0), 1)
                full_jpg = _resize_jpeg(fr, max_width=960, quality=80)

                crop_jpg: bytes | None = None
                if _detect_red_killfeed_boxes(fr):
                    h, w = fr.shape[:2]
                    kf = fr[0 : int(h * 0.42), int(w * 0.50) : w]
                    crop_jpg = _resize_jpeg(kf, max_width=720, quality=88)

                extracted.append((t_sec, full_jpg, crop_jpg))
        finally:
            cap.release()

        return extracted

    def analyze_with_gemini(self, video_path: Path) -> ClipMetadata:
        """Analyze clip keyframes with Gemini Vision for Map, Kills, Weapon, and Clutch."""
        clip_date = extract_date_from_file(video_path, date_format=self.date_format)
        frames = self._extract_gemini_frames(video_path)
        if not frames:
            raise RuntimeError("No readable video frames extracted.")

        player_hint = (
            f"The POV player's in-game name is '{self.player_name}'. "
            if self.player_name.strip()
            else ""
        )
        known_maps = ", ".join(KNOWN_MAPS_LIST)

        prompt = (
            "You are an expert Counter-Strike 2 (CS2) video analyst.\n"
            "Analyze these chronological frames extracted from a single CS2 gameplay clip.\n"
            f"{player_hint}"
            "Determine:\n"
            f"1. map_name: Which CS2 map is being played (choose from: {known_maps}, or 'Unknown' if impossible to tell). Use visual environment, callout text, and the top-left radar.\n"
            "2. kills: Exact count of UNIQUE kills scored by the POV player during this clip (integer 0-5, or higher in DM). "
            "In CS2, the POV player's own kills in the top-right killfeed ALWAYS have a red outline border around the killfeed entry. "
            "Do NOT double-count the same killfeed row appearing across multiple consecutive frames.\n"
            "3. headshots: How many of those POV kills show the headshot icon in the killfeed (integer).\n"
            "4. weapon: Primary weapon used for the POV player's kills (short clean name like AK47, M4A1S, M4A4, AWP, Deagle, USPS, Glock, Scout, MP9, MAC10, Galil, FAMAS, Knife). Empty string if 0 kills.\n"
            "5. weapons: List of all distinct weapons the POV player got kills with.\n"
            "6. clutch: Look at the top-center alive-player HUD. If the POV player was the LAST alive player on their team against 1 to 5 enemies and won the clutch (or killed the remaining enemies), return '1v1Clutch', '1v2Clutch', '1v3Clutch', '1v4Clutch', or '1v5Clutch'. Otherwise return empty string ''.\n"
            "7. confidence: Float between 0.0 and 1.0.\n"
            "8. notes: One concise sentence summarizing the highlight.\n\n"
            "Respond ONLY with a valid JSON object matching those keys."
        )

        contents: list[Any] = [prompt]
        for t_sec, full_jpg, crop_jpg in frames:
            contents.append(f"Frame at {t_sec}s:")
            contents.append(genai_types.Part.from_bytes(data=full_jpg, mime_type="image/jpeg"))
            if crop_jpg:
                contents.append(f"Zoomed killfeed at {t_sec}s:")
                contents.append(genai_types.Part.from_bytes(data=crop_jpg, mime_type="image/jpeg"))

        client = genai.Client(api_key=self.gemini_api_key)
        candidate_models: list[str] = [self.gemini_model]
        for fallback_model in FALLBACK_GEMINI_MODELS:
            if fallback_model not in candidate_models:
                candidate_models.append(fallback_model)

        last_error: Exception | None = None
        response = None
        used_model = self.gemini_model
        for model_id in candidate_models:
            try:
                response = client.models.generate_content(
                    model=model_id,
                    contents=contents,
                    config=genai_types.GenerateContentConfig(
                        response_mime_type="application/json",
                    ),
                )
                used_model = model_id
                break
            except Exception as exc:
                last_error = exc
                if _is_model_unavailable_error(exc):
                    continue
                raise

        if response is None:
            raise last_error or RuntimeError("No supported Gemini model succeeded.")

        raw_text = (response.text or "").strip()
        result = parse_gemini_clip_response(raw_text, clip_date=clip_date)
        if used_model != self.gemini_model:
            result.notes = f"[{used_model}] {result.notes}"
        return result


def parse_gemini_clip_response(raw_text: str, clip_date: str) -> ClipMetadata:
    """Parse and normalize structured JSON output from Gemini Vision."""
    # Strip markdown code fences if present
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text.strip(), flags=re.IGNORECASE)
    data = json.loads(cleaned)

    raw_weapons = data.get("weapons") or []
    norm_weapons = [normalize_weapon_name(w) for w in raw_weapons if normalize_weapon_name(w)]
    primary_weapon = normalize_weapon_name(data.get("weapon")) or (norm_weapons[0] if norm_weapons else "")

    return ClipMetadata(
        map_name=normalize_map_name(data.get("map_name")),
        kills=max(0, int(data.get("kills") or 0)),
        headshots=max(0, int(data.get("headshots") or 0)),
        weapon=primary_weapon,
        weapons=norm_weapons or ([primary_weapon] if primary_weapon else []),
        date=clip_date,
        clutch=format_clutch_label(data.get("clutch")),
        source="gemini",
        confidence=max(0.0, min(1.0, float(data.get("confidence", 0.85)))),
        notes=str(data.get("notes") or "Analyzed with Gemini Vision"),
    )
