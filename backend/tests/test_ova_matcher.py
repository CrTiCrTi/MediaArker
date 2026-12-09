from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.metadata.base import EpisodeInfo, MediaMetadata
from app.core.ova_matcher import OvaAlignItemInput, align_ova_episodes
from app.main import create_app


def _make_konosuba_meta() -> MediaMetadata:
    meta = MediaMetadata(
        source="tmdb",
        source_id="65844",
        media_type="tv",
        title="为美好的世界献上祝福！",
        year=2016,
        seasons=[0, 1, 2],
    )
    for ep in range(1, 11):
        meta.set_episode(EpisodeInfo(season=1, episode=ep, title=f"S1E{ep}", air_date=f"2016-01-{ep:02d}"))
        meta.set_episode(EpisodeInfo(season=2, episode=ep, title=f"S2E{ep}", air_date=f"2017-01-{ep:02d}"))
    meta.set_episode(EpisodeInfo(season=0, episode=1, title="为这美好的项圈献上祝福！", air_date="2016-06-24"))
    meta.set_episode(EpisodeInfo(season=0, episode=2, title="为这美好的艺术献上祝福！", air_date="2017-07-24"))
    meta.set_episode(EpisodeInfo(season=0, episode=3, title="红传说", air_date="2019-08-30"))
    return meta


def test_align_ova_detects_exceeded_season_count_and_matches_by_air_date(tmp_path: Path):
    """[11(OVA)] exceeding TMDB S1 (10 eps) and S2 (10 eps) auto-maps to S00E01 & S00E02 via air_date."""
    meta = _make_konosuba_meta()
    items = [
        OvaAlignItemInput(src_path="/s1/01.mkv", filename="01.mkv", rel_path="s1/01.mkv", season=1, episode=1),
        OvaAlignItemInput(
            src_path="/s1/11_ova.mkv",
            filename="[VCB-Studio] KonoSuba [11(OVA)].mkv",
            rel_path="s1/11_ova.mkv",
            season=1,
            episode=11,
            has_ova_tag=True,
        ),
        OvaAlignItemInput(src_path="/s2/01.mkv", filename="01.mkv", rel_path="s2/01.mkv", season=2, episode=1),
        OvaAlignItemInput(
            src_path="/s2/11_ova.mkv",
            filename="[VCB-Studio] KonoSuba 2 [11(OVA)].mkv",
            rel_path="s2/11_ova.mkv",
            season=2,
            episode=11,
            has_ova_tag=True,
        ),
    ]

    res = align_ova_episodes(items, meta)
    by_path = {s.src_path: s for s in res.suggestions}
    assert by_path["/s1/11_ova.mkv"].season == 0
    assert by_path["/s1/11_ova.mkv"].episode == 1
    assert by_path["/s1/11_ova.mkv"].matched_title == "为这美好的项圈献上祝福！"

    assert by_path["/s2/11_ova.mkv"].season == 0
    assert by_path["/s2/11_ova.mkv"].episode == 2
    assert by_path["/s2/11_ova.mkv"].matched_title == "为这美好的艺术献上祝福！"


def test_align_ova_avoids_occupied_specials_and_matches_darkness_window(tmp_path: Path):
    """Importing Season 3 (Darkness) OVAs into a show that already has Specials S00E01-E06 auto-aligns to S00E07-E09."""
    show_root = tmp_path / "出包王女 (2008)"
    specials = show_root / "Specials"
    specials.mkdir(parents=True)
    for ep in range(1, 7):
        (specials / f"[VCB-Studio] 出包王女 S00E{ep:02d}.mkv").write_bytes(b"existing-ova")

    meta = MediaMetadata(
        source="tmdb",
        source_id="34742",
        media_type="tv",
        title="出包王女",
        year=2008,
        seasons=[0, 1, 2, 3],
    )
    for ep in range(1, 13):
        meta.set_episode(EpisodeInfo(season=3, episode=ep, title=f"Darkness E{ep}", air_date=f"2012-10-{ep:02d}"))
    for ep in range(1, 7):
        meta.set_episode(EpisodeInfo(season=0, episode=ep, title=f"S1 OVA {ep}", air_date=f"2009-04-{ep:02d}"))
    for idx, ep in enumerate(range(7, 13), start=1):
        meta.set_episode(EpisodeInfo(season=0, episode=ep, title=f"Darkness OVA {idx}", air_date=f"2012-08-{10 + idx:02d}"))

    items = [
        OvaAlignItemInput(src_path="/d/01.mkv", filename="01.mkv", rel_path="01.mkv", season=3, episode=1),
        OvaAlignItemInput(src_path="/d/ova1.mkv", filename="[OVA01].mkv", rel_path="[OVA01].mkv", season=0, episode=1, has_ova_tag=True),
        OvaAlignItemInput(src_path="/d/ova2.mkv", filename="[OVA02].mkv", rel_path="[OVA02].mkv", season=0, episode=2, has_ova_tag=True),
        OvaAlignItemInput(src_path="/d/ova3.mkv", filename="[OVA03].mkv", rel_path="[OVA03].mkv", season=0, episode=3, has_ova_tag=True),
    ]

    res = align_ova_episodes(items, meta, target_root=show_root)
    assert res.occupied_special_episodes == [1, 2, 3, 4, 5, 6]
    by_path = {s.src_path: s for s in res.suggestions}
    assert by_path["/d/ova1.mkv"].episode == 7
    assert by_path["/d/ova2.mkv"].episode == 8
    assert by_path["/d/ova3.mkv"].episode == 9
    assert by_path["/d/ova1.mkv"].matched_title == "Darkness OVA 1"


def test_align_ova_api_endpoint_and_fallback_without_air_dates(tmp_path: Path):
    """API endpoint scans existing target Specials and avoids occupied S00E01-E02 even when TMDB dates are absent."""
    lib = tmp_path / "lib"
    src_s2 = lib / "Show_S2"
    existing_target = lib / "示例番剧 (2024)"
    src_s2.mkdir(parents=True)
    (existing_target / "Specials").mkdir(parents=True)
    (existing_target / "Specials" / "示例番剧 S00E01.mkv").write_bytes(b"old1")
    (existing_target / "Specials" / "示例番剧 S00E02.mkv").write_bytes(b"old2")

    app = create_app(config_dir=tmp_path / "cfg")
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/workspace/align-ova",
            json={
                "root_dir": str(src_s2),
                "mode": "rename",
                "rename_root_folder": True,
                "metadata": {
                    "source": "bangumi",
                    "source_id": "123",
                    "media_type": "tv",
                    "title": "示例番剧",
                    "year": 2024,
                    "seasons": [0, 1, 2],
                    "episodes": {},
                },
                "items": [
                    {
                        "src_path": str(src_s2 / "[OVA01].mkv"),
                        "filename": "[OVA01].mkv",
                        "rel_path": "[OVA01].mkv",
                        "season": 0,
                        "episode": 1,
                        "has_ova_tag": True,
                        "is_special_decimal": False,
                        "episode_raw": "01",
                        "ignore": False,
                    }
                ],
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["occupied_special_episodes"] == [1, 2]
        assert data["suggestions"][0]["season"] == 0
        assert data["suggestions"][0]["episode"] == 3
