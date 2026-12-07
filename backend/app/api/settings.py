from __future__ import annotations

from fastapi import APIRouter, Request

from app.config import SECRET_MASK, AppConfig, ConfigManager
from app.core.jellyfin import JellyfinClient
from app.core.metadata.bangumi import BangumiClient
from app.core.metadata.tmdb import TmdbClient
from app.models.schemas import TestConnectionRequest

router = APIRouter(prefix="/api/v1/settings", tags=["settings"])


def _get_config_manager(request: Request) -> ConfigManager:
    return request.app.state.config_manager


@router.get("", response_model=AppConfig)
async def get_settings(request: Request) -> AppConfig:
    return _get_config_manager(request).get().masked()


@router.put("", response_model=AppConfig)
async def update_settings(payload: AppConfig, request: Request) -> AppConfig:
    updated = _get_config_manager(request).update(payload)
    return updated.masked()


@router.post("/test-connection")
async def test_connection(payload: TestConnectionRequest, request: Request) -> dict:
    cfg = _get_config_manager(request).get()
    proxy = cfg.network.proxy if payload.proxy is None else payload.proxy

    tmdb_key = cfg.metadata.tmdb_api_key
    if payload.tmdb_api_key is not None and payload.tmdb_api_key != SECRET_MASK:
        tmdb_key = payload.tmdb_api_key

    bgm_token = cfg.metadata.bangumi_token
    if payload.bangumi_token is not None and payload.bangumi_token != SECRET_MASK:
        bgm_token = payload.bangumi_token

    jf_url = cfg.jellyfin.url if payload.jellyfin_url is None else payload.jellyfin_url
    jf_key = cfg.jellyfin.api_key
    if payload.jellyfin_api_key is not None and payload.jellyfin_api_key != SECRET_MASK:
        jf_key = payload.jellyfin_api_key

    results: dict[str, dict] = {}
    if payload.target in ("all", "tmdb"):
        client = TmdbClient(
            api_key=tmdb_key,
            proxy=proxy,
            timeout=cfg.network.timeout,
            language_fallback=cfg.metadata.language_fallback,
        )
        results["tmdb"] = await client.test_connection()

    if payload.target in ("all", "bangumi"):
        client = BangumiClient(
            token=bgm_token,
            proxy=proxy,
            timeout=cfg.network.timeout,
        )
        results["bangumi"] = await client.test_connection()

    if payload.target in ("all", "jellyfin"):
        jf = JellyfinClient(url=jf_url, api_key=jf_key)
        results["jellyfin"] = await jf.test_connection()

    return {"results": results}
