from __future__ import annotations

from pathlib import Path

from app.config import AppConfig
from app.core.metadata.base import EpisodeInfo, MediaMetadata
from app.core.parser import parse_media_filename
from app.core.renamer.planner import build_rename_plan
from app.core.renamer.sanitizer import (
    sanitize_filename_component,
    truncate_utf8_bytes,
    utf8_byte_len,
)
from app.core.scanner import scan_directory


def test_forbidden_chars_sanitization():
    raw = 'Re:Zero? <Start> "Life" | In / Another \\ World * '
    assert (
        sanitize_filename_component(raw, mode="unicode")
        == "Re：Zero？ ＜Start＞ ”Life” ｜ In ／ Another ＼ World ＊"
    )
    assert sanitize_filename_component("CON", mode="unicode") == "CON_"


def test_utf8_truncation_never_splits_multibyte_chars():
    cjk = "超长中文番剧标题测试" * 20  # 300 chars = 900 UTF-8 bytes
    for limit in (10, 11, 12, 100, 199, 200, 220):
        truncated = truncate_utf8_bytes(cjk, limit)
        assert utf8_byte_len(truncated) <= limit
        # Must round-trip cleanly without decode errors
        assert truncated.encode("utf-8").decode("utf-8") == truncated


def test_cooperative_220_byte_truncation_preserves_s01e01_and_aligns_subtitle(tmp_path: Path):
    show_dir = tmp_path / "long_show"
    show_dir.mkdir()
    video = show_dir / "[VCB-Studio] LongShow 01.mkv"
    sub = show_dir / "[VCB-Studio] LongShow 01.zh-Hans.default.ass"
    video.write_bytes(b"video")
    sub.write_text("sub", encoding="utf-8")

    long_title = "关于我转生变成超长轻小说动画标题而且在异世界还要努力防止文件系统超出二百五十五字节上限这件事"
    long_ep_title = "第一话非常非常非常长的一整段单集副标题内容用于测试优先截断单集标题并且绝不破坏季集编号和字幕基名一致性"

    meta = MediaMetadata(
        source="tmdb",
        source_id="99999",
        media_type="tv",
        title=long_title,
        original_title=long_title,
        year=2024,
        seasons=[1],
        episodes={"1:1": EpisodeInfo(season=1, episode=1, title=long_ep_title)},
    )

    cfg = AppConfig()
    cfg.renamer.active_profile = "with_ep_title"
    cfg.renamer.max_filename_bytes = 220

    scan = scan_directory(show_dir)
    parsed = [parse_media_filename(v.path, root_dir=show_dir) for v in scan.main_videos]

    plan = build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=meta,
        config=cfg,
        profile_name="with_ep_title",
    )

    assert plan.can_execute is True
    video_op = next(op for op in plan.operations if op.item_type == "video")
    sub_op = next(op for op in plan.operations if op.item_type == "subtitle")

    video_name = Path(video_op.dst_path).name
    sub_name = Path(sub_op.dst_path).name

    # Both filenames must stay within 220 UTF-8 bytes
    assert utf8_byte_len(video_name) <= 220
    assert utf8_byte_len(sub_name) <= 220
    assert video_op.truncated is True

    # S01E01 anchor MUST remain completely intact
    assert "S01E01" in video_name
    assert "S01E01" in sub_name

    # Video and subtitle MUST share the exact same stem for Jellyfin auto-binding
    video_stem = video_name[: -len(".mkv")]
    sub_stem = sub_name[: -len(".zh-Hans.default.ass")]
    assert video_stem == sub_stem
    # Clean UTF-8 round-trip
    assert video_name.encode("utf-8").decode("utf-8") == video_name
