"""Safe file renaming, copying, date extraction, and undo history engine."""

from __future__ import annotations

import json
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

from .cs2_constants import (
    format_clutch_label,
    format_kill_label,
    normalize_map_name,
    normalize_weapon_name,
)
from .models import ClipMetadata, FolderMode, HistoryEntry

# Patterns for extracting original recording dates from NVIDIA Instant Replay & Medal TV filenames
# NVIDIA: "Counter-Strike 2 2026.12.25 - 18.42.10.05.DVR.mp4"
_NVIDIA_DATE_RE = re.compile(r"(\d{4})\.(\d{2})\.(\d{2})\s*-\s*(\d{2})\.(\d{2})\.(\d{2})")
# Medal TV: "MedalTVCounterStrike220261225184210.mp4" or "20261225184210"
_COMPACT_DATE_RE = re.compile(r"(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])([01]\d|2[0-3])?([0-5]\d)?")
# ISO-like: "2026-12-25" or "2026_12_25"
_ISO_DATE_RE = re.compile(r"(20\d{2})[-_](0[1-9]|1[0-2])[-_](0[1-9]|[12]\d|3[01])")

_INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def extract_date_from_file(path: Path, date_format: str = "%Y-%m-%d") -> str:
    """Extract recording date from NVIDIA/Medal filename, falling back to file mtime."""
    name = path.stem

    m = _NVIDIA_DATE_RE.search(name)
    if m:
        dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return dt.strftime(date_format)

    m = _ISO_DATE_RE.search(name)
    if m:
        dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return dt.strftime(date_format)

    m = _COMPACT_DATE_RE.search(name)
    if m:
        dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return dt.strftime(date_format)

    try:
        mtime = path.stat().st_mtime
        return datetime.fromtimestamp(mtime).strftime(date_format)
    except OSError:
        return datetime.now().strftime(date_format)


def sanitize_filename_component(value: str) -> str:
    """Strip Windows/POSIX-illegal characters and collapse whitespace."""
    cleaned = _INVALID_FILENAME_CHARS_RE.sub("", value or "")
    cleaned = re.sub(r"\s+", "", cleaned).strip("._- ")
    return cleaned


def build_clip_filename(
    metadata: ClipMetadata,
    extension: str,
    template: str = "{date}_{map}_{kills}_{weapon}_{clutch}",
    fallback_date: str = "",
) -> str:
    """
    Render a clean, sanitized filename from template and metadata.
    Empty tokens (e.g. no clutch or unknown weapon) are cleanly removed without leaving
    dangling separators like '__' or trailing '_'.
    """
    ext = extension if extension.startswith(".") else f".{extension}"
    ext = ext.lower()

    map_label = sanitize_filename_component(normalize_map_name(metadata.map_name))
    kills_label = sanitize_filename_component(format_kill_label(metadata.kills))
    weapon_label = sanitize_filename_component(normalize_weapon_name(metadata.weapon))
    clutch_label = sanitize_filename_component(format_clutch_label(metadata.clutch))
    date_label = sanitize_filename_component(metadata.date or fallback_date or datetime.now().strftime("%Y-%m-%d"))
    hs_label = f"{metadata.headshots}HS" if metadata.headshots > 0 else ""
    round_label = f"R{metadata.round_num}" if metadata.round_num is not None and metadata.round_num > 0 else ""
    rating_label = f"{metadata.rating}of10" if 1 <= metadata.rating <= 10 else ""
    tags_label = "_".join(sanitize_filename_component(t) for t in (metadata.tags or [])[:2] if sanitize_filename_component(t))

    values = {
        "date": date_label,
        "map": map_label if map_label != "Unknown" else "UnknownMap",
        "kills": kills_label,
        "weapon": weapon_label,
        "clutch": clutch_label,
        "hs": hs_label,
        "round": round_label,
        "rating": rating_label,
        "tags": tags_label,
    }

    # Replace placeholders safely
    def _replace(match: re.Match[str]) -> str:
        key = match.group(1).strip().lower()
        return values.get(key, "")

    rendered = re.sub(r"\{([a-zA-Z0-9_]+)\}", _replace, template)
    rendered = _INVALID_FILENAME_CHARS_RE.sub("", rendered)
    # Collapse repeated separators resulting from empty tokens
    rendered = re.sub(r"[_\-\s]{2,}", "_", rendered)
    rendered = rendered.strip("._- ")

    if not rendered:
        rendered = f"{date_label}_CS2Clip"

    return f"{rendered}{ext}"


def resolve_unique_path(target_path: Path) -> Path:
    """Avoid overwriting existing clips by appending _2, _3, etc."""
    if not target_path.exists():
        return target_path

    stem = target_path.stem
    suffix = target_path.suffix
    parent = target_path.parent
    counter = 2
    while True:
        candidate = parent / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def compute_destination_path(
    source_path: Path,
    metadata: ClipMetadata,
    mode: FolderMode = "rename",
    output_dir: str = "",
    group_by_map: bool = False,
    template: str = "{date}_{map}_{kills}_{weapon}_{clutch}",
    date_format: str = "%Y-%m-%d",
    quarantine_zero_kill_clips: bool = False,
    quarantine_folder_name: str = "_0K_Review",
    route_best_highlights: bool = False,
    best_highlights_min_rating: int = 8,
    best_highlights_folder_name: str = "Best_Highlights",
) -> Path:
    """Compute the proposed destination file path without touching disk."""
    fallback_date = extract_date_from_file(source_path, date_format=date_format)
    filename = build_clip_filename(
        metadata=metadata,
        extension=source_path.suffix or ".mp4",
        template=template,
        fallback_date=fallback_date,
    )

    if mode in {"copy", "move"} and output_dir.strip():
        base_dir = Path(output_dir).expanduser()
    else:
        base_dir = source_path.parent

    # Optional 0-Kill quarantine overrides map/best subfolders so accidental clips stay isolated
    if quarantine_zero_kill_clips and metadata.kills <= 0:
        q_name = _INVALID_FILENAME_CHARS_RE.sub("", quarantine_folder_name or "").strip(". ") or "_0K_Review"
        base_dir = base_dir / q_name
    elif route_best_highlights and metadata.rating >= best_highlights_min_rating:
        b_name = _INVALID_FILENAME_CHARS_RE.sub("", best_highlights_folder_name or "").strip(". ") or "Best_Highlights"
        base_dir = base_dir / b_name
        if group_by_map:
            map_folder = sanitize_filename_component(normalize_map_name(metadata.map_name)) or "Unknown"
            base_dir = base_dir / map_folder
    elif group_by_map:
        map_folder = sanitize_filename_component(normalize_map_name(metadata.map_name)) or "Unknown"
        base_dir = base_dir / map_folder

    candidate = base_dir / filename
    # If renaming in-place to the exact same path, return as-is
    if candidate == source_path:
        return candidate
    return resolve_unique_path(candidate)


class FileOrganizer:
    """Applies rename/copy/move operations with persistent undo history."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.history_path = self.data_dir / "history.json"
        self._history: list[HistoryEntry] = self._load_history()

    def _load_history(self) -> list[HistoryEntry]:
        if not self.history_path.exists():
            return []
        try:
            raw = json.loads(self.history_path.read_text(encoding="utf-8"))
            return [HistoryEntry.model_validate(item) for item in raw]
        except Exception:
            return []

    def _save_history(self) -> None:
        payload = [entry.model_dump() for entry in self._history[-500:]]
        self.history_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def list_history(self, limit: int = 100) -> list[HistoryEntry]:
        return list(reversed(self._history[-limit:]))

    def apply_operation(
        self,
        source_path: Path,
        metadata: ClipMetadata,
        mode: FolderMode = "rename",
        output_dir: str = "",
        group_by_map: bool = False,
        template: str = "{date}_{map}_{kills}_{weapon}_{clutch}",
        date_format: str = "%Y-%m-%d",
        folder_name: str = "",
        quarantine_zero_kill_clips: bool = False,
        quarantine_folder_name: str = "_0K_Review",
        route_best_highlights: bool = False,
        best_highlights_min_rating: int = 8,
        best_highlights_folder_name: str = "Best_Highlights",
    ) -> HistoryEntry:
        """Execute rename, copy, or move safely and record it for Undo."""
        src = Path(source_path)
        if not src.exists():
            raise FileNotFoundError(f"Source clip not found: {src}")

        dest = compute_destination_path(
            source_path=src,
            metadata=metadata,
            mode=mode,
            output_dir=output_dir,
            group_by_map=group_by_map,
            template=template,
            date_format=date_format,
            quarantine_zero_kill_clips=quarantine_zero_kill_clips,
            quarantine_folder_name=quarantine_folder_name,
            route_best_highlights=route_best_highlights,
            best_highlights_min_rating=best_highlights_min_rating,
            best_highlights_folder_name=best_highlights_folder_name,
        )
        dest.parent.mkdir(parents=True, exist_ok=True)

        if src.resolve() != dest.resolve():
            if mode == "copy":
                shutil.copy2(str(src), str(dest))
            else:
                shutil.move(str(src), str(dest))

        entry = HistoryEntry(
            id=uuid.uuid4().hex[:10],
            source_path=str(src),
            dest_path=str(dest),
            mode=mode,
            metadata=metadata,
            undone=False,
            folder_name=folder_name,
        )
        self._history.append(entry)
        self._save_history()
        return entry

    def undo(self, entry_id: str) -> HistoryEntry:
        """Revert a previous rename, move, or copy operation."""
        target = next((e for e in self._history if e.id == entry_id), None)
        if not target:
            raise KeyError(f"History entry not found: {entry_id}")
        if target.undone:
            return target

        src = Path(target.source_path)
        dest = Path(target.dest_path)

        if target.mode == "copy":
            if dest.exists() and dest.resolve() != src.resolve():
                dest.unlink()
        else:
            if not dest.exists():
                raise FileNotFoundError(f"Cannot undo: file no longer exists at {dest}")
            src.parent.mkdir(parents=True, exist_ok=True)
            restore_path = src if not src.exists() else resolve_unique_path(src)
            shutil.move(str(dest), str(restore_path))

        target.undone = True
        self._save_history()
        return target
