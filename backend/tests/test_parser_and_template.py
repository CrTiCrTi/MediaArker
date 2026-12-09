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


def test_multi_season_sequel_digit_and_bracketed_episode_parsing(tmp_path: Path):
    """Trailing sequel digits like '...wo! 2 [03]' must parse as S02E03, not S01E02."""
    from app.config import AppConfig
    from app.core.metadata.base import MediaMetadata
    from app.core.renamer.planner import build_rename_plan
    from app.core.subtitle.matcher import match_same_dir_subtitles

    root = tmp_path / "为美好世界献上祝福[VCB-Studio] KonoSuba"
    s1_dir = root / "素晴1 [VCB-Studio] Kono Subarashii Sekai ni Shukufuku wo! [Ma10p_1080p]"
    s2_dir = root / "素晴2 [VCB-Studio] Kono Subarashii Sekai ni Shukufuku wo! 2 [Ma10p_1080p]"
    s1_dir.mkdir(parents=True)
    s2_dir.mkdir(parents=True)

    for ep in range(1, 4):
        v1 = s1_dir / f"[VCB-Studio] Kono Subarashii Sekai ni Shukufuku wo! [{ep:02d}][Ma10p_1080p][x265_flac_aac].mkv"
        v1.write_bytes(f"s1e{ep}".encode())
        (s1_dir / f"{v1.stem}.zh-hant.cs.ass").write_text("Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,測試\n", encoding="utf-8")

    for ep in range(1, 6):
        v2 = s2_dir / f"[VCB-Studio] Kono Subarashii Sekai ni Shukufuku wo! 2 [{ep:02d}][Ma10p_1080p][x265_flac_aac].mkv"
        v2.write_bytes(f"s2e{ep}".encode())
        (s2_dir / f"{v2.stem}.zh-hant.cs.ass").write_text("Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,測試\n", encoding="utf-8")

    scan = scan_directory(root)
    parsed = [
        parse_media_filename(v.path, root_dir=root, sibling_video_count=len(scan.main_videos))
        for v in scan.main_videos
    ]
    by_name = {p.filename: p for p in parsed}

    for ep in range(1, 4):
        p = by_name[f"[VCB-Studio] Kono Subarashii Sekai ni Shukufuku wo! [{ep:02d}][Ma10p_1080p][x265_flac_aac].mkv"]
        assert p.season == 1
        assert p.episode == ep

    for ep in range(1, 6):
        p = by_name[f"[VCB-Studio] Kono Subarashii Sekai ni Shukufuku wo! 2 [{ep:02d}][Ma10p_1080p][x265_flac_aac].mkv"]
        assert p.season == 2
        assert p.episode == ep
        assert p.title == "Kono Subarashii Sekai ni Shukufuku wo!"

    cfg = AppConfig()
    bindings = match_same_dir_subtitles(scan.main_videos, parsed, scan.subtitles, cfg.subtitle)
    assert all(b.video_path is not None and b.language == "zh-Hant" for b in bindings)

    meta = MediaMetadata(
        source="tmdb",
        source_id="65844",
        media_type="tv",
        title="为美好的世界献上祝福！",
        year=2016,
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
    assert not [i for i in plan.issues if i.severity == "error"]
    dst_names = {Path(op.dst_path).parent.name + "/" + Path(op.dst_path).name for op in plan.operations}
    assert "Season 1/[VCB-Studio] 为美好的世界献上祝福！ S01E01.mkv" in dst_names
    assert "Season 2/[VCB-Studio] 为美好的世界献上祝福！ S02E01.mkv" in dst_names
    assert "Season 2/[VCB-Studio] 为美好的世界献上祝福！ S02E05.mkv" in dst_names
    assert "Season 2/[VCB-Studio] 为美好的世界献上祝福！ S02E05.zh-Hant.ass" in dst_names

    # Additional sequel / non-sequel edge cases
    p_sg0 = parse_media_filename("[VCB-Studio] Steins;Gate 0 [03][Ma10p_1080p].mkv")
    assert p_sg0.season == 1 and p_sg0.episode == 3

    p_ov2 = parse_media_filename("[VCB-Studio] Overlord II [03][Ma10p_1080p].mkv")
    assert p_ov2.season == 2 and p_ov2.episode == 3 and p_ov2.title == "Overlord"

    p_mp3 = parse_media_filename("[VCB-Studio] Mob Psycho 100 III [05][Ma10p_1080p].mkv")
    assert p_mp3.season == 3 and p_mp3.episode == 5 and p_mp3.title == "Mob Psycho 100"

    p_dash = parse_media_filename("[LoliHouse] Kono Subarashii Sekai ni Shukufuku wo! 2 - 03 [WebRip 1080p].mkv")
    assert p_dash.season == 2 and p_dash.episode == 3

    p_range = parse_media_filename("[VCB-Studio] Chuunibyou demo Koi ga Shitai! 2 [01-02][Ma10p_1080p].mkv")
    assert p_range.season == 2 and p_range.episode == 1 and p_range.episode_end == 2

    p_abs = parse_media_filename("[Sub] Show Name - 03 [27][1080p].mkv")
    assert p_abs.season == 1 and p_abs.episode == 3

    p_chap = parse_media_filename(
        Path("Princess Principal") / "[Airota&VCB-Studio] Crown Handler Chapter 2 [Ma10p_1080p]" / "[Airota&VCB-Studio] Crown Handler Chapter 2 [01][Ma10p_1080p].mkv",
        root_dir=Path("Princess Principal"),
    )
    assert p_chap.season == 1 and p_chap.episode == 1

    # [11(OVA)], [12END], and all-bracket [Subgroup][Title][Ep][Tech] forms
    p_ova1 = parse_media_filename(
        root / "素晴1 [VCB-Studio] Kono Subarashii Sekai ni Shukufuku wo! [Ma10p_1080p]" / "[VCB-Studio] Kono Subarashii Sekai ni Shukufuku wo! [11(OVA)][Ma10p_1080p][x265_flac].mkv",
        root_dir=root,
    )
    assert p_ova1.subgroup == "VCB-Studio" and p_ova1.season == 1 and p_ova1.episode == 11

    p_ova2 = parse_media_filename(
        root / "素晴2 [VCB-Studio] Kono Subarashii Sekai ni Shukufuku wo! 2 [Ma10p_1080p]" / "[VCB-Studio] Kono Subarashii Sekai ni Shukufuku wo! 2 [11(OVA)][Ma10p_1080p][x265_flac].mkv",
        root_dir=root,
    )
    assert p_ova2.subgroup == "VCB-Studio" and p_ova2.season == 2 and p_ova2.episode == 11

    p_end = parse_media_filename("[Airota][Kono Subarashii Sekai ni Bakuen wo!][12END][1080p HEVC-10bit AAC ASS].mkv")
    assert p_end.subgroup == "Airota" and p_end.episode == 12 and p_end.title == "Kono Subarashii Sekai ni Bakuen wo!"

    p_oshi_br = parse_media_filename("【我推的孩子】 [01][1080p].mkv")
    assert p_oshi_br.subgroup == "" and p_oshi_br.title == "【我推的孩子】" and p_oshi_br.episode == 1
