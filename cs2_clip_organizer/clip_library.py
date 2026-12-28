"""Persistent clip library index for storing rich metadata (ratings, tags, social titles) and parsing filenames."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

from .cs2_constants import (
    KNOWN_MAPS_LIST,
    KNOWN_WEAPONS_LIST,
    format_clutch_label,
    normalize_map_name,
    normalize_weapon_name,
)
from .file_organizer import extract_date_from_file
from .models import ClipMetadata

KNOWN_SPECIAL_TAGS: list[str] = [
    "NoScope",
    "Wallbang",
    "Collateral",
    "Flick",
    "ThroughSmoke",
    "OneTap",
    "Airshot",
    "SprayTransfer",
    "NinjaDefuse",
    "Eco",
    "KnifeKill",
    "ZeusKill",
]

_KILL_TOKEN_RE = re.compile(r"(?:^|[_\-\s])(Ace|([1-9])K)(?:$|[_\-\s])", re.IGNORECASE)
_CLUTCH_TOKEN_RE = re.compile(r"(?:^|[_\-\s])((?:1v[1-5])?Clutch)(?:$|[_\-\s])", re.IGNORECASE)
_RATING_TOKEN_RE = re.compile(r"(?:^|[_\-\s])(\d{1,2})of10(?:$|[_\-\s])", re.IGNORECASE)


def normalize_special_tags(raw_tags: list[str] | None) -> list[str]:
    """Normalize special CS2 highlight tags into clean PascalCase labels."""
    if not raw_tags:
        return []
    alias_map = {t.lower(): t for t in KNOWN_SPECIAL_TAGS}
    alias_map.update(
        {
            "no scope": "NoScope",
            "no-scope": "NoScope",
            "wall bang": "Wallbang",
            "wall-bang": "Wallbang",
            "collat": "Collateral",
            "through smoke": "ThroughSmoke",
            "smoke kill": "ThroughSmoke",
            "one tap": "OneTap",
            "1tap": "OneTap",
            "air shot": "Airshot",
            "jump shot": "Airshot",
            "jumpshot": "Airshot",
            "spray transfer": "SprayTransfer",
            "ninja defuse": "NinjaDefuse",
            "knife": "KnifeKill",
            "zeus": "ZeusKill",
        }
    )
    out: list[str] = []
    seen: set[str] = set()
    for tag in raw_tags:
        cleaned = str(tag or "").strip()
        if not cleaned:
            continue
        low = cleaned.lower()
        norm = alias_map.get(low) or alias_map.get(re.sub(r"[^a-z0-9]", "", low))
        if not norm:
            # Keep short alphanumeric custom tag
            alnum = re.sub(r"[^a-zA-Z0-9]", "", cleaned)
            if not alnum or len(alnum) > 20:
                continue
            norm = alnum[0].upper() + alnum[1:]
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def infer_metadata_from_filename(video_path: Path) -> ClipMetadata:
    """Parse Map, Kills, Weapon, Clutch, Date, Rating, and Tags from an organized clip filename."""
    stem = video_path.stem
    tokens = [t for t in re.split(r"[_\-\s]+", stem) if t]
    tokens_low = [t.lower() for t in tokens]

    found_map = "Unknown"
    map_lookup = {m.lower(): m for m in KNOWN_MAPS_LIST}
    for tok in tokens_low:
        if tok in map_lookup:
            found_map = map_lookup[tok]
            break
    if found_map == "Unknown":
        # Check parent folder name (e.g. Organized/Mirage/...)
        parent_low = video_path.parent.name.lower()
        if parent_low in map_lookup:
            found_map = map_lookup[parent_low]

    found_kills = 0
    km = _KILL_TOKEN_RE.search(stem)
    if km:
        if km.group(1).lower() == "ace":
            found_kills = 5
        elif km.group(2):
            found_kills = int(km.group(2))

    found_weapon = ""
    weapon_lookup = {w.lower(): w for w in KNOWN_WEAPONS_LIST}
    for tok in tokens_low:
        if tok in weapon_lookup:
            found_weapon = weapon_lookup[tok]
            break

    found_clutch = ""
    cm = _CLUTCH_TOKEN_RE.search(stem)
    if cm:
        found_clutch = format_clutch_label(cm.group(1))

    found_rating = 0
    rm = _RATING_TOKEN_RE.search(stem)
    if rm:
        val = int(rm.group(1))
        if 1 <= val <= 10:
            found_rating = val

    found_tags: list[str] = []
    tag_lookup = {t.lower(): t for t in KNOWN_SPECIAL_TAGS}
    for tok in tokens_low:
        if tok in tag_lookup and tag_lookup[tok] not in found_tags:
            found_tags.append(tag_lookup[tok])

    date_str = extract_date_from_file(video_path)
    return ClipMetadata(
        map_name=found_map,
        kills=found_kills,
        weapon=found_weapon,
        weapons=[found_weapon] if found_weapon else [],
        date=date_str,
        clutch=found_clutch,
        rating=found_rating,
        tags=found_tags,
        source="manual",
    )


def build_default_social_title(meta: ClipMetadata) -> str:
    """Generate a clean fallback TikTok / YouTube Shorts title & hashtags when none was saved."""
    parts: list[str] = []
    if meta.clutch:
        parts.append(meta.clutch.replace("Clutch", " Clutch"))
    if meta.kills >= 5:
        parts.append("ACE")
    elif meta.kills >= 2:
        parts.append(f"{meta.kills}K")
    if meta.weapon:
        parts.append(f"with {meta.weapon}")
    if meta.map_name and meta.map_name != "Unknown":
        parts.append(f"on {meta.map_name}")

    headline = " ".join(parts).strip() or "CS2 Highlight"
    if meta.tags:
        headline = f"{headline} ({', '.join(meta.tags[:2])})"

    hashtags = ["#cs2", "#counterstrike2", "#cs2clips"]
    if meta.map_name and meta.map_name != "Unknown":
        hashtags.append(f"#{meta.map_name.lower()}")
    if meta.weapon:
        hashtags.append(f"#{meta.weapon.lower()}")
    if meta.clutch:
        hashtags.append("#clutch")
    if meta.kills >= 5:
        hashtags.append("#ace")
    return f"{headline} 🔥 {' '.join(hashtags)}"


class ClipLibraryIndex:
    """Thread-safe JSON metadata store keyed by resolved file path."""

    def __init__(self, data_dir: Path, max_entries: int = 5000) -> None:
        self.index_path = Path(data_dir) / "clip_library.json"
        self.max_entries = max_entries
        self._lock = threading.Lock()
        self._records: dict[str, dict[str, Any]] = self._load()

    def _load(self) -> dict[str, dict[str, Any]]:
        if not self.index_path.exists():
            return {}
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _save(self) -> None:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        if len(self._records) > self.max_entries:
            items = list(self._records.items())[-self.max_entries :]
            self._records = dict(items)
        self.index_path.write_text(json.dumps(self._records, indent=2), encoding="utf-8")

    @staticmethod
    def _key(path: Path) -> str:
        try:
            return str(path.resolve())
        except OSError:
            return str(path)

    def upsert(self, path: Path, metadata: ClipMetadata) -> None:
        key = self._key(path)
        meta_copy = metadata.model_copy(deep=True)
        meta_copy.map_name = normalize_map_name(meta_copy.map_name)
        meta_copy.weapon = normalize_weapon_name(meta_copy.weapon)
        meta_copy.tags = normalize_special_tags(meta_copy.tags)
        if not meta_copy.social_title:
            meta_copy.social_title = build_default_social_title(meta_copy)
        with self._lock:
            self._records[key] = meta_copy.model_dump()
            self._save()

    def get(self, path: Path) -> ClipMetadata | None:
        key = self._key(path)
        with self._lock:
            raw = self._records.get(key)
        if not raw:
            return None
        try:
            return ClipMetadata.model_validate(raw)
        except Exception:
            return None

    def remove(self, path: Path) -> None:
        key = self._key(path)
        with self._lock:
            if key in self._records:
                self._records.pop(key, None)
                self._save()

    def resolve_metadata(self, path: Path) -> ClipMetadata:
        """Return stored library metadata if present, else infer cleanly from filename."""
        stored = self.get(path)
        if stored is not None:
            if not stored.social_title:
                stored.social_title = build_default_social_title(stored)
            return stored
        inferred = infer_metadata_from_filename(path)
        inferred.social_title = build_default_social_title(inferred)
        return inferred
