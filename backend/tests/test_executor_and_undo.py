from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.config import AppConfig
from app.core.metadata.base import MediaMetadata
from app.core.migrator.executor import execute_rename_plan, two_phase_rename_batch
from app.core.parser import parse_media_filename
from app.core.renamer.planner import build_rename_plan
from app.core.scanner import scan_directory
from app.core.undo import execute_undo, preview_undo
from app.db.database import Database


def _snapshot_tree(root: Path) -> dict[str, bytes | None]:
    """Capture exact on-disk relative paths (exact casing!) and file contents."""
    snap: dict[str, bytes | None] = {}

    def _walk(curr: Path, prefix: str) -> None:
        for name in sorted(os.listdir(curr)):
            rel = f"{prefix}/{name}" if prefix else name
            full = curr / name
            if full.is_dir():
                snap[f"{rel}/"] = None
                _walk(full, rel)
            else:
                snap[rel] = full.read_bytes()

    _walk(root, "")
    return snap


@pytest.mark.asyncio
async def test_chained_episode_offset_no_overwrite_and_undo(tmp_path: Path):
    """Chain offset (02->01, 03->02, 04->03) must never overwrite files and must Undo 100%."""
    db = Database(tmp_path / "test.db")
    await db.init()

    season_dir = tmp_path / "Show" / "Season 1"
    season_dir.mkdir(parents=True)
    (season_dir / "Show S01E02.mkv").write_bytes(b"payload-from-ep02")
    (season_dir / "Show S01E03.mkv").write_bytes(b"payload-from-ep03")
    (season_dir / "Show S01E04.mkv").write_bytes(b"payload-from-ep04")

    before = _snapshot_tree(tmp_path / "Show")

    meta = MediaMetadata(source="tmdb", source_id="1", media_type="tv", title="Show", year=2024)
    cfg = AppConfig()
    scan = scan_directory(season_dir)
    parsed = [
        parse_media_filename(v.path, root_dir=season_dir, sibling_video_count=len(scan.main_videos))
        for v in scan.main_videos
    ]

    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        keep_in_current_folder=True,
        episode_offset=-1,
    )
    assert plan.can_execute is True

    res = await execute_rename_plan(plan, db)
    assert res.status == "completed"

    # Verify chained offset preserved exact contents with zero overwrite
    assert (season_dir / "Show S01E01.mkv").read_bytes() == b"payload-from-ep02"
    assert (season_dir / "Show S01E02.mkv").read_bytes() == b"payload-from-ep03"
    assert (season_dir / "Show S01E03.mkv").read_bytes() == b"payload-from-ep04"
    assert not (season_dir / "Show S01E04.mkv").exists()

    # One-click Undo must restore original filenames and contents without collision
    undo_prev = await preview_undo(res.batch_id, db)
    assert undo_prev.can_undo is True
    undo_res = await execute_undo(res.batch_id, db)
    assert undo_res.status == "undone"

    assert _snapshot_tree(tmp_path / "Show") == before


@pytest.mark.asyncio
async def test_case_only_directory_rename_and_undo(tmp_path: Path):
    """Case-only rename (season 1 -> Season 1) must succeed cleanly and restore exact casing on Undo."""
    db = Database(tmp_path / "test.db")
    await db.init()

    show_root = tmp_path / "86-不存在的战区- (2021)"
    lower_season = show_root / "season 1"
    lower_season.mkdir(parents=True)
    (lower_season / "[UHA] 86 - 01.mkv").write_bytes(b"ep01-data")

    before = _snapshot_tree(show_root)

    meta = MediaMetadata(
        source="tmdb",
        source_id="100",
        media_type="tv",
        title="86-不存在的战区-",
        year=2021,
    )
    cfg = AppConfig()
    scan = scan_directory(show_root)
    parsed = [parse_media_filename(v.path, root_dir=show_root) for v in scan.main_videos]

    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        rename_root_folder=False,
    )
    assert plan.can_execute is True

    res = await execute_rename_plan(plan, db)
    assert res.status == "completed"

    # Verify actual on-disk directory casing became "Season 1"
    assert "Season 1" in os.listdir(show_root)
    assert "season 1" not in os.listdir(show_root)
    assert (show_root / "Season 1" / "[UHA] 86-不存在的战区- S01E01.mkv").read_bytes() == b"ep01-data"

    # Undo must restore exact lowercase "season 1" and original filename
    undo_res = await execute_undo(res.batch_id, db)
    assert undo_res.status == "undone"
    assert "season 1" in os.listdir(show_root)
    assert _snapshot_tree(show_root) == before


@pytest.mark.asyncio
async def test_full_bd_directory_rename_and_100_percent_undo(tmp_path: Path):
    """Full BD show directory rename (with protected BD dirs + subtitles) + 100% tree Undo."""
    db = Database(tmp_path / "test.db")
    await db.init()

    workspace = tmp_path / "library"
    raw_show = workspace / "[UHA-WINGS&VCB-Studio] 86 BD"
    (raw_show / "season 1").mkdir(parents=True)
    (raw_show / "Extras").mkdir()
    (raw_show / "Fonts").mkdir()
    (raw_show / "CDs").mkdir()

    (raw_show / "season 1" / "【UHA-WINGS&VCB-Studio】 86 - 01.mkv").write_bytes(b"v1")
    (raw_show / "season 1" / "【UHA-WINGS&VCB-Studio】 86 - 01.zh-Hans.ass").write_bytes(b"s1")
    (raw_show / "season 1" / "【UHA-WINGS&VCB-Studio】 86 - 02.mkv").write_bytes(b"v2")
    (raw_show / "Extras" / "PV01.mkv").write_bytes(b"pv1")
    (raw_show / "Fonts" / "SourceHan.ttf").write_bytes(b"font")
    (raw_show / "CDs" / "OST.flac").write_bytes(b"ost")

    before = _snapshot_tree(workspace)

    meta = MediaMetadata(
        source="tmdb",
        source_id="100565",
        media_type="tv",
        title="86-不存在的战区-",
        original_title="86-エイティシックス-",
        year=2021,
    )
    cfg = AppConfig()
    scan = scan_directory(raw_show)
    parsed = [
        parse_media_filename(v.path, root_dir=raw_show, sibling_video_count=len(scan.main_videos))
        for v in scan.main_videos
    ]

    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        rename_root_folder=True,
    )
    assert plan.can_execute is True

    res = await execute_rename_plan(plan, db)
    assert res.status == "completed"

    renamed_root = workspace / "86-不存在的战区- (2021)"
    assert renamed_root.is_dir()
    assert not raw_show.exists()
    assert (
        renamed_root / "Season 1" / "[UHA-WINGS&VCB-Studio] 86-不存在的战区- S01E01.mkv"
    ).read_bytes() == b"v1"
    assert (
        renamed_root / "Season 1" / "[UHA-WINGS&VCB-Studio] 86-不存在的战区- S01E01.zh-Hans.ass"
    ).read_bytes() == b"s1"
    assert (
        renamed_root / "Season 1" / "[UHA-WINGS&VCB-Studio] 86-不存在的战区- S01E02.mkv"
    ).read_bytes() == b"v2"
    # Protected BD dirs moved intact
    assert (renamed_root / "Extras" / "PV01.mkv").read_bytes() == b"pv1"
    assert (renamed_root / "Fonts" / "SourceHan.ttf").read_bytes() == b"font"
    assert (renamed_root / "CDs" / "OST.flac").read_bytes() == b"ost"
    # Zero clutter (.nfo / .jpg / .mp3)
    all_files = [p.suffix.lower() for p in renamed_root.rglob("*") if p.is_file()]
    assert ".nfo" not in all_files
    assert ".jpg" not in all_files
    assert ".mp3" not in all_files

    # Execute Undo and assert 100% restoration
    undo_res = await execute_undo(res.batch_id, db)
    assert undo_res.status == "undone"
    assert not renamed_root.exists()
    assert _snapshot_tree(workspace) == before


def test_cyclic_swap_and_conflict_blocking(tmp_path: Path):
    # Direct cyclic swap test
    a = tmp_path / "A.mkv"
    b = tmp_path / "B.mkv"
    a.write_bytes(b"aaa")
    b.write_bytes(b"bbb")
    two_phase_rename_batch([(a, b), (b, a)])
    assert a.read_bytes() == b"bbb"
    assert b.read_bytes() == b"aaa"

    # External conflict detection blocks execution
    show = tmp_path / "conflict_show"
    show.mkdir()
    (show / "ep01.mkv").write_bytes(b"new")
    existing_target = show / "Demo S01E01.mkv"
    existing_target.write_bytes(b"existing-external")

    meta = MediaMetadata(source="tmdb", source_id="1", media_type="tv", title="Demo", year=2024)
    cfg = AppConfig()
    scan = scan_directory(show)
    # Only plan to rename ep01.mkv -> Demo S01E01.mkv (which already exists externally!)
    parsed = [parse_media_filename(show / "ep01.mkv", root_dir=show, sibling_video_count=2)]
    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        keep_in_current_folder=True,
    )
    assert plan.can_execute is False
    assert any(i.code == "TARGET_EXISTS" and i.level == "error" for i in plan.issues)


@pytest.mark.asyncio
async def test_protected_dir_actions_skip_and_map_sps_to_extras_with_undo(tmp_path: Path):
    """CDs/Scans skipped stay behind; SPs mapped to Extras/ for Jellyfin and restored on Undo."""
    db = Database(tmp_path / "test.db")
    await db.init()

    workspace = tmp_path / "lib"
    raw_show = workspace / "86-不存在的战区-"
    (raw_show / "CDs").mkdir(parents=True)
    (raw_show / "Scans").mkdir()
    (raw_show / "SPs").mkdir()
    (raw_show / "[UHA] EIGHTY SIX 1.mkv").write_bytes(b"ep1")
    (raw_show / "CDs" / "ost.flac").write_bytes(b"ost")
    (raw_show / "Scans" / "booklet.jpg").write_bytes(b"jpg")
    (raw_show / "SPs" / "NCOP01.mkv").write_bytes(b"ncop")

    before = _snapshot_tree(workspace)

    meta = MediaMetadata(
        source="tmdb",
        source_id="100565",
        media_type="tv",
        title="86-不存在的战区-",
        year=2021,
    )
    cfg = AppConfig()
    scan = scan_directory(raw_show)
    parsed = [parse_media_filename(v.path, root_dir=raw_show) for v in scan.main_videos]

    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        rename_root_folder=True,
        protected_dir_actions={
            str(raw_show / "CDs"): "skip",
            str(raw_show / "Scans"): "skip",
            str(raw_show / "SPs"): "extras",
        },
    )
    assert plan.can_execute is True

    res = await execute_rename_plan(plan, db)
    assert res.status == "completed"

    renamed_root = workspace / "86-不存在的战区- (2021)"
    assert (renamed_root / "Season 1" / "[UHA] 86-不存在的战区- S01E01.mkv").read_bytes() == b"ep1"
    # SPs moved into Extras/Season 1/SPs/ so later seasons never collide
    assert (renamed_root / "Extras" / "Season 1" / "SPs" / "NCOP01.mkv").read_bytes() == b"ncop"
    assert not (renamed_root / "SPs").exists()
    # Skipped CDs & Scans remain untouched in original folder, NOT moved to target
    assert not (renamed_root / "CDs").exists()
    assert not (renamed_root / "Scans").exists()
    assert (raw_show / "CDs" / "ost.flac").read_bytes() == b"ost"
    assert (raw_show / "Scans" / "booklet.jpg").read_bytes() == b"jpg"

    # Undo restores SPs/ and original video cleanly
    undo_res = await execute_undo(res.batch_id, db)
    assert undo_res.status == "undone"
    assert not renamed_root.exists()
    assert _snapshot_tree(workspace) == before


@pytest.mark.asyncio
async def test_companion_attachments_carry_over_and_skip_with_undo(tmp_path: Path):
    """Companion files like [Fonts].7z must not vanish: keep moves & undoes cleanly, skip leaves behind."""
    db = Database(tmp_path / "test.db")
    await db.init()

    workspace = tmp_path / "lib"
    raw_show = workspace / "86-不存在的战区-"
    raw_show.mkdir(parents=True)
    (raw_show / "[UHA] EIGHTY SIX 1.mkv").write_bytes(b"ep1")
    fonts_7z = raw_show / "[UHA-WINGS&VCB-Studio] EIGHTY SIX [Fonts].7z"
    readme = raw_show / "README.txt"
    fonts_7z.write_bytes(b"7z-fonts-payload")
    readme.write_bytes(b"readme-text")

    before = _snapshot_tree(workspace)

    meta = MediaMetadata(
        source="tmdb",
        source_id="100565",
        media_type="tv",
        title="86-不存在的战区-",
        year=2021,
    )
    cfg = AppConfig()
    scan = scan_directory(raw_show)
    parsed = [parse_media_filename(v.path, root_dir=raw_show) for v in scan.main_videos]

    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        rename_root_folder=True,
        attachment_actions={
            str(fonts_7z): "keep",
            str(readme): "skip",
        },
    )
    assert plan.can_execute is True

    res = await execute_rename_plan(plan, db)
    assert res.status == "completed"

    renamed_root = workspace / "86-不存在的战区- (2021)"
    assert (renamed_root / "[UHA-WINGS&VCB-Studio] EIGHTY SIX [Fonts].7z").read_bytes() == b"7z-fonts-payload"
    assert not (renamed_root / "README.txt").exists()
    assert readme.read_bytes() == b"readme-text"

    undo_res = await execute_undo(res.batch_id, db)
    assert undo_res.status == "undone"
    assert not renamed_root.exists()
    assert _snapshot_tree(workspace) == before


@pytest.mark.asyncio
async def test_all_to_extras_merges_dirs_and_attachments_cleanly_with_undo(tmp_path: Path):
    """Mapping SPs + CDs + [Fonts].7z all into Extras/ must merge cleanly without FileExistsError and Undo 100%."""
    db = Database(tmp_path / "test.db")
    await db.init()

    workspace = tmp_path / "lib"
    raw_show = workspace / "86-不存在的战区-"
    (raw_show / "SPs").mkdir(parents=True)
    (raw_show / "CDs").mkdir()
    (raw_show / "[UHA] EIGHTY SIX 1.mkv").write_bytes(b"ep1")
    (raw_show / "SPs" / "NCOP.mkv").write_bytes(b"ncop")
    (raw_show / "CDs" / "OST.flac").write_bytes(b"ost")
    fonts_7z = raw_show / "[UHA] EIGHTY SIX [Fonts].7z"
    fonts_7z.write_bytes(b"fonts")

    before = _snapshot_tree(workspace)

    meta = MediaMetadata(source="tmdb", source_id="100565", media_type="tv", title="86-不存在的战区-", year=2021)
    cfg = AppConfig()
    scan = scan_directory(raw_show)
    parsed = [parse_media_filename(v.path, root_dir=raw_show) for v in scan.main_videos]

    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        rename_root_folder=True,
        protected_dir_actions={
            str(raw_show / "SPs"): "extras",
            str(raw_show / "CDs"): "extras",
        },
        attachment_actions={str(fonts_7z): "extras"},
    )
    assert plan.can_execute is True

    res = await execute_rename_plan(plan, db)
    assert res.status == "completed"

    renamed_root = workspace / "86-不存在的战区- (2021)"
    assert (renamed_root / "Extras" / "Season 1" / "SPs" / "NCOP.mkv").read_bytes() == b"ncop"
    assert (renamed_root / "Extras" / "Season 1" / "CDs" / "OST.flac").read_bytes() == b"ost"
    assert (renamed_root / "Extras" / "Season 1" / "[UHA] EIGHTY SIX [Fonts].7z").read_bytes() == b"fonts"

    undo_res = await execute_undo(res.batch_id, db)
    assert undo_res.status == "undone"
    assert not renamed_root.exists()
    assert _snapshot_tree(workspace) == before


@pytest.mark.asyncio
async def test_multi_season_extras_and_attachments_no_collision_with_undo(tmp_path: Path):
    """Multi-season BD packs (S1/Extras + S2/Extras, S1/README.txt + S2/README.txt, S1/NCOP + S2/NCOP) must not collide."""
    db = Database(tmp_path / "test.db")
    await db.init()

    workspace = tmp_path / "lib"
    raw_show = workspace / "为美好世界献上祝福[VCB-Studio] KonoSuba"
    (raw_show / "Season 1" / "Extras").mkdir(parents=True)
    (raw_show / "Season 2" / "Extras").mkdir(parents=True)
    (raw_show / "Season 1" / "[VCB-Studio] KonoSuba [01].mkv").write_bytes(b"s1e1")
    (raw_show / "Season 2" / "[VCB-Studio] KonoSuba 2 [01].mkv").write_bytes(b"s2e1")
    (raw_show / "Season 1" / "Extras" / "Menu.mkv").write_bytes(b"s1-menu")
    (raw_show / "Season 2" / "Extras" / "Menu.mkv").write_bytes(b"s2-menu")
    s1_ncop = raw_show / "Season 1" / "NCOP.mkv"
    s2_ncop = raw_show / "Season 2" / "NCOP.mkv"
    s1_ncop.write_bytes(b"s1-ncop")
    s2_ncop.write_bytes(b"s2-ncop")
    s1_readme = raw_show / "Season 1" / "README.txt"
    s2_readme = raw_show / "Season 2" / "README.txt"
    s1_readme.write_bytes(b"s1-readme")
    s2_readme.write_bytes(b"s2-readme")

    before = _snapshot_tree(workspace)

    meta = MediaMetadata(source="tmdb", source_id="65844", media_type="tv", title="为美好的世界献上祝福！", year=2016)
    cfg = AppConfig()
    scan = scan_directory(raw_show)
    parsed = [
        parse_media_filename(v.path, root_dir=raw_show, sibling_video_count=len(scan.main_videos))
        for v in scan.main_videos
    ]

    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        rename_root_folder=True,
        protected_dir_actions={
            str(raw_show / "Season 1" / "Extras"): "extras",
            str(raw_show / "Season 2" / "Extras"): "extras",
        },
        extra_video_actions={
            str(s1_ncop): "extras",
            str(s2_ncop): "extras",
        },
        attachment_actions={
            str(s1_readme): "extras",
            str(s2_readme): "extras",
        },
    )
    assert plan.can_execute is True, f"Unexpected collisions: {plan.issues}"

    res = await execute_rename_plan(plan, db)
    assert res.status == "completed"

    renamed_root = workspace / "为美好的世界献上祝福！ (2016)"
    assert (renamed_root / "Extras" / "Season 1" / "Extras" / "Menu.mkv").read_bytes() == b"s1-menu"
    assert (renamed_root / "Extras" / "Season 2" / "Extras" / "Menu.mkv").read_bytes() == b"s2-menu"
    assert (renamed_root / "Extras" / "Season 1" / "NCOP.mkv").read_bytes() == b"s1-ncop"
    assert (renamed_root / "Extras" / "Season 2" / "NCOP.mkv").read_bytes() == b"s2-ncop"
    assert (renamed_root / "Extras" / "Season 1" / "README.txt").read_bytes() == b"s1-readme"
    assert (renamed_root / "Extras" / "Season 2" / "README.txt").read_bytes() == b"s2-readme"

    undo_res = await execute_undo(res.batch_id, db)
    assert undo_res.status == "undone"
    assert not renamed_root.exists()
    assert _snapshot_tree(workspace) == before


@pytest.mark.asyncio
async def test_sequential_season1_then_season2_merge_extras_no_collision(tmp_path: Path):
    """Organizing Season 1 first puts Extras under Extras/Season 1/..., so merging Season 2 later lands under Extras/Season 2/... with zero collisions."""
    db = Database(tmp_path / "test.db")
    await db.init()

    src_s1 = tmp_path / "downloads" / "Show_S1"
    src_s2 = tmp_path / "downloads" / "Show_S2"
    archive_base = tmp_path / "archive"
    archive_base.mkdir(parents=True)

    (src_s1 / "SPs").mkdir(parents=True)
    (src_s1 / "Extras").mkdir(parents=True)
    (src_s1 / "[VCB-Studio] Show [01].mkv").write_bytes(b"s1e1")
    (src_s1 / "SPs" / "NCOP.mkv").write_bytes(b"s1-ncop")
    (src_s1 / "Extras" / "Menu.mkv").write_bytes(b"s1-menu")
    (src_s1 / "README.txt").write_bytes(b"s1-readme")

    (src_s2 / "SPs").mkdir(parents=True)
    (src_s2 / "Extras").mkdir(parents=True)
    (src_s2 / "[VCB-Studio] Show 2 [01].mkv").write_bytes(b"s2e1")
    (src_s2 / "SPs" / "NCOP.mkv").write_bytes(b"s2-ncop")
    (src_s2 / "Extras" / "Menu.mkv").write_bytes(b"s2-menu")
    (src_s2 / "README.txt").write_bytes(b"s2-readme")

    meta = MediaMetadata(source="tmdb", source_id="999", media_type="tv", title="示例番剧", year=2024)
    cfg = AppConfig()

    # Step 1: Archive Season 1
    scan1 = scan_directory(src_s1)
    parsed1 = [parse_media_filename(v.path, root_dir=src_s1) for v in scan1.main_videos]
    plan1 = build_rename_plan(
        scan_result=scan1,
        parsed_videos=parsed1,
        metadata=meta,
        config=cfg,
        mode="copy",
        target_base_dir=archive_base,
        protected_dir_actions={
            str(src_s1 / "SPs"): "extras",
            str(src_s1 / "Extras"): "extras",
        },
        attachment_actions={str(src_s1 / "README.txt"): "extras"},
    )
    assert plan1.can_execute is True
    res1 = await execute_rename_plan(plan1, db, verify_mode=cfg.migration.verify_mode)
    assert res1.status == "completed"

    # Step 2: Later merge Season 2 into the same show directory
    scan2 = scan_directory(src_s2)
    parsed2 = [parse_media_filename(v.path, root_dir=src_s2) for v in scan2.main_videos]
    plan2 = build_rename_plan(
        scan_result=scan2,
        parsed_videos=parsed2,
        metadata=meta,
        config=cfg,
        mode="copy",
        target_base_dir=archive_base,
        protected_dir_actions={
            str(src_s2 / "SPs"): "extras",
            str(src_s2 / "Extras"): "extras",
        },
        attachment_actions={str(src_s2 / "README.txt"): "extras"},
    )
    assert plan2.can_execute is True, f"Unexpected collisions on S2 merge: {plan2.issues}"
    res2 = await execute_rename_plan(plan2, db, verify_mode=cfg.migration.verify_mode)
    assert res2.status == "completed"

    show_root = archive_base / "示例番剧 (2024)"
    assert (show_root / "Season 1" / "[VCB-Studio] 示例番剧 S01E01.mkv").read_bytes() == b"s1e1"
    assert (show_root / "Season 2" / "[VCB-Studio] 示例番剧 S02E01.mkv").read_bytes() == b"s2e1"
    assert (show_root / "Extras" / "Season 1" / "SPs" / "NCOP.mkv").read_bytes() == b"s1-ncop"
    assert (show_root / "Extras" / "Season 1" / "Menu.mkv").read_bytes() == b"s1-menu"
    assert (show_root / "Extras" / "Season 1" / "README.txt").read_bytes() == b"s1-readme"
    assert (show_root / "Extras" / "Season 2" / "SPs" / "NCOP.mkv").read_bytes() == b"s2-ncop"
    assert (show_root / "Extras" / "Season 2" / "Menu.mkv").read_bytes() == b"s2-menu"
    assert (show_root / "Extras" / "Season 2" / "README.txt").read_bytes() == b"s2-readme"


@pytest.mark.asyncio
async def test_same_stem_audio_sidecar_mka_renames_with_video_and_undo(tmp_path: Path):
    """Same-stem .mka external audio tracks must be paired & renamed with their video instead of treated as loose attachments."""
    db = Database(tmp_path / "test.db")
    await db.init()

    workspace = tmp_path / "movies"
    raw_dir = workspace / "素晴电影红魔村 [VCB-Studio] KonoSuba Movie [Ma10p_1080p]"
    raw_dir.mkdir(parents=True)
    stem = "[VCB-Studio] Kono Subarashii Sekai ni Shukufuku wo! Movie [Ma10p_1080p][x265_flac]"
    (raw_dir / f"{stem}.mkv").write_bytes(b"movie-video")
    (raw_dir / f"{stem}.mka").write_bytes(b"movie-mka-audio")
    (raw_dir / f"{stem}.commentary.mka").write_bytes(b"movie-commentary-audio")
    (raw_dir / "README.txt").write_bytes(b"readme")

    before = _snapshot_tree(workspace)

    scan = scan_directory(raw_dir)
    assert len(scan.audio_sidecars) == 2
    assert [a.name for a in scan.attachments] == ["README.txt"]

    parsed = [parse_media_filename(v.path, root_dir=raw_dir, sibling_video_count=1) for v in scan.main_videos]
    meta = MediaMetadata(
        source="tmdb",
        source_id="532067",
        media_type="movie",
        title="为美好的世界献上祝福！红传说",
        year=2019,
    )
    cfg = AppConfig()
    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        rename_root_folder=True,
    )
    assert plan.can_execute is True

    res = await execute_rename_plan(plan, db)
    assert res.status == "completed"

    renamed_root = workspace / "为美好的世界献上祝福！红传说 (2019)"
    assert (renamed_root / "为美好的世界献上祝福！红传说 (2019).mkv").read_bytes() == b"movie-video"
    assert (renamed_root / "为美好的世界献上祝福！红传说 (2019).mka").read_bytes() == b"movie-mka-audio"
    assert (renamed_root / "为美好的世界献上祝福！红传说 (2019).commentary.mka").read_bytes() == b"movie-commentary-audio"
    assert (renamed_root / "README.txt").read_bytes() == b"readme"

    undo_res = await execute_undo(res.batch_id, db)
    assert undo_res.status == "undone"
    assert not renamed_root.exists()
    assert _snapshot_tree(workspace) == before
