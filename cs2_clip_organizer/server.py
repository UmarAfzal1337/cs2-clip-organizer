"""FastAPI application serving CS2 GSI ingestion, batch organizer API, and Web Dashboard."""

from __future__ import annotations

import mimetypes
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .clip_library import KNOWN_SPECIAL_TAGS, ClipLibraryIndex
from .config import ConfigManager
from .cs2_constants import KNOWN_MAPS_LIST, KNOWN_WEAPONS_LIST, VIDEO_EXTENSIONS
from .file_organizer import (
    FileOrganizer,
    build_clip_filename,
    compute_destination_path,
    extract_date_from_file,
)
from .gsi_cfg import (
    GSI_CFG_FILENAME,
    detect_cs2_cfg_directories,
    install_gsi_cfg,
    render_gsi_cfg,
)
from .gsi_tracker import GSITracker
from .media_utils import (
    find_duplicate_clips,
    find_ffmpeg_executable,
    get_or_create_thumbnail,
    trim_video_lossless,
)
from .models import (
    AnalyzerEngine,
    AppConfig,
    ApplyJobStatus,
    BatchClipProposal,
    BatchJobStatus,
    ClipMetadata,
    FolderMode,
    ScannedClip,
    SpeedPreset,
)
from .system_utils import (
    apply_github_update,
    check_for_updates,
    create_windows_desktop_shortcut,
    detect_recorder_folders,
    open_folder_dialog,
    reveal_in_file_manager,
)
from .video_analyzer import (
    HAS_GENAI,
    HAS_OPENCV,
    RECOMMENDED_GEMINI_MODELS,
    AnalysisCache,
    AnalysisCancelledError,
    VideoAnalyzer,
    list_available_gemini_models,
    probe_video_duration,
)
from .watcher import ClipWatcherService

STATIC_DIR = Path(__file__).parent / "static"

_KNOWN_MAPS_PATTERN = "|".join(re.escape(m) for m in sorted(KNOWN_MAPS_LIST, key=len, reverse=True))
_ORGANIZED_FILENAME_RE = re.compile(
    rf"^20\d{{2}}-\d{{2}}-\d{{2}}_({_KNOWN_MAPS_PATTERN})(_|$)",
    re.IGNORECASE,
)


def _looks_already_organized(path: Path, organized_paths: set[str]) -> bool:
    """Detect whether a clip was already renamed/organized by this tool."""
    try:
        if str(path.resolve()) in organized_paths:
            return True
    except OSError:
        pass
    return bool(_ORGANIZED_FILENAME_RE.match(path.stem))


class ScanRequest(BaseModel):
    folder_path: str
    recursive: bool = False
    skip_organized: bool = True


class AnalyzeRequest(BaseModel):
    file_paths: list[str]
    engine: AnalyzerEngine = "auto"
    speed_preset: SpeedPreset = "fast"
    concurrency: int = Field(default=4, ge=1, le=8)
    use_cache: bool = True
    mode: FolderMode = "rename"
    output_dir: str = ""
    group_by_map: bool = False


class ReanalyzeOneRequest(BaseModel):
    source_path: str
    engine: AnalyzerEngine = "auto"
    speed_preset: SpeedPreset = "thorough"
    mode: FolderMode = "rename"
    output_dir: str = ""
    group_by_map: bool = False


class ApplyItem(BaseModel):
    source_path: str
    metadata: ClipMetadata
    mode: FolderMode = "rename"
    output_dir: str = ""
    group_by_map: bool = False
    folder_name: str = "Batch Organizer"


class ApplyRequest(BaseModel):
    items: list[ApplyItem]


class PreviewFilenameRequest(BaseModel):
    metadata: ClipMetadata
    template: str | None = None
    extension: str = ".mp4"


class InstallGsiRequest(BaseModel):
    custom_cfg_dir: str | None = None


class SimulateGsiRequest(BaseModel):
    map_name: str = "de_mirage"
    kills: int = Field(default=4, ge=1, le=5)
    weapon: str = "weapon_ak47"
    clutch_1v: int = Field(default=2, ge=0, le=5)


class LibraryListRequest(BaseModel):
    folder_path: str = ""
    recursive: bool = True


class MediaPathRequest(BaseModel):
    path: str


class TrimClipRequest(BaseModel):
    path: str
    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(gt=0.0)
    replace_original: bool = False


class DuplicatesRequest(BaseModel):
    folders: list[str] = Field(default_factory=list)
    overlap_window_seconds: float = Field(default=90.0, ge=5.0, le=600.0)


def create_app(data_dir: Path | None = None, start_watcher: bool = True) -> FastAPI:
    """Factory that creates a fully wired FastAPI instance (easy to test with isolated data_dir)."""
    config_manager = ConfigManager(data_dir=data_dir)
    gsi_tracker = GSITracker(expected_token=config_manager.config.gsi_token)
    file_organizer = FileOrganizer(data_dir=config_manager.data_dir)
    library_index = ClipLibraryIndex(data_dir=config_manager.data_dir)
    thumb_cache_dir = config_manager.data_dir / "thumbs"
    watcher = ClipWatcherService(
        config_manager=config_manager,
        gsi_tracker=gsi_tracker,
        file_organizer=file_organizer,
        library_index=library_index,
    )

    analysis_cache = AnalysisCache(data_dir=config_manager.data_dir)
    jobs_lock = threading.Lock()
    batch_jobs: dict[str, BatchJobStatus] = {}
    batch_cancel_events: dict[str, threading.Event] = {}
    apply_jobs: dict[str, ApplyJobStatus] = {}

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start_watcher:
            watcher.start()
        try:
            yield
        finally:
            watcher.stop()

    app = FastAPI(title="CS2 Clips Organizer 1.1", version="1.1.0", lifespan=lifespan)

    # Store references on app.state for tests/inspection
    app.state.config_manager = config_manager
    app.state.gsi_tracker = gsi_tracker
    app.state.file_organizer = file_organizer
    app.state.library_index = library_index
    app.state.watcher = watcher

    def _collect_library_folders(explicit_folder: str = "") -> list[Path]:
        if explicit_folder.strip():
            return [Path(explicit_folder).expanduser()]
        cfg = config_manager.config
        raw_paths: list[str] = []
        if cfg.live_output_dir.strip():
            raw_paths.append(cfg.live_output_dir.strip())
        for f in cfg.watch_folders:
            if f.output_dir.strip():
                raw_paths.append(f.output_dir.strip())
            if f.path.strip():
                raw_paths.append(f.path.strip())
        deduped: list[Path] = []
        seen: set[str] = set()
        for raw in raw_paths:
            p = Path(raw).expanduser()
            key = str(p)
            if key not in seen and p.exists() and p.is_dir():
                seen.add(key)
                deduped.append(p)
        return deduped

    # --- CS2 Game State Integration endpoint ---

    @app.post("/gsi")
    async def receive_gsi(request: Request) -> dict[str, Any]:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Expected JSON object payload")
        return gsi_tracker.process_payload(payload)

    @app.post("/api/gsi/simulate")
    def simulate_gsi(req: SimulateGsiRequest) -> dict[str, Any]:
        """Inject a realistic sequence of CS2 GSI kill & clutch payloads for testing."""
        now = time.time()
        round_num = max(1, gsi_tracker.current_round + 1)
        steam_id = "76561198000000001"
        p_name = config_manager.config.player_name or "CreatorPOV"

        base_players: dict[str, Any] = {
            steam_id: {"team": "CT", "state": {"health": 78}},
        }
        # Populate enemies based on clutch setting
        enemies_total = max(req.kills, req.clutch_1v)
        for i in range(enemies_total):
            base_players[f"enemy_{i}"] = {"team": "T", "state": {"health": 100}}

        for k in range(1, req.kills + 1):
            # Mark enemies killed so far as 0 HP
            players_snapshot = {
                pid: {"team": p["team"], "state": dict(p["state"])}
                for pid, p in base_players.items()
            }
            alive_enemies_before = max(1, enemies_total - (k - 1))
            for dead_idx in range(k - 1):
                players_snapshot[f"enemy_{dead_idx}"]["state"]["health"] = 0

            # If clutch_1v > 0, make player last alive teammate once enemies <= clutch_1v
            if req.clutch_1v == 0:
                players_snapshot["teammate_1"] = {"team": "CT", "state": {"health": 100}}
            elif alive_enemies_before > req.clutch_1v:
                players_snapshot["teammate_1"] = {"team": "CT", "state": {"health": 100}}

            payload = {
                "auth": {"token": config_manager.config.gsi_token},
                "provider": {"steamid": steam_id, "name": "Counter-Strike 2"},
                "map": {
                    "name": req.map_name,
                    "round": round_num,
                    "team_ct": {"score": 9},
                    "team_t": {"score": 8},
                },
                "round": {"phase": "live"},
                "player": {
                    "steamid": steam_id,
                    "name": p_name,
                    "team": "CT",
                    "state": {
                        "health": 78,
                        "round_kills": k,
                        "round_killhs": min(k, max(1, k - 1)),
                    },
                    "weapons": {
                        "weapon_0": {"name": req.weapon, "state": "active"},
                    },
                },
                "allplayers": players_snapshot,
            }
            gsi_tracker.process_payload(payload, now=now - (req.kills - k) * 2.5)

        # Round win payload to confirm clutch
        gsi_tracker.process_payload(
            {
                "auth": {"token": config_manager.config.gsi_token},
                "provider": {"steamid": steam_id},
                "map": {
                    "name": req.map_name,
                    "round": round_num,
                    "team_ct": {"score": 10},
                    "team_t": {"score": 8},
                },
                "round": {"phase": "over", "win_team": "CT"},
                "player": {
                    "steamid": steam_id,
                    "name": p_name,
                    "team": "CT",
                    "state": {
                        "health": 78,
                        "round_kills": req.kills,
                        "round_killhs": min(req.kills, max(1, req.kills - 1)),
                    },
                    "weapons": {"weapon_0": {"name": req.weapon, "state": "active"}},
                },
            },
            now=now,
        )

        matched = gsi_tracker.query_clip_window(clip_end_ts=now + 0.5, duration_seconds=30.0)
        preview = (
            build_clip_filename(matched, ".mp4", template=config_manager.config.filename_template)
            if matched
            else ""
        )
        return {
            "status": "simulated",
            "matched_metadata": matched.model_dump() if matched else None,
            "preview_filename": preview,
            "gsi": gsi_tracker.get_status(),
        }

    # --- Status & Config ---

    @app.get("/api/status")
    def get_status() -> dict[str, Any]:
        cfg = config_manager.config
        return {
            "gsi": gsi_tracker.get_status(),
            "watcher": watcher.get_status(),
            "capabilities": {
                "opencv": HAS_OPENCV,
                "gemini_sdk": HAS_GENAI,
                "gemini_configured": bool(cfg.gemini_api_key),
                "ffmpeg": bool(find_ffmpeg_executable()),
                "detected_cs2_cfg_dirs": [str(p) for p in detect_cs2_cfg_directories()],
            },
            "constants": {
                "maps": KNOWN_MAPS_LIST,
                "weapons": KNOWN_WEAPONS_LIST,
                "special_tags": KNOWN_SPECIAL_TAGS,
            },
        }

    @app.post("/api/watcher/toggle-pause")
    def toggle_watcher_pause() -> dict[str, Any]:
        paused = watcher.toggle_pause()
        return {"paused": paused, "watcher": watcher.get_status()}

    @app.get("/api/system/check-update")
    def api_check_update() -> dict[str, Any]:
        cfg = config_manager.config
        return check_for_updates(
            github_repo=cfg.github_repo,
            github_branch=cfg.github_branch,
            github_token=cfg.github_token,
        )

    @app.post("/api/system/apply-update")
    def api_apply_update() -> dict[str, Any]:
        cfg = config_manager.config
        try:
            return apply_github_update(
                github_repo=cfg.github_repo,
                github_branch=cfg.github_branch,
                github_token=cfg.github_token,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/system/create-shortcut")
    def api_create_desktop_shortcut() -> dict[str, str]:
        try:
            return create_windows_desktop_shortcut(data_dir=config_manager.data_dir)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/config")
    def get_config() -> dict[str, Any]:
        return config_manager.config.model_dump()

    @app.put("/api/config")
    def update_config(new_config: AppConfig) -> dict[str, Any]:
        saved = config_manager.update(new_config)
        gsi_tracker.expected_token = saved.gsi_token
        if start_watcher:
            watcher.restart()
        return saved.model_dump()

    @app.post("/api/preview-filename")
    def preview_filename(req: PreviewFilenameRequest) -> dict[str, str]:
        tpl = req.template or config_manager.config.filename_template
        return {"filename": build_clip_filename(req.metadata, req.extension, template=tpl)}

    # --- GSI Config download & auto-install ---

    @app.get("/api/gsi/cfg")
    def download_gsi_cfg() -> PlainTextResponse:
        cfg = config_manager.config
        content = render_gsi_cfg(host=cfg.host, port=cfg.port, token=cfg.gsi_token)
        return PlainTextResponse(
            content=content,
            headers={"Content-Disposition": f'attachment; filename="{GSI_CFG_FILENAME}"'},
        )

    @app.post("/api/gsi/install-cfg")
    def api_install_gsi_cfg(req: InstallGsiRequest) -> dict[str, str]:
        cfg = config_manager.config
        try:
            installed_path = install_gsi_cfg(
                host=cfg.host,
                port=cfg.port,
                token=cfg.gsi_token,
                custom_cfg_dir=req.custom_cfg_dir,
            )
            return {"installed_path": str(installed_path)}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Failed writing GSI config: {exc}") from exc

    # --- Native Folder Picker & Recorder Auto-Detection ---

    @app.get("/api/system/detect-folders")
    def api_detect_folders() -> dict[str, Any]:
        return detect_recorder_folders()

    @app.post("/api/system/browse-folder")
    async def api_browse_folder(request: Request) -> dict[str, Any]:
        body: dict[str, Any] = {}
        try:
            raw = await request.json()
            if isinstance(raw, dict):
                body = raw
        except Exception:
            pass
        initial_dir = str(body.get("initial_dir") or "")
        title = str(body.get("title") or "Select Clips Folder")
        try:
            selected = open_folder_dialog(initial_dir=initial_dir, title=title)
            return {"path": selected or "", "cancelled": selected is None}
        except RuntimeError as exc:
            raise HTTPException(status_code=501, detail=str(exc)) from exc

    @app.post("/api/gemini/models")
    async def api_list_gemini_models(request: Request) -> dict[str, Any]:
        body: dict[str, Any] = {}
        try:
            raw = await request.json()
            if isinstance(raw, dict):
                body = raw
        except Exception:
            pass
        api_key = str(body.get("api_key") or config_manager.config.gemini_api_key or "").strip()
        if not api_key:
            return {"recommended": RECOMMENDED_GEMINI_MODELS, "available": []}
        try:
            available = list_available_gemini_models(api_key)
            return {"recommended": RECOMMENDED_GEMINI_MODELS, "available": available}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Failed fetching models: {exc}") from exc

    # --- Batch Backlog Organizer ---

    @app.post("/api/batch/scan")
    def scan_folder(req: ScanRequest) -> dict[str, Any]:
        folder = Path(req.folder_path).expanduser()
        if not folder.exists() or not folder.is_dir():
            raise HTTPException(status_code=404, detail=f"Folder not found: {folder}")

        organized_paths: set[str] = set()
        if req.skip_organized:
            for entry in file_organizer.list_history(limit=2000):
                if not entry.undone:
                    try:
                        organized_paths.add(str(Path(entry.dest_path).resolve()))
                    except OSError:
                        pass

        iterator = folder.rglob("*") if req.recursive else folder.iterdir()
        video_entries: list[tuple[float, int, Path]] = []
        skipped_organized = 0

        for entry in iterator:
            if not entry.is_file() or entry.suffix.lower() not in VIDEO_EXTENSIONS:
                continue
            if req.skip_organized and _looks_already_organized(entry, organized_paths):
                skipped_organized += 1
                continue
            try:
                st = entry.stat()
                video_entries.append((st.st_mtime, st.st_size, entry))
            except OSError:
                continue

        video_entries.sort(key=lambda item: item[0], reverse=True)
        date_fmt = config_manager.config.date_format

        clips = [
            ScannedClip(
                path=str(entry),
                filename=entry.name,
                size_mb=round(size_bytes / (1024 * 1024), 2),
                duration_sec=None,  # Probed lazily during analysis so scanning hundreds of clips is instant
                recorded_date=extract_date_from_file(entry, date_format=date_fmt),
            )
            for _mtime, size_bytes, entry in video_entries
        ]
        return {
            "folder": str(folder),
            "count": len(clips),
            "skipped_organized_count": skipped_organized,
            "clips": [c.model_dump() for c in clips],
        }

    @app.post("/api/batch/analyze")
    def start_batch_analysis(req: AnalyzeRequest) -> dict[str, Any]:
        if not req.file_paths:
            raise HTTPException(status_code=400, detail="No clip files provided for analysis.")

        cfg = config_manager.config
        job_id = uuid.uuid4().hex[:10]
        workers = max(1, min(req.concurrency, len(req.file_paths), 8))
        cancel_event = threading.Event()

        job = BatchJobStatus(
            job_id=job_id,
            status="queued",
            engine_used=req.engine,
            speed_preset=req.speed_preset,
            concurrency=workers,
            total=len(req.file_paths),
            completed=0,
            cache_hits=0,
        )
        with jobs_lock:
            batch_jobs[job_id] = job
            batch_cancel_events[job_id] = cancel_event

        def _analyze_one(fpath_str: str) -> tuple[BatchClipProposal | None, bool]:
            if cancel_event.is_set():
                return None, False

            fpath = Path(fpath_str)
            with jobs_lock:
                job.current_file = fpath.name

            cache_model = cfg.gemini_model if req.engine != "offline" else "offline"
            if req.use_cache:
                cached_meta = analysis_cache.get(
                    video_path=fpath,
                    engine=req.engine,
                    speed_preset=req.speed_preset,
                    model_id=cache_model,
                )
                if cached_meta is not None:
                    dest = compute_destination_path(
                        source_path=fpath,
                        metadata=cached_meta,
                        mode=req.mode,
                        output_dir=req.output_dir,
                        group_by_map=req.group_by_map,
                        template=cfg.filename_template,
                        date_format=cfg.date_format,
                    )
                    proposal = BatchClipProposal(
                        source_path=str(fpath),
                        original_filename=fpath.name,
                        duration_sec=None,
                        metadata=cached_meta,
                        proposed_filename=dest.name,
                        proposed_dest_path=str(dest),
                        selected=True,
                    )
                    return proposal, True

            analyzer = VideoAnalyzer(
                gemini_api_key=cfg.gemini_api_key,
                gemini_model=cfg.gemini_model,
                player_name=cfg.player_name,
                date_format=cfg.date_format,
            )

            try:
                duration = probe_video_duration(fpath)
                meta = analyzer.analyze(
                    fpath,
                    engine=req.engine,
                    speed_preset=req.speed_preset,
                    cancel_event=cancel_event,
                )
                if req.use_cache:
                    analysis_cache.put(
                        video_path=fpath,
                        engine=req.engine,
                        speed_preset=req.speed_preset,
                        model_id=cache_model,
                        metadata=meta,
                    )
                dest = compute_destination_path(
                    source_path=fpath,
                    metadata=meta,
                    mode=req.mode,
                    output_dir=req.output_dir,
                    group_by_map=req.group_by_map,
                    template=cfg.filename_template,
                    date_format=cfg.date_format,
                )
                proposal = BatchClipProposal(
                    source_path=str(fpath),
                    original_filename=fpath.name,
                    duration_sec=duration,
                    metadata=meta,
                    proposed_filename=dest.name,
                    proposed_dest_path=str(dest),
                    selected=True,
                )
                return proposal, False
            except AnalysisCancelledError:
                return None, False
            except Exception as exc:
                fallback_meta = ClipMetadata(
                    map_name="Unknown",
                    date=extract_date_from_file(fpath, date_format=cfg.date_format),
                    source="offline",
                    notes=f"Analysis error: {exc}",
                )
                proposal = BatchClipProposal(
                    source_path=str(fpath),
                    original_filename=fpath.name,
                    metadata=fallback_meta,
                    proposed_filename=fpath.name,
                    proposed_dest_path=str(fpath),
                    selected=False,
                    error=str(exc),
                )
                return proposal, False

        def _coordinator() -> None:
            with jobs_lock:
                job.status = "running"

            try:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = [pool.submit(_analyze_one, p) for p in req.file_paths]
                    for fut in as_completed(futures):
                        if cancel_event.is_set():
                            for pending in futures:
                                pending.cancel()
                        try:
                            proposal, from_cache = fut.result()
                        except Exception:
                            continue
                        if proposal is not None:
                            with jobs_lock:
                                job.proposals.append(proposal)
                                job.completed += 1
                                if from_cache:
                                    job.cache_hits += 1
            finally:
                with jobs_lock:
                    job.current_file = ""
                    job.status = "cancelled" if cancel_event.is_set() else "completed"

        threading.Thread(target=_coordinator, daemon=True).start()
        return job.model_dump()

    @app.get("/api/batch/jobs/{job_id}")
    def get_batch_job(job_id: str) -> dict[str, Any]:
        with jobs_lock:
            job = batch_jobs.get(job_id)
            if not job:
                raise HTTPException(status_code=404, detail="Batch job not found")
            return job.model_dump()

    @app.post("/api/batch/jobs/{job_id}/cancel")
    def cancel_batch_job(job_id: str) -> dict[str, Any]:
        with jobs_lock:
            job = batch_jobs.get(job_id)
            cancel_ev = batch_cancel_events.get(job_id)
            if not job or cancel_ev is None:
                raise HTTPException(status_code=404, detail="Batch job not found")
            cancel_ev.set()
            if job.status in {"queued", "running"}:
                job.current_file = "Stopping…"
            return job.model_dump()

    @app.post("/api/batch/reanalyze-one")
    def reanalyze_single_clip(req: ReanalyzeOneRequest) -> dict[str, Any]:
        """Re-analyze a single clip (defaults to Max Accuracy / thorough preset, bypassing cache)."""
        fpath = Path(req.source_path)
        if not fpath.exists():
            raise HTTPException(status_code=404, detail=f"Clip not found: {fpath}")

        cfg = config_manager.config
        analyzer = VideoAnalyzer(
            gemini_api_key=cfg.gemini_api_key,
            gemini_model=cfg.gemini_model,
            player_name=cfg.player_name,
            date_format=cfg.date_format,
        )
        try:
            duration = probe_video_duration(fpath)
            meta = analyzer.analyze(fpath, engine=req.engine, speed_preset=req.speed_preset)
            cache_model = cfg.gemini_model if req.engine != "offline" else "offline"
            analysis_cache.put(
                video_path=fpath,
                engine=req.engine,
                speed_preset=req.speed_preset,
                model_id=cache_model,
                metadata=meta,
            )
            dest = compute_destination_path(
                source_path=fpath,
                metadata=meta,
                mode=req.mode,
                output_dir=req.output_dir,
                group_by_map=req.group_by_map,
                template=cfg.filename_template,
                date_format=cfg.date_format,
                quarantine_zero_kill_clips=cfg.quarantine_zero_kill_clips,
                quarantine_folder_name=cfg.quarantine_folder_name,
                route_best_highlights=cfg.route_best_highlights,
                best_highlights_min_rating=cfg.best_highlights_min_rating,
                best_highlights_folder_name=cfg.best_highlights_folder_name,
            )
            proposal = BatchClipProposal(
                source_path=str(fpath),
                original_filename=fpath.name,
                duration_sec=duration,
                metadata=meta,
                proposed_filename=dest.name,
                proposed_dest_path=str(dest),
                selected=True,
            )
            return proposal.model_dump()
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Re-analysis failed: {exc}") from exc

    @app.post("/api/batch/apply")
    def apply_batch_renames(req: ApplyRequest) -> dict[str, Any]:
        cfg = config_manager.config
        applied: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []

        for item in req.items:
            try:
                src = Path(item.source_path)
                entry = file_organizer.apply_operation(
                    source_path=src,
                    metadata=item.metadata,
                    mode=item.mode,
                    output_dir=item.output_dir,
                    group_by_map=item.group_by_map,
                    template=cfg.filename_template,
                    date_format=cfg.date_format,
                    folder_name=item.folder_name,
                    quarantine_zero_kill_clips=cfg.quarantine_zero_kill_clips,
                    quarantine_folder_name=cfg.quarantine_folder_name,
                    route_best_highlights=cfg.route_best_highlights,
                    best_highlights_min_rating=cfg.best_highlights_min_rating,
                    best_highlights_folder_name=cfg.best_highlights_folder_name,
                )
                dest_path = Path(entry.dest_path)
                watcher.mark_ignored(dest_path)
                library_index.upsert(dest_path, item.metadata)
                applied.append(entry.model_dump())
            except Exception as exc:
                errors.append({"source_path": item.source_path, "error": str(exc)})

        return {"applied_count": len(applied), "applied": applied, "errors": errors}

    @app.post("/api/batch/apply-async")
    def start_apply_batch_async(req: ApplyRequest) -> dict[str, Any]:
        if not req.items:
            raise HTTPException(status_code=400, detail="No clips selected to apply.")

        cfg = config_manager.config
        job_id = uuid.uuid4().hex[:10]
        mode = req.items[0].mode
        job = ApplyJobStatus(
            job_id=job_id,
            status="queued",
            mode=mode,
            total=len(req.items),
            completed=0,
            applied_count=0,
            failed_count=0,
        )
        with jobs_lock:
            apply_jobs[job_id] = job

        def _transfer_worker() -> None:
            with jobs_lock:
                job.status = "running"
            try:
                for item in req.items:
                    src = Path(item.source_path)
                    with jobs_lock:
                        job.current_file = src.name
                    try:
                        entry = file_organizer.apply_operation(
                            source_path=src,
                            metadata=item.metadata,
                            mode=item.mode,
                            output_dir=item.output_dir,
                            group_by_map=item.group_by_map,
                            template=cfg.filename_template,
                            date_format=cfg.date_format,
                            folder_name=item.folder_name,
                            quarantine_zero_kill_clips=cfg.quarantine_zero_kill_clips,
                            quarantine_folder_name=cfg.quarantine_folder_name,
                            route_best_highlights=cfg.route_best_highlights,
                            best_highlights_min_rating=cfg.best_highlights_min_rating,
                            best_highlights_folder_name=cfg.best_highlights_folder_name,
                        )
                        dest_path = Path(entry.dest_path)
                        watcher.mark_ignored(dest_path)
                        library_index.upsert(dest_path, item.metadata)
                        with jobs_lock:
                            job.applied_count += 1
                            job.applied_source_paths.append(item.source_path)
                            job.completed += 1
                    except Exception as exc:
                        with jobs_lock:
                            job.failed_count += 1
                            job.errors.append({"source_path": item.source_path, "error": str(exc)})
                            job.completed += 1
            finally:
                with jobs_lock:
                    job.current_file = ""
                    job.status = "completed"

        threading.Thread(target=_transfer_worker, daemon=True).start()
        return job.model_dump()

    @app.get("/api/batch/apply-jobs/{job_id}")
    def get_apply_batch_job(job_id: str) -> dict[str, Any]:
        with jobs_lock:
            job = apply_jobs.get(job_id)
            if not job:
                raise HTTPException(status_code=404, detail="Apply transfer job not found")
            return job.model_dump()

    # --- Visual Clip Gallery, Media Streaming, Lossless Trimmer & Duplicate Detector ---

    @app.post("/api/library/list")
    def list_library_clips(req: LibraryListRequest) -> dict[str, Any]:
        folders = _collect_library_folders(req.folder_path)
        seen: set[str] = set()
        items: list[tuple[float, dict[str, Any]]] = []

        for folder in folders:
            if not folder.exists() or not folder.is_dir():
                continue
            iterator = folder.rglob("*") if req.recursive else folder.iterdir()
            for entry in iterator:
                if not entry.is_file() or entry.suffix.lower() not in VIDEO_EXTENSIONS:
                    continue
                try:
                    resolved = str(entry.resolve())
                    if resolved in seen:
                        continue
                    seen.add(resolved)
                    st = entry.stat()
                except OSError:
                    continue

                meta = library_index.resolve_metadata(entry)
                encoded = quote(resolved, safe="")
                items.append(
                    (
                        st.st_mtime,
                        {
                            "path": resolved,
                            "filename": entry.name,
                            "folder": str(entry.parent),
                            "size_mb": round(st.st_size / (1024 * 1024), 2),
                            "mtime": st.st_mtime,
                            "metadata": meta.model_dump(),
                            "thumbnail_url": f"/api/media/thumbnail?path={encoded}",
                            "stream_url": f"/api/media/stream?path={encoded}",
                        },
                    )
                )

        items.sort(key=lambda pair: pair[0], reverse=True)
        clips = [item for _mtime, item in items]
        return {
            "folders": [str(f) for f in folders],
            "count": len(clips),
            "clips": clips,
        }

    @app.get("/api/media/thumbnail")
    def get_clip_thumbnail(path: str = Query(...)) -> FileResponse:
        target = Path(path).expanduser()
        if not target.exists() or target.suffix.lower() not in VIDEO_EXTENSIONS:
            raise HTTPException(status_code=404, detail="Video clip not found")
        thumb = get_or_create_thumbnail(target, thumb_cache_dir)
        if not thumb or not thumb.exists():
            raise HTTPException(status_code=404, detail="Could not generate thumbnail")
        return FileResponse(
            thumb,
            media_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @app.get("/api/media/stream")
    def stream_clip_video(request: Request, path: str = Query(...)) -> StreamingResponse:
        target = Path(path).expanduser()
        if not target.exists() or not target.is_file() or target.suffix.lower() not in VIDEO_EXTENSIONS:
            raise HTTPException(status_code=404, detail="Video clip not found")

        file_size = target.stat().st_size
        media_type = mimetypes.guess_type(str(target))[0] or "video/mp4"
        range_header = request.headers.get("range")

        start = 0
        end = file_size - 1
        status_code = 200

        if range_header:
            m = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
            if m:
                if m.group(1):
                    start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), file_size - 1)
                if start >= file_size or start > end:
                    raise HTTPException(status_code=416, detail="Requested range not satisfiable")
                status_code = 206

        content_length = end - start + 1

        def _iter_chunks():
            chunk_size = 1024 * 256
            with target.open("rb") as f:
                f.seek(start)
                remaining = content_length
                while remaining > 0:
                    data = f.read(min(chunk_size, remaining))
                    if not data:
                        break
                    remaining -= len(data)
                    yield data

        headers = {
            "Accept-Ranges": "bytes",
            "Content-Length": str(content_length),
        }
        if status_code == 206:
            headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"

        return StreamingResponse(
            _iter_chunks(),
            status_code=status_code,
            media_type=media_type,
            headers=headers,
        )

    @app.post("/api/media/reveal")
    def api_reveal_clip(req: MediaPathRequest) -> dict[str, str]:
        try:
            reveal_in_file_manager(Path(req.path))
            return {"status": "opened", "path": req.path}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Could not open file manager: {exc}") from exc

    @app.post("/api/media/trim")
    def api_trim_clip(req: TrimClipRequest) -> dict[str, Any]:
        src = Path(req.path)
        try:
            out_path = trim_video_lossless(
                video_path=src,
                start_sec=req.start_sec,
                end_sec=req.end_sec,
                replace_original=req.replace_original,
            )
            watcher.mark_ignored(out_path)
            # Carry metadata over to the trimmed clip in the Clip Library
            meta = library_index.resolve_metadata(src)
            library_index.upsert(out_path, meta)
            return {
                "status": "trimmed",
                "output_path": str(out_path),
                "output_filename": out_path.name,
                "size_mb": round(out_path.stat().st_size / (1024 * 1024), 2),
                "replaced_original": req.replace_original,
            }
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/library/duplicates")
    def api_find_duplicates(req: DuplicatesRequest) -> dict[str, Any]:
        if req.folders:
            folders = [Path(f).expanduser() for f in req.folders if f.strip()]
        else:
            folders = _collect_library_folders()
        return find_duplicate_clips(
            folders=folders,
            library_index=library_index,
            overlap_window_seconds=req.overlap_window_seconds,
        )

    @app.post("/api/library/delete-clip")
    def api_delete_clip(req: MediaPathRequest) -> dict[str, str]:
        target = Path(req.path).expanduser()
        if not target.exists() or not target.is_file() or target.suffix.lower() not in VIDEO_EXTENSIONS:
            raise HTTPException(status_code=404, detail="Video clip not found")
        try:
            target.unlink()
            library_index.remove(target)
            return {"status": "deleted", "path": str(target)}
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Failed deleting clip: {exc}") from exc

    # --- History & Undo ---

    @app.get("/api/history")
    def list_history(limit: int = 100) -> dict[str, Any]:
        entries = file_organizer.list_history(limit=limit)
        return {"entries": [e.model_dump() for e in entries]}

    @app.post("/api/history/{entry_id}/undo")
    def undo_history_entry(entry_id: str) -> dict[str, Any]:
        try:
            entry = file_organizer.undo(entry_id)
            if entry.mode != "copy":
                watcher.mark_ignored(Path(entry.source_path))
            return entry.model_dump()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    # --- Static Web Dashboard ---

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

        @app.get("/")
        def serve_index() -> FileResponse:
            return FileResponse(STATIC_DIR / "index.html")

    return app
