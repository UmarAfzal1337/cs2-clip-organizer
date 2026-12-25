"""Tests for FileOrganizer: templates, NVIDIA/Medal date extraction, rename/copy, collisions, and Undo."""

from __future__ import annotations

from pathlib import Path

from cs2_clip_organizer.file_organizer import (
    FileOrganizer,
    build_clip_filename,
    extract_date_from_file,
)
from cs2_clip_organizer.models import ClipMetadata


def test_extract_date_from_nvidia_and_medal_filenames(tmp_path: Path):
    nv = tmp_path / "Counter-Strike 2 2026.12.25 - 18.42.10.05.DVR.mp4"
    nv.write_bytes(b"fake")
    assert extract_date_from_file(nv) == "2026-12-25"

    medal = tmp_path / "MedalTVCounterStrike220260714221509.mp4"
    medal.write_bytes(b"fake")
    assert extract_date_from_file(medal) == "2026-07-14"


def test_build_clip_filename_omits_empty_tokens():
    meta_clutch = ClipMetadata(
        map_name="de_mirage",
        kills=4,
        weapon="weapon_ak47",
        date="2026-12-25",
        clutch="1v2Clutch",
    )
    assert build_clip_filename(meta_clutch, ".mp4") == "2026-12-25_Mirage_4K_AK47_1v2Clutch.mp4"

    meta_ace = ClipMetadata(
        map_name="de_dust2",
        kills=5,
        weapon="weapon_awp",
        date="2026-12-25",
        clutch="",
    )
    assert build_clip_filename(meta_ace, ".mp4") == "2026-12-25_Dust2_Ace_AWP.mp4"


def test_rename_in_place_collision_and_undo(tmp_path: Path):
    organizer = FileOrganizer(data_dir=tmp_path / "data")
    clips_dir = tmp_path / "nvidia"
    clips_dir.mkdir()

    c1 = clips_dir / "Counter-Strike 2 2026.12.25 - 10.00.00.01.DVR.mp4"
    c2 = clips_dir / "Counter-Strike 2 2026.12.25 - 10.05.00.01.DVR.mp4"
    c1.write_bytes(b"clip1")
    c2.write_bytes(b"clip2")

    meta = ClipMetadata(map_name="Mirage", kills=3, weapon="AK47", date="2026-12-25")

    e1 = organizer.apply_operation(c1, meta, mode="rename")
    e2 = organizer.apply_operation(c2, meta, mode="rename")

    assert Path(e1.dest_path).name == "2026-12-25_Mirage_3K_AK47.mp4"
    assert Path(e2.dest_path).name == "2026-12-25_Mirage_3K_AK47_2.mp4"
    assert not c1.exists()
    assert Path(e1.dest_path).exists()

    # Undo first rename
    organizer.undo(e1.id)
    assert c1.exists()
    assert not Path(e1.dest_path).exists()


def test_medal_safe_copy_with_map_subfolders_and_undo(tmp_path: Path):
    organizer = FileOrganizer(data_dir=tmp_path / "data")
    medal_dir = tmp_path / "medal_raw"
    out_dir = tmp_path / "medal_organized"
    medal_dir.mkdir()

    src = medal_dir / "MedalTVCounterStrike220261225190000.mp4"
    src.write_bytes(b"medal_clip_data")

    meta = ClipMetadata(map_name="de_anubis", kills=4, weapon="M4A1S", date="2026-12-25", clutch="1v2Clutch")
    entry = organizer.apply_operation(
        src,
        meta,
        mode="copy",
        output_dir=str(out_dir),
        group_by_map=True,
    )

    dest = Path(entry.dest_path)
    # Original Medal file untouched
    assert src.exists()
    # Organized copy created inside Anubis/ subfolder
    assert dest.exists()
    assert dest.parent == out_dir / "Anubis"
    assert dest.name == "2026-12-25_Anubis_4K_M4A1S_1v2Clutch.mp4"

    # Undo deletes only the copy, leaving original intact
    organizer.undo(entry.id)
    assert src.exists()
    assert not dest.exists()
