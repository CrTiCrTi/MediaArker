from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.config import SECRET_MASK, AppConfig, ConfigManager
from app.core.metadata.bangumi import BangumiClient
from app.core.metadata.resolver import MetadataResolver
from app.core.metadata.tmdb import TmdbClient
from app.db.database import Database


@pytest.mark.asyncio
async def test_tmdb_language_fallback_and_detail():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.url.path}?{request.url.query.decode()}")
        if request.url.path == "/3/tv/100":
            return httpx.Response(
                200,
                json={
                    "id": 100,
                    "name": "OriginalJP",
                    "original_name": "OriginalJP",
                    "first_air_date": "2021-04-11",
                    "seasons": [{"season_number": 1}],
                    "translations": {
                        "translations": [
                            {"iso_639_1": "zh", "iso_3166_1": "TW", "data": {"name": "86－不存在的戰區－"}},
                            {"iso_639_1": "en", "iso_3166_1": "US", "data": {"name": "86 EIGHTY-SIX"}},
                        ]
                    },
                },
            )
        if request.url.path == "/3/tv/100/season/1":
            lang = request.url.params.get("language")
            if lang == "zh-CN":
                return httpx.Response(
                    200,
                    json={"episodes": [{"episode_number": 1, "name": "第 1 集", "air_date": "2021-04-11"}]},
                )
            return httpx.Response(
                200,
                json={"episodes": [{"episode_number": 1, "name": "送葬者", "air_date": "2021-04-11"}]},
            )
        return httpx.Response(404)

    client = TmdbClient(
        api_key="test-key",
        language_fallback=["zh-CN", "zh-TW", "ja", "en"],
        transport=httpx.MockTransport(handler),
    )
    meta = await client.get_detail("100", media_type="tv", seasons=[1])
    assert meta.title == "86－不存在的戰區－"
    assert meta.year == 2021
    ep1 = meta.get_episode(1, 1)
    assert ep1 is not None
    assert ep1.title == "送葬者"


@pytest.mark.asyncio
async def test_bangumi_prequel_chain_year_tracing_and_cycle_guard():
    subjects = {
        "300": {"id": 300, "name": "Show S3", "name_cn": "测试番剧 第三季", "date": "2025-04-01"},
        "200": {"id": 200, "name": "Show S2", "name_cn": "测试番剧 第二季", "date": "2023-04-01"},
        "100": {"id": 100, "name": "Show S1", "name_cn": "测试番剧", "date": "2021-04-01"},
    }
    relations = {
        "300": [{"id": 200, "type": 2, "relation": "前传"}],
        "200": [{"id": 100, "type": 2, "relation": "前传"}],
        # Deliberate cycle back to 300 to test cycle guard
        "100": [{"id": 300, "type": 2, "relation": "前传"}],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/relations"):
            sid = path.split("/")[-2]
            return httpx.Response(200, json=relations.get(sid, []))
        if path.startswith("/v0/subjects/"):
            sid = path.split("/")[-1]
            return httpx.Response(200, json=subjects[sid])
        if path == "/v0/episodes":
            return httpx.Response(
                200,
                json={"data": [{"ep": 1, "sort": 1, "name": "EP1", "name_cn": "序章"}]},
            )
        return httpx.Response(404)

    client = BangumiClient(transport=httpx.MockTransport(handler))
    meta = await client.get_detail("300", media_type="tv", season=3)
    assert meta.title == "测试番剧 第三季"
    assert meta.year == 2021  # Traced back to Season 1!
    ep1 = meta.get_episode(3, 1)
    assert ep1 is not None and ep1.title == "序章"


@pytest.mark.asyncio
async def test_resolver_sqlite_cache_and_config_secret_masking(tmp_path: Path):
    cfg_mgr = ConfigManager(config_dir=tmp_path / "cfg")
    cfg = cfg_mgr.load()
    cfg.metadata.tmdb_api_key = "real-secret-tmdb-key"
    cfg_mgr.save(cfg)

    # Masking check: updating with masked key must keep original secret intact
    masked = cfg_mgr.get().masked()
    assert masked.metadata.tmdb_api_key == SECRET_MASK
    masked.network.proxy = "http://127.0.0.1:7890"
    cfg_mgr.update(masked)
    reloaded = cfg_mgr.load()
    assert reloaded.metadata.tmdb_api_key == "real-secret-tmdb-key"
    assert reloaded.network.proxy == "http://127.0.0.1:7890"

    # SQLite WAL + metadata cache hit test
    db = Database(tmp_path / "cfg" / "mediaarker.db")
    await db.init()
    async with db.connection() as conn:
        cur = await conn.execute("PRAGMA journal_mode;")
        mode = (await cur.fetchone())[0]
        assert mode.lower() == "wal"

    hit_count = 0

    def tmdb_handler(request: httpx.Request) -> httpx.Response:
        nonlocal hit_count
        hit_count += 1
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": 42,
                        "name": "葬送的芙莉莲",
                        "original_name": "葬送のフリーレン",
                        "first_air_date": "2023-09-29",
                        "popularity": 100.0,
                    }
                ]
            },
        )

    resolver = MetadataResolver(
        reloaded,
        db,
        tmdb_transport=httpx.MockTransport(tmdb_handler),
    )

    first = await resolver.search("葬送的芙莉莲", media_type="tv", source="tmdb", year=2023)
    second = await resolver.search("葬送的芙莉莲", media_type="tv", source="tmdb", year=2023)
    assert len(first) == 1 and first[0].source_id == "42"
    assert len(second) == 1 and second[0].source_id == "42"
    assert hit_count == 1  # Second call served directly from SQLite cache!

    # Force refresh bypasses cache
    await resolver.search(
        "葬送的芙莉莲", media_type="tv", source="tmdb", year=2023, force_refresh=True
    )
    assert hit_count == 2


@pytest.mark.asyncio
async def test_rank_candidates_penalizes_pv_and_explicit_tmdb_without_key_errors(tmp_path: Path):
    from app.core.metadata.base import SearchCandidate
    from app.core.metadata.resolver import _rank_candidates

    # Simulate exact Bangumi response for query "EIGHTY SIX"
    raw = [
        SearchCandidate(
            source="bangumi",
            source_id="331887",
            media_type="tv",
            title="86 -不存在的战区- 第2部分",
            original_title="86―エイティシックス― 第2クール",
            year=2021,
            score=8.0,
        ),
        SearchCandidate(
            source="bangumi",
            source_id="663762",
            media_type="tv",
            title="《机动战士高达 Eight》特别PV",
            original_title="「機動戦士ガンダムエイト」スペシャルPV",
            year=None,
            score=0.0,
        ),
    ]
    ranked = _rank_candidates("EIGHTY SIX", raw)
    assert ranked[0].source_id == "331887"

    # Explicit TMDB search with no API key must raise a clear error instead of returning []
    db = Database(tmp_path / "err.db")
    await db.init()
    cfg = AppConfig()
    cfg.metadata.tmdb_api_key = ""
    resolver = MetadataResolver(cfg, db)
    with pytest.raises(ValueError, match="TMDB API Key 未配置"):
        await resolver.search("86-不存在的战区-", source="tmdb")


def test_scan_prefers_cjk_folder_title_over_english_rip_filename(tmp_path: Path):
    from fastapi.testclient import TestClient
    from app.main import create_app

    show_dir = tmp_path / "86-不存在的战区-"
    show_dir.mkdir()
    (show_dir / "[UHA-WINGS&VCB-Studio] EIGHTY SIX 1.mkv").write_bytes(b"ep1")
    (show_dir / "[UHA-WINGS&VCB-Studio] EIGHTY SIX 2.mkv").write_bytes(b"ep2")

    app = create_app(config_dir=tmp_path / "cfg")
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/workspace/scan",
            json={"root_dir": str(show_dir), "auto_match_metadata": False},
        )
        assert resp.status_code == 200
        assert resp.json()["inferred_title"] == "86-不存在的战区"

        # Explicit TMDB search without key returns HTTP 400 with clear Chinese message
        s_resp = client.get(
            "/api/v1/metadata/search",
            params={"query": "86-不存在的战区-", "source": "tmdb"},
        )
        assert s_resp.status_code == 400
        assert "TMDB API Key" in s_resp.json()["detail"]

        # Noisy BD release folder with short CJK nickname prefix must prefer clean file_title
        parent_show = tmp_path / "为美好世界献上祝福[VCB-Studio] KonoSuba"
        release_dir = parent_show / "素晴1 [VCB-Studio] Kono Subarashii Sekai ni Shukufuku wo! [Ma10p_1080p]"
        release_dir.mkdir(parents=True)
        (release_dir / "[VCB-Studio] Kono Subarashii Sekai ni Shukufuku wo! [01][Ma10p_1080p][x265_flac_aac].mkv").write_bytes(b"ep1")
        r2 = client.post(
            "/api/v1/workspace/scan",
            json={"root_dir": str(release_dir), "auto_match_metadata": False},
        )
        assert r2.status_code == 200
        data2 = r2.json()
        assert data2["inferred_title"] == "Kono Subarashii Sekai ni Shukufuku wo!"
        assert "Kono Subarashii Sekai ni Shukufuku wo!" in data2["search_queries"]
        assert "为美好世界献上祝福" in data2["search_queries"]
