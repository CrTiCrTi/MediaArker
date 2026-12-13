from __future__ import annotations

import threading
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import AppConfig, ConfigManager
from app.core.jellyfin import JellyfinClient
from app.core.metadata.base import MediaMetadata
from app.core.migrator.executor import (
    TMP_SUFFIX,
    ChecksumMismatchError,
    TransferCancelledError,
    execute_rename_plan,
    safe_transfer_file,
)
from app.core.migrator.job_manager import JobManager
from app.core.parser import parse_media_filename
from app.core.renamer.planner import build_rename_plan
from app.core.scanner import scan_directory
from app.core.undo import execute_undo, preview_undo
from app.db.database import Database
from app.main import create_app


def test_safe_transfer_cancel_and_checksum_failure_never_delete_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    src = tmp_path / "src.mkv"
    dst = tmp_path / "dst" / "target.mkv"
    payload = b"A" * (2 * 1024 * 1024)  # 2 MiB
    src.write_bytes(payload)

    # 1. Mid-stream cancel cleans .mediaarker.tmp and leaves source intact
    cancel_ev = threading.Event()
    chunks_seen = 0

    def _cancel_after_first_chunk(_delta: int) -> None:
        nonlocal chunks_seen
        chunks_seen += 1
        cancel_ev.set()

    # Force small chunk size so cancel fires mid-file
    monkeypatch.setattr("app.core.migrator.executor.STREAM_CHUNK_SIZE", 256 * 1024)
    with pytest.raises(TransferCancelledError):
        safe_transfer_file(
            src,
            dst,
            mode="safe_move",
            verify_mode="full_hash",
            force_cross_fs=True,
            cancel_event=cancel_ev,
            on_progress=_cancel_after_first_chunk,
        )

    assert chunks_seen == 1
    assert src.exists() and src.read_bytes() == payload
    assert not dst.exists()
    assert not (dst.parent / f"{dst.name}{TMP_SUFFIX}").exists()

    # 2. Checksum mismatch cleans .mediaarker.tmp and NEVER deletes source
    monkeypatch.setattr(
        "app.core.migrator.executor.compute_full_sha256",
        lambda _p: "00000000000000000000000000000000",
    )
    with pytest.raises(ChecksumMismatchError):
        safe_transfer_file(
            src,
            dst,
            mode="safe_move",
            verify_mode="full_hash",
            force_cross_fs=True,
        )

    assert src.exists() and src.read_bytes() == payload
    assert not dst.exists()
    assert not (dst.parent / f"{dst.name}{TMP_SUFFIX}").exists()


@pytest.mark.parametrize("verify_mode", ["size", "fast_hash", "full_hash"])
def test_safe_transfer_all_verify_modes(tmp_path: Path, verify_mode: str):
    src = tmp_path / f"movie_{verify_mode}.mkv"
    dst = tmp_path / "hdd" / f"movie_{verify_mode}.mkv"
    data = b"mediaarker-stream-test" * 2048
    src.write_bytes(data)

    checksum, warn = safe_transfer_file(
        src,
        dst,
        mode="safe_move",
        verify_mode=verify_mode,  # type: ignore[arg-type]
        force_cross_fs=True,
    )
    assert warn is None
    assert not src.exists()
    assert dst.exists() and dst.read_bytes() == data
    if verify_mode == "size":
        assert checksum is None
    elif verify_mode == "fast_hash":
        assert checksum and checksum.startswith("fast_sha256:")
    else:
        assert checksum and checksum.startswith("sha256:")


@pytest.mark.asyncio
async def test_multi_season_smart_merge_with_bd_dirs_and_undo(tmp_path: Path):
    """
    Archive《葬送的芙莉莲 Season 2》into HDD where Season 1 already exists:
    - Merges Season 2 cleanly without touching Season 1
    - Transfers CDs/Fonts/Extras intact
    - Cross-disk Undo restores Season 2 back to SSD while keeping Season 1 untouched!
    """
    db = Database(tmp_path / "test.db")
    await db.init()

    ssd_s2 = tmp_path / "ssd" / "Frieren_S2"
    (ssd_s2 / "CDs").mkdir(parents=True)
    (ssd_s2 / "Fonts").mkdir()
    (ssd_s2 / "Extras").mkdir()
    (ssd_s2 / "[LoliHouse] Frieren S02E01.mkv").write_bytes(b"s2-ep1")
    (ssd_s2 / "[LoliHouse] Frieren S02E02.mkv").write_bytes(b"s2-ep2")
    (ssd_s2 / "CDs" / "OST2.flac").write_bytes(b"ost2")
    (ssd_s2 / "Fonts" / "FrierenFont.ttf").write_bytes(b"font2")
    (ssd_s2 / "Extras" / "NCOP2.mkv").write_bytes(b"ncop2")

    hdd_anime = tmp_path / "hdd" / "Anime"
    existing_s1 = hdd_anime / "葬送的芙莉莲 (2023)" / "Season 1"
    existing_s1.mkdir(parents=True)
    (existing_s1 / "[LoliHouse] 葬送的芙莉莲 S01E01.mkv").write_bytes(b"s1-ep1-intact")

    meta = MediaMetadata(
        source="tmdb",
        source_id="209867",
        media_type="tv",
        title="葬送的芙莉莲",
        original_title="葬送のフリーレン",
        year=2023,
    )
    cfg = AppConfig()
    cfg.migration.merge_existing_show_folder = True
    cfg.migration.verify_mode = "fast_hash"

    scan = scan_directory(ssd_s2)
    parsed = [
        parse_media_filename(v.path, root_dir=ssd_s2, sibling_video_count=2)
        for v in scan.main_videos
    ]

    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        mode="safe_move",
        target_base_dir=str(hdd_anime),
    )
    assert plan.can_execute is True
    assert plan.merged_existing_show is True

    res = await execute_rename_plan(
        plan,
        db,
        verify_mode="fast_hash",
        force_cross_fs=True,
    )
    assert res.status == "completed"

    show_hdd = hdd_anime / "葬送的芙莉莲 (2023)"
    # Season 1 MUST remain completely untouched
    assert (show_hdd / "Season 1" / "[LoliHouse] 葬送的芙莉莲 S01E01.mkv").read_bytes() == b"s1-ep1-intact"
    # Season 2 & protected BD dirs arrived intact
    assert (show_hdd / "Season 2" / "[LoliHouse] 葬送的芙莉莲 S02E01.mkv").read_bytes() == b"s2-ep1"
    assert (show_hdd / "Season 2" / "[LoliHouse] 葬送的芙莉莲 S02E02.mkv").read_bytes() == b"s2-ep2"
    assert (show_hdd / "CDs" / "OST2.flac").read_bytes() == b"ost2"
    assert (show_hdd / "Fonts" / "FrierenFont.ttf").read_bytes() == b"font2"
    assert (show_hdd / "Extras" / "NCOP2.mkv").read_bytes() == b"ncop2"
    assert not ssd_s2.exists()

    # Undo Safe Move restores Season 2 back to SSD while keeping Season 1 intact!
    uprev = await preview_undo(res.batch_id, db)
    assert uprev.can_undo is True
    assert uprev.involves_cross_disk_move is True
    ures = await execute_undo(res.batch_id, db, force_cross_fs=True)
    assert ures.status == "undone"

    assert (ssd_s2 / "[LoliHouse] Frieren S02E01.mkv").read_bytes() == b"s2-ep1"
    assert (ssd_s2 / "Extras" / "NCOP2.mkv").read_bytes() == b"ncop2"
    assert (show_hdd / "Season 1" / "[LoliHouse] 葬送的芙莉莲 S01E01.mkv").read_bytes() == b"s1-ep1-intact"
    assert not (show_hdd / "Season 2").exists()


@pytest.mark.asyncio
async def test_copy_undo_blocks_if_source_deleted(tmp_path: Path):
    db = Database(tmp_path / "test.db")
    await db.init()

    src_dir = tmp_path / "src_show"
    dst_base = tmp_path / "dst_base"
    src_dir.mkdir()
    dst_base.mkdir()
    src_file = src_dir / "Demo S01E01.mkv"
    src_file.write_bytes(b"precious-data")

    meta = MediaMetadata(source="tmdb", source_id="1", media_type="tv", title="Demo", year=2024)
    cfg = AppConfig()
    scan = scan_directory(src_dir)
    parsed = [parse_media_filename(v.path, root_dir=src_dir) for v in scan.main_videos]
    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        mode="copy",
        target_base_dir=str(dst_base),
    )
    res = await execute_rename_plan(plan, db)
    assert res.status == "completed"

    copied = dst_base / "Demo (2024)" / "Season 1" / "Demo S01E01.mkv"
    assert copied.exists()

    # User manually deletes original source -> Undo MUST refuse deleting the copy!
    src_file.unlink()
    prev = await preview_undo(res.batch_id, db)
    assert prev.can_undo is False
    assert any("源文件已被删除" in c.reason for c in prev.conflicts)
    assert copied.exists()


@pytest.mark.asyncio
async def test_job_manager_crash_recovery_retry_and_jellyfin(tmp_path: Path):
    cfg_mgr = ConfigManager(config_dir=tmp_path / "cfg")
    cfg = cfg_mgr.load()
    cfg.jellyfin.enabled = True
    cfg.jellyfin.url = "http://jellyfin.local:8096"
    cfg.jellyfin.api_key = "jf-token"
    cfg_mgr.save(cfg)

    db = Database(tmp_path / "cfg" / "mediaarker.db")
    await db.init()

    # Track Jellyfin incremental refresh call
    jf_calls: list[str] = []

    def jf_handler(request: httpx.Request) -> httpx.Response:
        jf_calls.append(f"{request.method} {request.url.path}")
        assert request.headers.get("X-Emby-Token") == "jf-token"
        if request.url.path == "/Library/Media/Updated":
            return httpx.Response(204)
        return httpx.Response(204)

    # Create a show with 2 episodes and simulate an interrupted batch (ep1 done, ep2 left + stray .tmp)
    src = tmp_path / "ssd_show"
    dst_base = tmp_path / "hdd_base"
    src.mkdir()
    dst_base.mkdir()
    (src / "Show S01E01.mkv").write_bytes(b"ep1")
    (src / "Show S01E02.mkv").write_bytes(b"ep2")

    meta = MediaMetadata(source="tmdb", source_id="1", media_type="tv", title="Show", year=2024)
    scan = scan_directory(src)
    parsed = [
        parse_media_filename(v.path, root_dir=src, sibling_video_count=2)
        for v in scan.main_videos
    ]
    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        mode="safe_move",
        target_base_dir=str(dst_base),
    )

    # Simulate partial crash: ep1 already moved, ep2 left behind with stray .mediaarker.tmp
    target_season = dst_base / "Show (2024)" / "Season 1"
    target_season.mkdir(parents=True)
    (src / "Show S01E01.mkv").rename(target_season / "Show S01E01.mkv")
    stray_tmp = target_season / f"Show S01E02.mkv{TMP_SUFFIX}"
    stray_tmp.write_bytes(b"partial")

    crashed_id = "crashed-batch-001"
    async with db.connection() as conn:
        await conn.execute(
            """
            INSERT INTO task_batches (
                batch_id, mode, status, summary_title,
                total_files, completed_files, total_bytes, processed_bytes,
                plan_json, created_at
            ) VALUES (?, 'safe_move', 'running', 'Show (2024)', 2, 1, 6, 3, ?, '2026-01-01T00:00:00Z')
            """,
            (crashed_id, plan.model_dump_json()),
        )
        await conn.execute(
            """
            INSERT INTO task_items (
                batch_id, item_type, action, src_path, dst_path,
                file_size, status, seq_order
            ) VALUES (?, 'video', 'safe_move', ?, ?, 3, 'completed', 1)
            """,
            (crashed_id, str(src / "Show S01E01.mkv"), str(target_season / "Show S01E01.mkv")),
        )
        await conn.commit()

    jm = JobManager(cfg_mgr, db, jellyfin_transport=httpx.MockTransport(jf_handler))
    await jm.start()
    try:
        # Startup recovery must sweep stray .tmp and mark batch interrupted
        assert not stray_tmp.exists()
        async with db.connection() as conn:
            cur = await conn.execute(
                "SELECT status FROM task_batches WHERE batch_id = ?", (crashed_id,)
            )
            assert (await cur.fetchone())["status"] == "interrupted"

        # Retry resumes ONLY ep2 and triggers Jellyfin incremental refresh
        await jm.retry(crashed_id, force_cross_fs=True)
        res = await jm.wait_for_batch(crashed_id)
        assert res.status == "completed"
        assert (target_season / "Show S01E01.mkv").read_bytes() == b"ep1"
        assert (target_season / "Show S01E02.mkv").read_bytes() == b"ep2"
        assert "POST /Library/Media/Updated" in jf_calls
    finally:
        await jm.stop()


@pytest.mark.asyncio
async def test_jellyfin_fallback_to_full_refresh():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/Library/Media/Updated":
            return httpx.Response(500)
        return httpx.Response(204)

    jf = JellyfinClient(
        url="http://jf.local:8096",
        api_key="tok",
        transport=httpx.MockTransport(handler),
    )
    res = await jf.notify_updated(["/hdd/Anime/Show (2024)"])
    assert res["ok"] is True
    assert res["method"] == "full_refresh"
    assert calls == ["/Library/Media/Updated", "/Library/Refresh"]


def test_packaging_line_endings_and_spa_static_serving(tmp_path: Path):
    repo_root = Path(__file__).resolve().parents[2]
    entrypoint = (repo_root / "docker" / "entrypoint.sh").read_bytes()
    win_bat = (repo_root / "scripts" / "start_win.bat").read_bytes()

    assert b"\r\n" not in entrypoint, "docker/entrypoint.sh must use LF line endings!"
    assert b"\r\n" in win_bat, "scripts/start_win.bat should use CRLF line endings!"

    # Verify FastAPI SPA static serving when static_dir is provided
    static_dir = tmp_path / "dist"
    (static_dir / "assets").mkdir(parents=True)
    (static_dir / "index.html").write_text("<html><body>MediaArker SPA</body></html>", encoding="utf-8")
    (static_dir / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")

    app = create_app(config_dir=tmp_path / "cfg", static_dir=static_dir)
    with TestClient(app) as client:
        r_home = client.get("/")
        assert r_home.status_code == 200
        assert "MediaArker SPA" in r_home.text

        r_spa = client.get("/history")
        assert r_spa.status_code == 200
        assert "MediaArker SPA" in r_spa.text

        r_asset = client.get("/assets/app.js")
        assert r_asset.status_code == 200
        assert "console.log" in r_asset.text

        r_api_404 = client.get("/api/v1/nonexistent")
        assert r_api_404.status_code == 404


def test_pure_archive_move_api_merge_conflict_and_undo(tmp_path: Path):
    """Pure Archive Move moves an already-organized folder (e.g. SSD -> HDD), merges Season 2 safely, blocks collisions, and supports Undo."""
    ssd = tmp_path / "ssd"
    hdd = tmp_path / "hdd"
    show_ssd = ssd / "出包王女 (2008)"
    (show_ssd / "Season 2").mkdir(parents=True)
    (show_ssd / "Extras" / "Season 2" / "SPs").mkdir(parents=True)
    (show_ssd / "Season 2" / "[VCB-Studio] 出包王女 S02E01.mkv").write_bytes(b"s2e1-video")
    (show_ssd / "Season 2" / "[VCB-Studio] 出包王女 S02E01.zh-Hans.ass").write_text("sub", encoding="utf-8")
    (show_ssd / "Extras" / "Season 2" / "SPs" / "NCOP.mkv").write_bytes(b"ncop")

    # Pre-existing Season 1 on HDD
    show_hdd = hdd / "出包王女 (2008)"
    (show_hdd / "Season 1").mkdir(parents=True)
    (show_hdd / "Season 1" / "[VCB-Studio] 出包王女 S01E01.mkv").write_bytes(b"s1e1-video")

    app = create_app(config_dir=tmp_path / "cfg")
    with TestClient(app) as client:
        # 1. Preview pure archive move into existing show folder on HDD
        prev = client.post(
            "/api/v1/archive/preview",
            json={
                "source_dir": str(show_ssd),
                "target_base_dir": str(hdd),
                "merge_existing": True,
            },
        )
        assert prev.status_code == 200
        plan = prev.json()
        assert plan["mode"] == "safe_move"
        assert plan["can_execute"] is True
        assert plan["merged_existing_show"] is True
        assert plan["total_files"] == 3

        # 2. Execute move synchronously via /api/v1/jobs/execute
        exec_resp = client.post(
            "/api/v1/jobs/execute",
            json={"plan": plan, "async_mode": False},
        )
        assert exec_resp.status_code == 200
        batch_id = exec_resp.json()["batch_id"]
        assert exec_resp.json()["status"] == "completed"

        # Verify files moved cleanly to HDD and source emptied
        assert (show_hdd / "Season 1" / "[VCB-Studio] 出包王女 S01E01.mkv").read_bytes() == b"s1e1-video"
        assert (show_hdd / "Season 2" / "[VCB-Studio] 出包王女 S02E01.mkv").read_bytes() == b"s2e1-video"
        assert (show_hdd / "Extras" / "Season 2" / "SPs" / "NCOP.mkv").read_bytes() == b"ncop"
        assert not (show_ssd / "Season 2" / "[VCB-Studio] 出包王女 S02E01.mkv").exists()

        # 3. Undo restores moved files back to SSD without touching HDD's Season 1
        undo_resp = client.post(f"/api/v1/history/{batch_id}/undo")
        assert undo_resp.status_code == 200
        assert undo_resp.json()["status"] == "undone"
        assert (show_ssd / "Season 2" / "[VCB-Studio] 出包王女 S02E01.mkv").read_bytes() == b"s2e1-video"
        assert not (show_hdd / "Season 2" / "[VCB-Studio] 出包王女 S02E01.mkv").exists()
        assert (show_hdd / "Season 1" / "[VCB-Studio] 出包王女 S01E01.mkv").read_bytes() == b"s1e1-video"

        # 4. Collision detection: if Season 2 file already exists on HDD, preview blocks execution
        (show_hdd / "Season 2").mkdir(parents=True, exist_ok=True)
        (show_hdd / "Season 2" / "[VCB-Studio] 出包王女 S02E01.mkv").write_bytes(b"already-there")
        prev_conflict = client.post(
            "/api/v1/archive/preview",
            json={
                "source_dir": str(show_ssd),
                "target_base_dir": str(hdd),
                "merge_existing": True,
            },
        )
        assert prev_conflict.status_code == 200
        assert prev_conflict.json()["can_execute"] is False
        assert any(i["code"] == "TARGET_EXISTS" for i in prev_conflict.json()["issues"])
