from __future__ import annotations

from pathlib import Path

from app.core.parser import parse_media_filename
from app.core.renamer.template import render_template
from app.core.scanner import scan_directory


def test_subgroup_variants_and_bracketed_title_preservation():
    template = "[{subgroup}] {title} S{season:02d}E{episode:02d}"

    # 1. 【字幕组】 full-width brackets normalized to []
    p1 = parse_media_filename("【字幕组】 86-不存在的战区- 01.mkv")
    assert p1.subgroup == "字幕组"
    assert p1.episode == 1
    out1 = render_template(
        template,
        {"subgroup": p1.subgroup, "title": "86-不存在的战区-", "season": 1, "episode": 1},
    )
    assert out1 == "[字幕组] 86-不存在的战区- S01E01"

    # 2. [VCB-Studio] standard square brackets
    p2 = parse_media_filename("[VCB-Studio] 86 [02][Ma10p_1080p][x265_flac].mkv")
    assert p2.subgroup == "VCB-Studio"
    assert p2.episode == 2
    out2 = render_template(
        template,
        {"subgroup": p2.subgroup, "title": "86-不存在的战区-", "season": 1, "episode": 2},
    )
    assert out2 == "[VCB-Studio] 86-不存在的战区- S01E02"

    # 3. No subgroup: must drop [] with zero leading spaces
    p3 = parse_media_filename("86-不存在的战区- S01E03.mkv")
    assert p3.subgroup == ""
    assert p3.season == 1
    assert p3.episode == 3
    out3 = render_template(
        template,
        {"subgroup": p3.subgroup, "title": "86-不存在的战区-", "season": 1, "episode": 3},
    )
    assert out3 == "86-不存在的战区- S01E03"

    # 4. 【我推的孩子】 without subgroup: brackets belong to title and must be preserved!
    p4 = parse_media_filename("【我推的孩子】 S01E01.mkv")
    assert p4.subgroup == ""
    assert p4.title == "【我推的孩子】"
    assert p4.season == 1
    assert p4.episode == 1
    out4 = render_template(
        template,
        {"subgroup": p4.subgroup, "title": "【我推的孩子】", "season": 1, "episode": 1},
    )
    assert out4 == "【我推的孩子】 S01E01"

    # 5. [VCB-Studio] + 【我推的孩子】: subgroup normalized, title brackets preserved!
    p5 = parse_media_filename("[VCB-Studio] 【我推的孩子】 01 [1080p].mkv")
    assert p5.subgroup == "VCB-Studio"
    assert p5.episode == 1
    out5 = render_template(
        template,
        {"subgroup": p5.subgroup, "title": "【我推的孩子】", "season": 1, "episode": 1},
    )
    assert out5 == "[VCB-Studio] 【我推的孩子】 S01E01"


def test_parser_fallback_formats_and_directory_context(tmp_path: Path):
    show_dir = tmp_path / "葬送的芙莉莲 (2023)"
    s2_dir = show_dir / "Season 2"
    s2_dir.mkdir(parents=True)

    f1 = s2_dir / "第05话.mkv"
    p1 = parse_media_filename(f1, root_dir=show_dir, sibling_video_count=2)
    assert p1.media_type == "tv"
    assert p1.season == 2
    assert p1.episode == 5
    assert p1.year == 2023
    assert p1.title == "葬送的芙莉莲"

    f2 = s2_dir / "[LoliHouse] Frieren - 12.5 [WebRip 1080p].mkv"
    p2 = parse_media_filename(f2, root_dir=show_dir, sibling_video_count=2)
    assert p2.subgroup == "LoliHouse"
    assert p2.is_special_decimal is True
    assert p2.episode_raw == "12.5"

    # Western movie via guessit
    movie_dir = tmp_path / "Inception (2010)"
    movie_dir.mkdir()
    m1 = movie_dir / "Inception.2010.1080p.BluRay.x264.mkv"
    pm = parse_media_filename(m1, root_dir=movie_dir, sibling_video_count=1)
    assert pm.media_type == "movie"
    assert pm.year == 2010
    assert "Inception" in pm.title


def test_scanner_protects_bd_subdirectories_and_classifies_extras(tmp_path: Path):
    root = tmp_path / "86_BD"
    (root / "Season 1").mkdir(parents=True)
    (root / "CDs").mkdir()
    (root / "Scans").mkdir()
    (root / "Fonts").mkdir()
    (root / "Extras").mkdir()
    (root / "BDMV").mkdir()

    (root / "Season 1" / "[UHA] 86 - 01.mkv").write_bytes(b"ep1")
    (root / "Season 1" / "[UHA] 86 - 01.zh-Hans.ass").write_text("sub1", encoding="utf-8")
    (root / "Season 1" / "[UHA] 86 - NCOP01.mkv").write_bytes(b"ncop")
    # Files inside protected dirs must NOT be scanned as main videos
    (root / "Extras" / "01_making.mkv").write_bytes(b"extra")
    (root / "CDs" / "01.flac").write_bytes(b"flac")
    (root / "Scans" / "booklet.jpg").write_bytes(b"jpg")
    (root / "Fonts" / "font.ttf").write_bytes(b"ttf")
    (root / "BDMV" / "00001.m2ts").write_bytes(b"bdmv")

    result = scan_directory(root)
    assert [e.name for e in result.main_videos] == ["[UHA] 86 - 01.mkv"]
    assert [e.name for e in result.extra_videos] == ["[UHA] 86 - NCOP01.mkv"]
    assert [e.name for e in result.subtitles] == ["[UHA] 86 - 01.zh-Hans.ass"]
    assert sorted(e.name for e in result.protected_dirs) == [
        "BDMV",
        "CDs",
        "Extras",
        "Fonts",
        "Scans",
    ]
