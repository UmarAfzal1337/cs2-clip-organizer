"""Media utilities: cached video thumbnails, lossless FFmpeg clip trimming, and duplicate detection."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from .clip_library import ClipLibraryIndex
from .cs2_constants import VIDEO_EXTENSIONS
from .file_organizer import resolve_unique_path

try:
    import cv2  # type: ignore

    HAS_OPENCV = True
except ImportError:
    cv2 = None  # type: ignore
    HAS_OPENCV = False

_NVIDIA_TS_RE = re.compile(r"(\d{4})\.(\d{2})\.(\d{2})\s*-\s*(\d{2})\.(\d{2})\.(\d{2})")
_MEDAL_TS_RE = re.compile(r"(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])([01]\d|2[0-3])([0-5]\d)([0-5]\d)")


def find_ffmpeg_executable() -> str | None:
    """Locate ffmpeg on PATH, falling back to bundled imageio-ffmpeg if installed."""
    sys_ffmpeg = shutil.which("ffmpeg")
    if sys_ffmpeg:
        return sys_ffmpeg
    try:
        import imageio_ffmpeg  # type: ignore

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            return exe
    except Exception:
        pass
    return None


def get_or_create_thumbnail(video_path: Path, thumb_cache_dir: Path, width: int = 480) -> Path | None:
    """Extract and cache a JPEG thumbnail ~40% into the clip for fast Clip Gallery rendering."""
    src = Path(video_path)
    if not src.exists() or not HAS_OPENCV:
        return None

    thumb_cache_dir.mkdir(parents=True, exist_ok=True)
    try:
        st = src.stat()
    except OSError:
        return None

    digest = hashlib.sha1(f"{src.resolve()}|{st.st_size}|{st.st_mtime_ns}|{width}".encode()).hexdigest()[:16]
    thumb_path = thumb_cache_dir / f"{digest}.jpg"
    if thumb_path.exists() and thumb_path.stat().st_size > 0:
        return thumb_path

    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        return None
    try:
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total_frames > 5:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(total_frames * 0.4))
        ok, frame = cap.read()
        if not ok or frame is None:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = cap.read()
        if not ok or frame is None:
            return None

        h, w = frame.shape[:2]
        if w > width:
            scale = width / float(w)
            frame = cv2.resize(frame, (width, max(1, int(h * scale))), interpolation=cv2.INTER_AREA)

        ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
        if not ok:
            return None
        thumb_path.write_bytes(encoded.tobytes())
        return thumb_path
    finally:
        cap.release()


def trim_video_lossless(
    video_path: Path,
    start_sec: float,
    end_sec: float,
    replace_original: bool = False,
) -> Path:
    """
    Perform an instant lossless clip trim using FFmpeg stream copy (-c copy).
    Creates `<stem>_trimmed<ext>` or replaces the original file atomically when `replace_original=True`.
    """
    src = Path(video_path)
    if not src.exists():
        raise FileNotFoundError(f"Clip not found: {src}")

    start = max(0.0, float(start_sec))
    end = float(end_sec)
    if end <= start + 0.25:
        raise ValueError("End time must be at least 0.25s after Start time.")

    ffmpeg = find_ffmpeg_executable()
    if not ffmpeg:
        raise RuntimeError(
            "FFmpeg was not found. Install FFmpeg or run 'pip install imageio-ffmpeg' to enable instant lossless trimming."
        )

    duration = end - start
    if replace_original:
        tmp_out = resolve_unique_path(src.with_name(f".{src.stem}_trimtmp{src.suffix}"))
        target_out = tmp_out
    else:
        target_out = resolve_unique_path(src.with_name(f"{src.stem}_trimmed{src.suffix}"))

    cmd = [
        ffmpeg,
        "-y",
        "-ss",
        f"{start:.3f}",
        "-i",
        str(src),
        "-t",
        f"{duration:.3f}",
        "-c",
        "copy",
        "-avoid_negative_ts",
        "make_zero",
        str(target_out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0 or not target_out.exists() or target_out.stat().st_size == 0:
        if target_out.exists():
            try:
                target_out.unlink()
            except OSError:
                pass
        err_tail = (proc.stderr or "").strip().splitlines()[-3:]
        raise RuntimeError(f"FFmpeg trim failed: {' | '.join(err_tail) or 'unknown error'}")

    if replace_original:
        shutil.move(str(target_out), str(src))
        return src
    return target_out


def _partial_file_hash(path: Path, chunk_size: int = 65536) -> str:
    """Fast SHA-256 fingerprint of file size + first 64KB + last 64KB."""
    st = path.stat()
    h = hashlib.sha256()
    h.update(str(st.st_size).encode())
    with path.open("rb") as f:
        h.update(f.read(chunk_size))
        if st.st_size > chunk_size * 2:
            f.seek(st.st_size - chunk_size)
            h.update(f.read(chunk_size))
    return h.hexdigest()


def _extract_recording_epoch(path: Path) -> float:
    """Extract precise recording Unix timestamp from NVIDIA/Medal filename, falling back to mtime."""
    stem = path.stem
    m = _NVIDIA_TS_RE.search(stem)
    if m:
        try:
            dt = datetime(
                int(m.group(1)),
                int(m.group(2)),
                int(m.group(3)),
                int(m.group(4)),
                int(m.group(5)),
                int(m.group(6)),
            )
            return dt.timestamp()
        except ValueError:
            pass

    m = _MEDAL_TS_RE.search(stem)
    if m:
        try:
            dt = datetime(
                int(m.group(1)),
                int(m.group(2)),
                int(m.group(3)),
                int(m.group(4)),
                int(m.group(5)),
                int(m.group(6)),
            )
            return dt.timestamp()
        except ValueError:
            pass

    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _detect_recorder_source(path: Path) -> str:
    low = str(path).lower()
    if "medal" in low:
        return "Medal TV"
    if ".dvr" in path.name.lower() or "nvidia" in low:
        return "NVIDIA"
    return path.parent.name or "Local"


def find_duplicate_clips(
    folders: list[Path],
    library_index: ClipLibraryIndex | None = None,
    overlap_window_seconds: float = 90.0,
) -> dict[str, Any]:
    """
    Scan folders for duplicate clips:
      1. Exact byte duplicates (identical size + partial SHA-256 hash)
      2. Cross-recorder / same-round overlaps (recorded within +/- 90 seconds of each other,
         e.g. NVIDIA Instant Replay + Medal TV saving the same play)
    """
    seen_paths: set[str] = set()
    files: list[dict[str, Any]] = []

    for folder in folders:
        if not folder.exists() or not folder.is_dir():
            continue
        for entry in folder.rglob("*"):
            if not entry.is_file() or entry.suffix.lower() not in VIDEO_EXTENSIONS:
                continue
            try:
                resolved = str(entry.resolve())
                if resolved in seen_paths:
                    continue
                seen_paths.add(resolved)
                st = entry.stat()
            except OSError:
                continue

            meta = library_index.resolve_metadata(entry) if library_index else None
            files.append(
                {
                    "path": resolved,
                    "filename": entry.name,
                    "folder": str(entry.parent),
                    "size_bytes": st.st_size,
                    "size_mb": round(st.st_size / (1024 * 1024), 2),
                    "epoch": _extract_recording_epoch(entry),
                    "recorder": _detect_recorder_source(entry),
                    "map_name": meta.map_name if meta else "Unknown",
                    "kills": meta.kills if meta else 0,
                }
            )

    groups: list[dict[str, Any]] = []
    grouped_paths: set[str] = set()

    # Pass 1: Exact byte duplicates
    by_size: dict[int, list[dict[str, Any]]] = {}
    for f in files:
        by_size.setdefault(f["size_bytes"], []).append(f)

    for size_val, bucket in by_size.items():
        if len(bucket) < 2 or size_val == 0:
            continue
        by_hash: dict[str, list[dict[str, Any]]] = {}
        for item in bucket:
            try:
                fh = _partial_file_hash(Path(item["path"]))
                by_hash.setdefault(fh, []).append(item)
            except OSError:
                continue
        for items in by_hash.values():
            if len(items) >= 2:
                items.sort(key=lambda x: x["path"])
                reclaim = sum(i["size_bytes"] for i in items[1:])
                groups.append(
                    {
                        "reason": "Exact duplicate file",
                        "kind": "exact",
                        "reclaimable_mb": round(reclaim / (1024 * 1024), 2),
                        "clips": items,
                    }
                )
                for i in items:
                    grouped_paths.add(i["path"])

    # Pass 2: Same-round / NVIDIA + Medal timestamp overlap
    remaining = [f for f in files if f["path"] not in grouped_paths and f["epoch"] > 0]
    remaining.sort(key=lambda x: x["epoch"])

    idx = 0
    while idx < len(remaining):
        cluster = [remaining[idx]]
        j = idx + 1
        while j < len(remaining) and abs(remaining[j]["epoch"] - cluster[0]["epoch"]) <= overlap_window_seconds:
            # Group if different recorders/folders OR same known map/kills within the overlap window
            a, b = cluster[0], remaining[j]
            diff_source = (a["recorder"] != b["recorder"]) or (a["folder"] != b["folder"])
            same_play = (
                a["map_name"] != "Unknown"
                and a["map_name"] == b["map_name"]
                and (a["kills"] == b["kills"] or a["kills"] == 0 or b["kills"] == 0)
            )
            if diff_source or same_play:
                cluster.append(b)
            j += 1

        if len(cluster) >= 2:
            # Sort largest/highest quality first (suggest keeping first, deleting smaller dupes)
            cluster.sort(key=lambda x: x["size_bytes"], reverse=True)
            reclaim = sum(c["size_bytes"] for c in cluster[1:])
            recorders = sorted({c["recorder"] for c in cluster})
            reason = (
                f"Same-round overlap ({' + '.join(recorders)}, within {int(overlap_window_seconds)}s)"
                if len(recorders) > 1
                else f"Possible duplicate clip (recorded within {int(overlap_window_seconds)}s)"
            )
            groups.append(
                {
                    "reason": reason,
                    "kind": "overlap",
                    "reclaimable_mb": round(reclaim / (1024 * 1024), 2),
                    "clips": cluster,
                }
            )
            idx = j
        else:
            idx += 1

    total_reclaim_mb = round(sum(g["reclaimable_mb"] for g in groups), 2)
    return {
        "scanned_files": len(files),
        "duplicate_groups_count": len(groups),
        "total_reclaimable_mb": total_reclaim_mb,
        "groups": groups,
    }
