"""Pydantic schemas for configuration, GSI events, clip metadata, and history."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field


FolderMode = Literal["rename", "copy", "move"]
RecorderPreset = Literal["nvidia", "medal", "custom"]
AnalyzerEngine = Literal["auto", "gemini", "offline"]
SpeedPreset = Literal["fast", "balanced", "thorough"]


class WatchFolderConfig(BaseModel):
    """Per-folder watch & organization configuration."""

    id: str
    name: str
    path: str
    preset: RecorderPreset = "custom"
    mode: FolderMode = "rename"
    output_dir: str = ""
    group_by_map: bool = False
    enabled: bool = True


class AppConfig(BaseModel):
    """Persistent application configuration."""

    host: str = "127.0.0.1"
    port: int = 47200
    gsi_token: str = "cs2_clip_organizer_secret"
    filename_template: str = "{date}_{map}_{kills}_{weapon}_{clutch}"
    date_format: str = "%Y-%m-%d"
    player_name: str = ""
    auto_process_live_clips: bool = True
    fallback_to_video_analyzer_on_live_miss: bool = False
    default_clip_lookback_seconds: int = 45
    live_output_dir: str = ""
    live_output_mode: FolderMode = "move"
    live_group_by_map: bool = False
    desktop_notifications: bool = True
    quarantine_zero_kill_clips: bool = False
    quarantine_folder_name: str = "_0K_Review"
    route_best_highlights: bool = False
    best_highlights_min_rating: int = 8
    best_highlights_folder_name: str = "Best_Highlights"
    analyzer_engine: AnalyzerEngine = "auto"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-helium"
    github_repo: str = "UmarAfzal1337/cs2-clip-organizer"
    github_branch: str = "main"
    github_token: str = ""
    watch_folders: list[WatchFolderConfig] = Field(default_factory=list)


class KillEvent(BaseModel):
    """A single recorded player kill from live CS2 GSI."""

    timestamp: float
    map_name: str
    round_num: int
    weapon: str = ""
    headshot: bool = False
    round_kills_total: int = 1
    alive_teammates: int | None = None
    alive_enemies: int | None = None


class ClipMetadata(BaseModel):
    """Structured highlight metadata used to generate the target filename."""

    map_name: str = "Unknown"
    kills: int = 0
    headshots: int = 0
    weapon: str = ""
    weapons: list[str] = Field(default_factory=list)
    date: str = ""
    clutch: str = ""  # e.g. "1v3Clutch", "Clutch", or ""
    round_num: int | None = None
    rating: int = 0  # 1-10 highlight score (0 = unrated)
    tags: list[str] = Field(default_factory=list)  # e.g. ["NoScope", "Wallbang", "Flick"]
    social_title: str = ""  # Ready-to-post TikTok/Shorts title & hashtags
    source: Literal["gsi", "gemini", "offline", "manual"] = "manual"
    confidence: float = 1.0
    notes: str = ""


class HistoryEntry(BaseModel):
    """Undoable file operation record."""

    id: str
    timestamp: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    source_path: str
    dest_path: str
    mode: FolderMode
    metadata: ClipMetadata
    undone: bool = False
    folder_name: str = ""


class ScannedClip(BaseModel):
    """An existing video file found during a folder scan."""

    path: str
    filename: str
    size_mb: float
    duration_sec: float | None = None
    recorded_date: str


class BatchClipProposal(BaseModel):
    """Dry-run analysis result and proposed filename for a backlog clip."""

    source_path: str
    original_filename: str
    duration_sec: float | None = None
    metadata: ClipMetadata
    proposed_filename: str
    proposed_dest_path: str
    selected: bool = True
    error: str | None = None


class BatchJobStatus(BaseModel):
    """Progress and results for an asynchronous backlog analysis job."""

    job_id: str
    status: Literal["queued", "running", "completed", "cancelled", "failed"] = "queued"
    engine_used: str = ""
    speed_preset: str = "fast"
    concurrency: int = 4
    total: int = 0
    completed: int = 0
    cache_hits: int = 0
    current_file: str = ""
    proposals: list[BatchClipProposal] = Field(default_factory=list)
    error: str | None = None


class ApplyJobStatus(BaseModel):
    """Progress and results for an asynchronous file transfer (rename/copy/move) job."""

    job_id: str
    status: Literal["queued", "running", "completed", "failed"] = "queued"
    mode: FolderMode = "rename"
    total: int = 0
    completed: int = 0
    applied_count: int = 0
    failed_count: int = 0
    current_file: str = ""
    applied_source_paths: list[str] = Field(default_factory=list)
    errors: list[dict[str, str]] = Field(default_factory=list)

