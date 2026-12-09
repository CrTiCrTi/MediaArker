from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Literal

import httpx

from app.config import AppConfig
from app.core.metadata.bangumi import BangumiClient
from app.core.metadata.base import MediaMetadata, SearchCandidate
from app.core.metadata.tmdb import TmdbClient
from app.db.database import Database

PV_NOISE_RE = re.compile(r"(?i)(?:特别\s*PV|\bPV\b|\bCM\b|预告|プロモーション|スペシャルPV|Teaser|Trailer)")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _rank_candidates(
    query: str,
    candidates: list[SearchCandidate],
    year: int | None = None,
) -> list[SearchCandidate]:
    """
    Rank candidates balancing:
      1. Direct title/original_title similarity
      2. Provider's native search rank (preserves alias matches like 'EIGHTY SIX' -> '86 -不存在的战区-')
      3. Year match & provider rating/popularity signal
      4. Penalty for PV/CM/Trailer entries when searching for main shows
    """
    q_norm = query.strip().lower()
    scored: list[tuple[float, SearchCandidate]] = []
    total = max(len(candidates), 1)

    for idx, cand in enumerate(candidates):
        t1 = SequenceMatcher(None, q_norm, cand.title.strip().lower()).ratio()
        t2 = SequenceMatcher(None, q_norm, cand.original_title.strip().lower()).ratio()
        sim = max(t1, t2)

        # Preserve provider's native relevance ordering (especially for alias matches)
        provider_rank_bonus = 0.35 * (1.0 - idx / total)

        # Quality signal: non-zero rating/popularity + known air year
        quality_bonus = 0.0
        if cand.score > 0:
            quality_bonus += min(0.2, cand.score / 50.0)
        if cand.year is not None:
            quality_bonus += 0.08

        year_bonus = 0.0
        if year is not None and cand.year is not None:
            if cand.year == year:
                year_bonus = 0.3
            elif abs(cand.year - year) == 1:
                year_bonus = 0.1
            else:
                year_bonus = -0.15

        pv_penalty = 0.0
        if PV_NOISE_RE.search(cand.title) or PV_NOISE_RE.search(cand.original_title):
            pv_penalty = -0.6

        final_score = round(sim + provider_rank_bonus + quality_bonus + year_bonus + pv_penalty, 4)
        updated = cand.model_copy(update={"score": final_score})
        scored.append((final_score, updated))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [c for _, c in scored]


class MetadataResolver:
    """Dual-source (TMDB + Bangumi) metadata resolver with SQLite TTL caching."""

    def __init__(
        self,
        config: AppConfig,
        db: Database,
        *,
        tmdb_transport: httpx.AsyncBaseTransport | None = None,
        bangumi_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self.tmdb = TmdbClient(
            api_key=config.metadata.tmdb_api_key,
            proxy=config.network.proxy,
            timeout=config.network.timeout,
            language_fallback=config.metadata.language_fallback,
            transport=tmdb_transport,
        )
        self.bangumi = BangumiClient(
            token=config.metadata.bangumi_token,
            proxy=config.network.proxy,
            timeout=config.network.timeout,
            transport=bangumi_transport,
        )

    async def _cache_get(self, cache_key: str) -> str | None:
        if self.config.metadata.cache_ttl_days <= 0:
            return None
        now_iso = _utc_now().isoformat()
        async with self.db.connection() as conn:
            cursor = await conn.execute(
                "SELECT payload_json, expires_at FROM metadata_cache WHERE cache_key = ?",
                (cache_key,),
            )
            row = await cursor.fetchone()
            if not row:
                return None
            if row["expires_at"] <= now_iso:
                await conn.execute(
                    "DELETE FROM metadata_cache WHERE cache_key = ?",
                    (cache_key,),
                )
                await conn.commit()
                return None
            return row["payload_json"]

    async def _cache_set(self, cache_key: str, source: str, payload_json: str) -> None:
        ttl_days = self.config.metadata.cache_ttl_days
        if ttl_days <= 0:
            return
        now = _utc_now()
        expires = now + timedelta(days=ttl_days)
        async with self.db.connection() as conn:
            await conn.execute(
                """
                INSERT INTO metadata_cache (cache_key, source, payload_json, updated_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at,
                    expires_at = excluded.expires_at
                """,
                (cache_key, source, payload_json, now.isoformat(), expires.isoformat()),
            )
            await conn.commit()

    async def search(
        self,
        query: str,
        media_type: Literal["tv", "movie"] = "tv",
        *,
        source: Literal["tmdb", "bangumi", "auto"] = "auto",
        year: int | None = None,
        force_refresh: bool = False,
    ) -> list[SearchCandidate]:
        explicit_source = source != "auto"
        sources: list[Literal["tmdb", "bangumi"]]
        if source == "auto":
            sources = list(self.config.metadata.anime_source_priority)
        else:
            sources = [source]

        all_candidates: list[SearchCandidate] = []
        lang = self.config.metadata.preferred_language

        for src in sources:
            if src == "tmdb" and not self.config.metadata.tmdb_api_key:
                if explicit_source:
                    raise ValueError(
                        "TMDB API Key 未配置，请先在「系统设置」填写 TMDB API Key，或切换至 Bangumi 搜索"
                    )
                continue

            cache_key = f"{src}:search:{media_type}:{query.strip().lower()}:{year or ''}:{lang}"
            cached = None if force_refresh else await self._cache_get(cache_key)
            if cached is not None:
                items = [SearchCandidate.model_validate(x) for x in json.loads(cached)]
            else:
                try:
                    if src == "tmdb":
                        items = await self.tmdb.search(query, media_type, year=year, language=lang)
                    else:
                        items = await self.bangumi.search(query, media_type, year=year)
                except Exception as exc:
                    if explicit_source:
                        raise RuntimeError(
                            f"{src.upper()} 搜索失败（请检查网络代理或密钥）：{exc}"
                        ) from exc
                    items = []
                if items:
                    await self._cache_set(
                        cache_key,
                        src,
                        json.dumps([x.model_dump(mode="json") for x in items], ensure_ascii=False),
                    )
            all_candidates.extend(items)
            if source == "auto" and items:
                break

        return _rank_candidates(query, all_candidates, year=year)

    async def get_detail(
        self,
        source: Literal["tmdb", "bangumi"],
        source_id: str,
        media_type: Literal["tv", "movie"] = "tv",
        *,
        seasons: list[int] | None = None,
        force_refresh: bool = False,
    ) -> MediaMetadata:
        if source == "tmdb" and not self.config.metadata.tmdb_api_key:
            raise ValueError("TMDB API Key 未配置，请在「系统设置」填写 TMDB API Key")

        lang = self.config.metadata.preferred_language
        seasons_key = ",".join(str(s) for s in sorted(set(seasons))) if seasons else "default"
        cache_key = f"{source}:detail:{media_type}:{source_id}:{seasons_key}:{lang}"

        if not force_refresh:
            cached = await self._cache_get(cache_key)
            if cached is not None:
                cached_meta = MediaMetadata.model_validate_json(cached)
                if not (source == "tmdb" and media_type == "tv" and cached_meta.seasons and not cached_meta.season_infos):
                    return cached_meta

        if source == "tmdb":
            meta = await self.tmdb.get_detail(source_id, media_type, seasons=seasons)
        else:
            target_season = seasons[0] if seasons else 1
            meta = await self.bangumi.get_detail(source_id, media_type, season=target_season)

        await self._cache_set(cache_key, source, meta.model_dump_json())
        return meta
