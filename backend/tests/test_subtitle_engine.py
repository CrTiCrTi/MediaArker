from __future__ import annotations

import zipfile
from pathlib import Path

import py7zr
import pytest
from fastapi.testclient import TestClient

from app.config import AppConfig
from app.core.metadata.base import MediaMetadata
from app.core.migrator.executor import execute_rename_plan
from app.core.parser import parse_media_filename
from app.core.renamer.planner import build_rename_plan
from app.core.scanner import scan_directory
from app.core.subtitle.archive import UnsafeArchiveError, extract_subtitle_archive
from app.core.subtitle.detector import (
    detect_language_from_filename,
    inspect_subtitle,
)
from app.core.subtitle.matcher import (
    import_external_subtitles,
    match_same_dir_subtitles,
)
from app.core.subtitle.zh_dict import SIMPLIFIED_UNIQUE_CHARS, TRADITIONAL_UNIQUE_CHARS
from app.core.undo import execute_undo
from app.db.database import Database
from app.main import create_app

ASS_HEADER = """[Script Info]
Title: Test Anime
ScriptType: v4.00+

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

SC_ASS = (
    ASS_HEADER
    + "Dialogue: 0,0:00:01.00,0:00:05.00,Default,,0,0,0,,{\\an8\\fs20}这真是太惊人了，我们要继续向前进发！\n"
    + "Dialogue: 0,0:00:06.00,0:00:10.00,Default,,0,0,0,,请听我说，现在还不能放弃梦想和希望。\n"
)

TC_ASS = (
    ASS_HEADER
    + "Dialogue: 0,0:00:01.00,0:00:05.00,Default,,0,0,0,,{\\an8\\fs20}這真是太驚人了，我們要繼續向前進發！\n"
    + "Dialogue: 0,0:00:06.00,0:00:10.00,Default,,0,0,0,,請聽我說，現在還不能放棄夢想和希望。\n"
)


def test_zh_dict_sets_are_strictly_disjoint():
    assert len(SIMPLIFIED_UNIQUE_CHARS) > 300
    assert len(TRADITIONAL_UNIQUE_CHARS) > 300
    assert SIMPLIFIED_UNIQUE_CHARS.isdisjoint(TRADITIONAL_UNIQUE_CHARS)


def test_filename_word_boundary_does_not_false_match_disc_school_scan():
    for tricky in (
        "Show.Disc1.01.ass",
        "High.School.DxD.01.ass",
        "Scanlation_01.srt",
        "Scratch_01.ass",
        "Escape_01.ass",
    ):
        lang, _ = detect_language_from_filename(tricky)
        assert lang == "unknown", f"False positive on {tricky}: {lang}"

    assert detect_language_from_filename("Show.01.sc.ass")[0] == "zh-Hans"
    assert detect_language_from_filename("Show.01.chs.ass")[0] == "zh-Hans"
    assert detect_language_from_filename("Show.01.tc.ass")[0] == "zh-Hant"
    assert detect_language_from_filename("Show.01.big5.ass")[0] == "zh-Hant"
    assert detect_language_from_filename("Show.01.简日.ass") == ("zh-Hans", "jpn")


def test_pure_numeric_subtitle_detected_by_content_only(tmp_path: Path):
    sc_file = tmp_path / "01.ass"
    tc_file = tmp_path / "02.ass"
    sc_file.write_bytes(SC_ASS.encode("utf-8"))
    tc_file.write_bytes(TC_ASS.encode("utf-8"))

    insp_sc = inspect_subtitle(sc_file)
    assert insp_sc.language == "zh-Hans"
    assert insp_sc.language_source == "content"
    assert insp_sc.needs_transcode is False

    insp_tc = inspect_subtitle(tc_file)
    assert insp_tc.language == "zh-Hant"
    assert insp_tc.language_source == "content"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("enc_name", "content", "expected_lang"),
    [
        ("gbk", SC_ASS, "zh-Hans"),
        ("gb18030", SC_ASS, "zh-Hans"),
        ("big5", TC_ASS, "zh-Hant"),
        ("utf-16", SC_ASS, "zh-Hans"),
    ],
)
async def test_transcode_to_utf8_and_lossless_byte_undo(
    tmp_path: Path,
    enc_name: str,
    content: str,
    expected_lang: str,
):
    db = Database(tmp_path / "test.db")
    await db.init()
    backup_root = tmp_path / "undo_backups"

    show_dir = tmp_path / "Show"
    show_dir.mkdir()
    video = show_dir / "[UHA] Show - 01.mkv"
    sub = show_dir / "[UHA] Show - 01.ass"
    raw_original = content.encode(enc_name)
    video.write_bytes(b"video-ep1")
    sub.write_bytes(raw_original)

    meta = MediaMetadata(source="tmdb", source_id="1", media_type="tv", title="Show", year=2024)
    cfg = AppConfig()
    cfg.subtitle.convert_to_utf8 = True

    scan = scan_directory(show_dir)
    parsed = [parse_media_filename(v.path, root_dir=show_dir) for v in scan.main_videos]
    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        keep_in_current_folder=True,
    )
    assert plan.can_execute is True

    res = await execute_rename_plan(plan, db, backup_root=backup_root)
    assert res.status == "completed"

    expected_suffix = ".zh-Hans.ass" if expected_lang == "zh-Hans" else ".zh-Hant.ass"
    new_sub = show_dir / f"[UHA] Show S01E01{expected_suffix}"
    assert new_sub.exists()
    # Transcoded output must be valid UTF-8 (no BOM)
    transcoded_bytes = new_sub.read_bytes()
    assert not transcoded_bytes.startswith(b"\xef\xbb\xbf")
    decoded = transcoded_bytes.decode("utf-8")
    assert "Dialogue:" in decoded

    # Undo must restore exact original filename AND byte-for-byte original encoding!
    undo_res = await execute_undo(res.batch_id, db, backup_root=backup_root)
    assert undo_res.status == "undone"
    assert sub.exists()
    assert not new_sub.exists()
    assert sub.read_bytes() == raw_original


def test_zip_slip_blocked_for_zip_and_7z(tmp_path: Path):
    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../evil.ass", SC_ASS)

    extract_dir = tmp_path / "out_zip"
    with pytest.raises(UnsafeArchiveError):
        extract_subtitle_archive(evil_zip, extract_dir=extract_dir)
    assert not (tmp_path / "evil.ass").exists()

    # Also test malicious .7z
    evil_7z = tmp_path / "evil.7z"
    good_src = tmp_path / "good.ass"
    good_src.write_text(SC_ASS, encoding="utf-8")
    with py7zr.SevenZipFile(evil_7z, "w") as sz:
        sz.write(good_src, arcname="../evil_7z.ass")

    with pytest.raises(UnsafeArchiveError):
        extract_subtitle_archive(evil_7z, extract_dir=tmp_path / "out_7z")
    assert not (tmp_path / "evil_7z.ass").exists()


@pytest.mark.asyncio
async def test_multi_subtitle_disambiguation_binary_sup_and_archive_import(tmp_path: Path):
    db = Database(tmp_path / "test.db")
    await db.init()

    show_dir = tmp_path / "Anime"
    show_dir.mkdir()
    v1 = show_dir / "[VCB-Studio] Demo 01.mkv"
    v2 = show_dir / "[VCB-Studio] Demo 02.mkv"
    v1.write_bytes(b"v1")
    v2.write_bytes(b"v2")

    # Binary .sup subtitle must NOT be transcoded, bytes preserved verbatim
    sup_bytes = b"\x50\x47\x00\x01\xff\xfe\x80\x81BINARY_SUP_DATA"
    sup_file = show_dir / "[VCB-Studio] Demo 01.chs.sup"
    sup_file.write_bytes(sup_bytes)

    # Two same-language Simplified ASS subtitles for ep1 (one plain sc, one sc+jpn)
    sub1_a = show_dir / "[VCB-Studio] Demo 01.sc.ass"
    sub1_b = show_dir / "[VCB-Studio] Demo 01.scjp.ass"
    sub1_tc = show_dir / "[VCB-Studio] Demo 01.tc.ass"
    sub1_a.write_text(SC_ASS, encoding="utf-8")
    sub1_b.write_text(SC_ASS, encoding="utf-8")
    sub1_tc.write_text(TC_ASS, encoding="utf-8")

    cfg = AppConfig()
    cfg.subtitle.add_default_to_simplified = True

    scan = scan_directory(show_dir)
    parsed = [
        parse_media_filename(v.path, root_dir=show_dir, sibling_video_count=2)
        for v in scan.main_videos
    ]
    bindings = match_same_dir_subtitles(scan.main_videos, parsed, scan.subtitles, cfg.subtitle)
    sup_binding = next(b for b in bindings if b.ext == ".sup")
    assert sup_binding.is_binary is True
    assert sup_binding.needs_transcode is False

    # Create a .7z archive containing an external GBK subtitle for episode 2
    sub_pack = tmp_path / "ep2_subs.7z"
    ext_sub_src = tmp_path / "02.ass"
    ext_sub_src.write_bytes(SC_ASS.encode("gbk"))
    with py7zr.SevenZipFile(sub_pack, "w") as sz:
        sz.write(ext_sub_src, arcname="subs/02.ass")

    _, ext_bindings = import_external_subtitles(sub_pack, parsed, cfg.subtitle)
    assert len(ext_bindings) == 1
    assert ext_bindings[0].video_path == str(v2)
    assert ext_bindings[0].language == "zh-Hans"
    assert ext_bindings[0].needs_transcode is True
    assert ext_bindings[0].is_external is True

    # Combine same-dir + imported archive subtitles into Dry Run & Execute
    meta = MediaMetadata(source="tmdb", source_id="10", media_type="tv", title="Demo", year=2024)
    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        keep_in_current_folder=True,
        subtitle_bindings=bindings + ext_bindings,
    )
    assert plan.can_execute is True
    assert any(i.code == "SUBTITLE_DISAMBIGUATED" for i in plan.issues)

    res = await execute_rename_plan(plan, db)
    assert res.status == "completed"

    assert (show_dir / "[VCB-Studio] Demo S01E01.zh-Hans.default.ass").exists()
    assert (show_dir / "[VCB-Studio] Demo S01E01.zh-Hans.jpn.ass").exists()
    assert (show_dir / "[VCB-Studio] Demo S01E01.zh-Hant.ass").exists()
    # Binary .sup renamed cleanly with untouched binary payload
    renamed_sup = show_dir / "[VCB-Studio] Demo S01E01.zh-Hans.default.sup"
    assert renamed_sup.exists()
    assert renamed_sup.read_bytes() == sup_bytes
    # Imported external ep2 subtitle copied & transcoded to UTF-8
    ep2_sub = show_dir / "[VCB-Studio] Demo S01E02.zh-Hans.default.ass"
    assert ep2_sub.exists()
    assert "这真是太惊人了" in ep2_sub.read_text(encoding="utf-8")


def test_subtitle_import_and_upload_api_endpoints(tmp_path: Path):
    show_dir = tmp_path / "Show"
    show_dir.mkdir()
    (show_dir / "[UHA] Test 01.mkv").write_bytes(b"v1")

    zip_path = tmp_path / "subs.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("01.ass", SC_ASS.encode("gb18030"))

    app = create_app(config_dir=tmp_path / "cfg")
    with TestClient(app) as client:
        # Local path import
        r1 = client.post(
            "/api/v1/subtitle/import",
            json={"root_dir": str(show_dir), "source_path": str(zip_path), "episode_offset": 0},
        )
        assert r1.status_code == 200
        b1 = r1.json()["bindings"]
        assert len(b1) == 1
        assert b1[0]["language"] == "zh-Hans"
        assert b1[0]["needs_transcode"] is True

        # Multipart archive upload
        with open(zip_path, "rb") as fh:
            r2 = client.post(
                "/api/v1/subtitle/upload",
                data={"root_dir": str(show_dir), "episode_offset": "0"},
                files={"file": ("subs.zip", fh, "application/zip")},
            )
        assert r2.status_code == 200
        assert len(r2.json()["bindings"]) == 1


@pytest.mark.asyncio
async def test_multi_subgroup_subtitles_preserve_jellyfin_track_title(tmp_path: Path):
    """Multiple same-language subtitles from different subgroups should preserve .Airota.zh-Hans.ass & .UHA-WINGS.zh-Hans.ass."""
    db = Database(tmp_path / "test.db")
    await db.init()

    movie_dir = tmp_path / "KonoSuba Movie"
    movie_dir.mkdir()
    stem = "[VCB-Studio] Kono Subarashii Sekai ni Shukufuku wo! Movie [Ma10p_1080p][x265_flac]"
    (movie_dir / f"{stem}.mkv").write_bytes(b"movie")
    (movie_dir / f"{stem}.Airota.zh-hans.ass").write_text(SC_ASS, encoding="utf-8")
    (movie_dir / f"{stem}.UHA-WINGS.zh-hans.ass").write_text(SC_ASS, encoding="utf-8")

    cfg = AppConfig()
    cfg.subtitle.add_default_to_simplified = False
    scan = scan_directory(movie_dir)
    parsed = [parse_media_filename(v.path, root_dir=movie_dir, sibling_video_count=1) for v in scan.main_videos]
    bindings = match_same_dir_subtitles(scan.main_videos, parsed, scan.subtitles, cfg.subtitle)
    assert sorted(b.track_title for b in bindings) == ["Airota", "UHA-WINGS"]

    meta = MediaMetadata(
        source="tmdb",
        source_id="532067",
        media_type="movie",
        title="为美好的世界献上祝福！红传说",
        year=2019,
    )
    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        subtitle_bindings=bindings,
        rename_root_folder=True,
    )
    assert plan.can_execute is True
    assert not [i for i in plan.issues if i.code == "SUBTITLE_DISAMBIGUATED"]

    res = await execute_rename_plan(plan, db)
    assert res.status == "completed"
    renamed = tmp_path / "为美好的世界献上祝福！红传说 (2019)"
    assert (renamed / "为美好的世界献上祝福！红传说 (2019).Airota.zh-Hans.ass").exists()
    assert (renamed / "为美好的世界献上祝福！红传说 (2019).UHA-WINGS.zh-Hans.ass").exists()


@pytest.mark.asyncio
async def test_binary_mks_subtitle_paired_renamed_without_transcode_and_undo(tmp_path: Path):
    """Matroska .mks subtitle packs must be recognized as binary subtitles (never transcoded), stem-aligned, and undone cleanly."""
    db = Database(tmp_path / "test.db")
    await db.init()

    show_dir = tmp_path / "想要成为影之实力者 第一季[VCB-Studio] Kage no Jitsuryokusha ni Naritakute! [Ma10p_1080p]"
    show_dir.mkdir()
    stem = "[VCB-Studio] Kage no Jitsuryokusha ni Naritakute! [01][Ma10p_1080p][x265_flac]"
    (show_dir / f"{stem}.mkv").write_bytes(b"video-01")
    mks_payload = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01BINARY_MATROSKA_SUBTITLE_PACK"
    mks_file = show_dir / f"{stem}.mks"
    mks_file.write_bytes(mks_payload)

    scan = scan_directory(show_dir)
    assert len(scan.attachments) == 0
    assert [s.name for s in scan.subtitles] == [f"{stem}.mks"]

    parsed = [parse_media_filename(v.path, root_dir=show_dir, sibling_video_count=2) for v in scan.main_videos]
    cfg = AppConfig()
    bindings = match_same_dir_subtitles(scan.main_videos, parsed, scan.subtitles, cfg.subtitle)
    assert len(bindings) == 1
    assert bindings[0].is_binary is True
    assert bindings[0].needs_transcode is False
    assert bindings[0].language == "unknown"
    assert bindings[0].video_path is not None

    meta = MediaMetadata(source="tmdb", source_id="125949", media_type="tv", title="想要成为影之实力者！", year=2022)
    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        subtitle_bindings=bindings,
        rename_root_folder=True,
    )
    assert plan.can_execute is True

    res = await execute_rename_plan(plan, db)
    assert res.status == "completed"

    renamed_mks = tmp_path / "想要成为影之实力者！ (2022)" / "Season 1" / "[VCB-Studio] 想要成为影之实力者！ S01E01.mks"
    assert renamed_mks.exists()
    assert renamed_mks.read_bytes() == mks_payload

    undo_res = await execute_undo(res.batch_id, db)
    assert undo_res.status == "undone"
    assert mks_file.exists()
    assert mks_file.read_bytes() == mks_payload
