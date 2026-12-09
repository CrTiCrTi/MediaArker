from __future__ import annotations

import time
from typing import Any, Literal

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.core.metadata.base import (
    EpisodeInfo,
    MediaMetadata,
    SearchCandidate,
    SeasonInfo,
    build_async_http_client,
    extract_year,
)

TMDB_API_BASE = "https://api.themoviedb.org/3"
TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p/w300"


class TmdbClient:
    """Async TMDB v3 client supporting API key / Bearer token, proxy, and language fallback."""

    def __init__(
        self,
        api_key: str,
        *,
        proxy: str = "",
        timeout: int = 15,
        language_fallback: list[str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self.proxy = proxy
        self.timeout = timeout
        self.language_fallback = language_fallback or ["zh-CN", "zh-TW", "ja", "en"]
        self.transport = transport

    def _auth(self) -> tuple[dict[str, str], dict[str, str]]:
        headers = {"Accept": "application/json"}
        params: dict[str, str] = {}
        if not self.api_key:
            return headers, params
        # v4 Read Access Token is a JWT (long string starting with eyJ or > 40 chars)
        if self.api_key.startswith("eyJ") or len(self.api_key) > 40:
            headers["Authorization"] = f"Bearer {self.api_key}"
        else:
            params["api_key"] = self.api_key
        return headers, params

    @retry(
        retry=retry_if_exception_type((httpx.TransportError, httpx.TimeoutException)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4),
        reraise=True,
    )
    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.api_key:
            raise ValueError("TMDB API key is not configured")
        headers, auth_params = self._auth()
        merged_params = {**auth_params, **(params or {})}
        async with build_async_http_client(
            proxy=self.proxy,
            timeout=self.timeout,
            headers=headers,
            transport=self.transport,
        ) as client:
            resp = await client.get(f"{TMDB_API_BASE}{path}", params=merged_params)
            resp.raise_for_status()
            return resp.json()

    async def test_connection(self) -> dict[str, Any]:
        if not self.api_key:
            return {"ok": False, "latency_ms": 0, "message": "TMDB API Key 未配置"}
        start = time.perf_counter()
        try:
            await self._get("/configuration")
            latency = int((time.perf_counter() - start) * 1000)
            return {"ok": True, "latency_ms": latency, "message": "连接成功"}
        except Exception as exc:
            latency = int((time.perf_counter() - start) * 1000)
            return {"ok": False, "latency_ms": latency, "message": str(exc)}

    async def search(
        self,
        query: str,
        media_type: Literal["tv", "movie"] = "tv",
        *,
        year: int | None = None,
        language: str | None = None,
    ) -> list[SearchCandidate]:
        lang = language or self.language_fallback[0]
        endpoint = "/search/tv" if media_type == "tv" else "/search/movie"
        params: dict[str, Any] = {"query": query, "language": lang, "include_adult": "false"}
        if year is not None:
            params["first_air_date_year" if media_type == "tv" else "year"] = year

        data = await self._get(endpoint, params=params)
        results = data.get("results") or []
        candidates: list[SearchCandidate] = []
        for item in results[:10]:
            title = (
                item.get("name") or item.get("original_name") or ""
                if media_type == "tv"
                else item.get("title") or item.get("original_title") or ""
            )
            original_title = (
                item.get("original_name") or ""
                if media_type == "tv"
                else item.get("original_title") or ""
            )
            date_key = "first_air_date" if media_type == "tv" else "release_date"
            poster_path = item.get("poster_path")
            candidates.append(
                SearchCandidate(
                    source="tmdb",
                    source_id=str(item["id"]),
                    media_type=media_type,
                    title=title,
                    original_title=original_title,
                    year=extract_year(item.get(date_key)),
                    overview=item.get("overview") or None,
                    poster_url=f"{TMDB_IMAGE_BASE}{poster_path}" if poster_path else None,
                    score=float(item.get("popularity") or 0.0),
                )
            )
        return candidates

    def _pick_translation_title(
        self,
        translations: list[dict[str, Any]],
        fallback_langs: list[str],
        media_type: Literal["tv", "movie"],
    ) -> str | None:
        field = "name" if media_type == "tv" else "title"
        by_tag: dict[str, str] = {}
        for tr in translations:
            iso_639 = (tr.get("iso_639_1") or "").lower()
            iso_3166 = (tr.get("iso_3166_1") or "").upper()
            data = tr.get("data") or {}
            val = (data.get(field) or "").strip()
            if not val:
                continue
            full_tag = f"{iso_639}-{iso_3166}" if iso_3166 else iso_639
            by_tag.setdefault(full_tag.lower(), val)
            by_tag.setdefault(iso_639, val)

        for lang in fallback_langs:
            low = lang.lower()
            if low in by_tag:
                return by_tag[low]
            short = low.split("-")[0]
            if short in by_tag:
                return by_tag[short]
        return None

    async def get_detail(
        self,
        source_id: str,
        media_type: Literal["tv", "movie"] = "tv",
        *,
        seasons: list[int] | None = None,
    ) -> MediaMetadata:
        primary_lang = self.language_fallback[0]
        endpoint = f"/tv/{source_id}" if media_type == "tv" else f"/movie/{source_id}"
        data = await self._get(
            endpoint,
            params={"language": primary_lang, "append_to_response": "translations"},
        )

        original_title = (
            data.get("original_name") or ""
            if media_type == "tv"
            else data.get("original_title") or ""
        )
        title = (
            (data.get("name") or "").strip()
            if media_type == "tv"
            else (data.get("title") or "").strip()
        )

        # Apply language fallback via appended translations if primary language returned empty or original
        translations = (data.get("translations") or {}).get("translations") or []
        if translations and (not title or title == original_title):
            fallback_title = self._pick_translation_title(
                translations, self.language_fallback, media_type
            )
            if fallback_title:
                title = fallback_title
        if not title:
            title = original_title

        date_key = "first_air_date" if media_type == "tv" else "release_date"
        poster_path = data.get("poster_path")
        meta = MediaMetadata(
            source="tmdb",
            source_id=str(source_id),
            media_type=media_type,
            title=title,
            original_title=original_title,
            year=extract_year(data.get(date_key)),
            overview=data.get("overview") or None,
            poster_url=f"{TMDB_IMAGE_BASE}{poster_path}" if poster_path else None,
        )

        if media_type == "tv":
            raw_seasons = data.get("seasons") or []
            season_info_map: dict[int, SeasonInfo] = {}
            for s in raw_seasons:
                if "season_number" not in s:
                    continue
                s_num = int(s["season_number"])
                season_info_map[s_num] = SeasonInfo(
                    season=s_num,
                    name=(s.get("name") or "").strip(),
                    alt_names=[],
                    episode_count=int(s.get("episode_count") or 0),
                    air_date=s.get("air_date") or None,
                )

            meta.seasons = sorted(season_info_map.keys())
            regular_seasons = [s for s in meta.seasons if s > 0]

            # For multi-season shows, also fetch en-US season names (e.g. "Motto To LOVE-Ru",
            # "To LOVE-Ru Darkness", "Non Non Biyori Repeat") to enable subtitle-named season matching.
            if len(regular_seasons) > 1 and not primary_lang.lower().startswith("en"):
                try:
                    en_data = await self._get(
                        f"/tv/{source_id}",
                        params={"language": "en-US"},
                    )
                    for es in en_data.get("seasons") or []:
                        if "season_number" not in es:
                            continue
                        s_num = int(es["season_number"])
                        en_name = (es.get("name") or "").strip()
                        if s_num in season_info_map and en_name:
                            info = season_info_map[s_num]
                            if en_name != info.name and en_name not in info.alt_names:
                                info.alt_names.append(en_name)
                except Exception:
                    pass

            meta.season_infos = [season_info_map[k] for k in meta.seasons]

            if seasons is not None:
                target_seasons = [s for s in seasons if s in meta.seasons]
            else:
                regular = regular_seasons[:5]
                target_seasons = ([0] if 0 in meta.seasons else []) + regular
            for season_num in target_seasons:
                await self._populate_season_episodes(meta, source_id, season_num)

        return meta

    async def _populate_season_episodes(
        self,
        meta: MediaMetadata,
        source_id: str,
        season_num: int,
    ) -> None:
        primary_lang = self.language_fallback[0]
        season_data = await self._get(
            f"/tv/{source_id}/season/{season_num}",
            params={"language": primary_lang},
        )
        episodes = season_data.get("episodes") or []
        missing_titles = False
        for ep in episodes:
            ep_num = int(ep["episode_number"])
            ep_title = (ep.get("name") or "").strip() or None
            if not ep_title or ep_title.lower() == f"episode {ep_num}" or ep_title == f"第 {ep_num} 集":
                missing_titles = True
            meta.set_episode(
                EpisodeInfo(
                    season=season_num,
                    episode=ep_num,
                    title=ep_title,
                    air_date=ep.get("air_date"),
                )
            )

        # Fallback to secondary languages if some episode titles are generic/missing
        if missing_titles and len(self.language_fallback) > 1:
            for fallback_lang in self.language_fallback[1:]:
                try:
                    fb_data = await self._get(
                        f"/tv/{source_id}/season/{season_num}",
                        params={"language": fallback_lang},
                    )
                except Exception:
                    continue
                still_missing = False
                for ep in fb_data.get("episodes") or []:
                    ep_num = int(ep["episode_number"])
                    existing = meta.get_episode(season_num, ep_num)
                    if existing and existing.title and existing.title.lower() != f"episode {ep_num}" and existing.title != f"第 {ep_num} 集":
                        continue
                    fb_title = (ep.get("name") or "").strip() or None
                    if fb_title and fb_title.lower() != f"episode {ep_num}":
                        meta.set_episode(
                            EpisodeInfo(
                                season=season_num,
                                episode=ep_num,
                                title=fb_title,
                                air_date=ep.get("air_date") or (existing.air_date if existing else None),
                            )
                        )
                    else:
                        still_missing = True
                if not still_missing:
                    break
