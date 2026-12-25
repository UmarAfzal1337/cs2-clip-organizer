"""FastAPI application serving CS2 GSI ingestion, batch organizer API, and Web Dashboard."""

from __future__ import annotations

import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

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
from .system_utils import detect_recorder_folders, open_folder_dialog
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


def create_app(data_dir: Path | None = None, start_watcher: bool = True) -> FastAPI:
    """Factory that creates a fully wired FastAPI instance (easy to test with isolated data_dir)."""
    config_manager = ConfigManager(data_dir=data_dir)
    gsi_tracker = GSITracker(expected_token=config_manager.config.gsi_token)
    file_organizer = FileOrganizer(data_dir=config_manager.data_dir)
    watcher = ClipWatcherService(
        config_manager=config_manager,
        gsi_tracker=gsi_tracker,
        file_organizer=file_organizer,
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

    app = FastAPI(title="CS2 Clip Organizer", version="1.0.0", lifespan=lifespan)

    # Store references on app.state for tests/inspection
    app.state.config_manager = config_manager
    app.state.gsi_tracker = gsi_tracker
    app.state.file_organizer = file_organizer
    app.state.watcher = watcher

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
                "detected_cs2_cfg_dirs": [str(p) for p in detect_cs2_cfg_directories()],
            },
            "constants": {
                "maps": KNOWN_MAPS_LIST,
                "weapons": KNOWN_WEAPONS_LIST,
            },
        }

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
                )
                watcher.mark_ignored(Path(entry.dest_path))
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
                        )
                        watcher.mark_ignored(Path(entry.dest_path))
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
