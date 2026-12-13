from __future__ import annotations

import time
from typing import Any, Literal

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.core.metadata.base import (
    EpisodeInfo,
    MediaMetadata,
    SearchCandidate,
    build_async_http_client,
    extract_year,
)

BANGUMI_API_BASE = "https://api.bgm.tv"
BANGUMI_USER_AGENT = "MediaArker/0.1.1 (https://github.com/CrTiCrTi/MediaArker)"
MAX_PREQUEL_DEPTH = 6


class BangumiClient:
    """Async Bangumi v0 client with proxy support and recursive prequel first-year tracing."""

    def __init__(
        self,
        token: str = "",
        *,
        proxy: str = "",
        timeout: int = 15,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.token = token.strip()
        self.proxy = proxy
        self.timeout = timeout
        self.transport = transport

    def _headers(self) -> dict[str, str]:
        headers = {
            "User-Agent": BANGUMI_USER_AGENT,
            "Accept": "application/json",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    @retry(
        retry=retry_if_exception_type((httpx.TransportError, httpx.TimeoutException)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4),
        reraise=True,
    )
    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        async with build_async_http_client(
            proxy=self.proxy,
            timeout=self.timeout,
            headers=self._headers(),
            transport=self.transport,
        ) as client:
            resp = await client.request(
                method,
                f"{BANGUMI_API_BASE}{path}",
                params=params,
                json=json_body,
            )
            resp.raise_for_status()
            return resp.json()

    async def test_connection(self) -> dict[str, Any]:
        start = time.perf_counter()
        try:
            await self._request("GET", "/v0/subjects/1")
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
    ) -> list[SearchCandidate]:
        # Subject type 2 = Anime in Bangumi API
        payload: dict[str, Any] = {
            "keyword": query,
            "filter": {"type": [2]},
        }
        data = await self._request(
            "POST",
            "/v0/search/subjects",
            params={"limit": 10, "offset": 0},
            json_body=payload,
        )
        items = data.get("data") or []
        candidates: list[SearchCandidate] = []
        for item in items:
            item_year = extract_year(item.get("date"))
            if year is not None and item_year is not None and abs(item_year - year) > 1:
                # Keep candidate but slightly lower priority via score
                year_penalty = -5.0
            else:
                year_penalty = 0.0

            images = item.get("images") or {}
            poster = images.get("medium") or images.get("common") or images.get("small")
            rating = (item.get("rating") or {}).get("score") or 0.0
            title = (item.get("name_cn") or item.get("name") or "").strip()
            original_title = (item.get("name") or "").strip()
            platform = (item.get("platform") or "").lower()
            inferred_type: Literal["tv", "movie"] = (
                "movie" if platform in {"剧场版", "movie"} else media_type
            )

            candidates.append(
                SearchCandidate(
                    source="bangumi",
                    source_id=str(item["id"]),
                    media_type=inferred_type,
                    title=title,
                    original_title=original_title,
                    year=item_year,
                    overview=item.get("summary") or None,
                    poster_url=poster,
                    score=float(rating) + year_penalty,
                )
            )
        return candidates

    async def trace_first_season_year(self, subject_id: str, current_year: int | None) -> int | None:
        """Walk '前传' relations upward (max 6 hops, cycle-safe) to find the earliest air year."""
        earliest_year = current_year
        visited: set[str] = {str(subject_id)}
        current_id = str(subject_id)

        for _ in range(MAX_PREQUEL_DEPTH):
            try:
                relations = await self._request("GET", f"/v0/subjects/{current_id}/relations")
            except Exception:
                break
            if not isinstance(relations, list):
                break

            prequel_id: str | None = None
            for rel in relations:
                # Only follow anime (type == 2) prequel edges
                if rel.get("relation") == "前传" and rel.get("type", 2) == 2:
                    cand_id = str(rel["id"])
                    if cand_id not in visited:
                        prequel_id = cand_id
                        break

            if prequel_id is None:
                break

            visited.add(prequel_id)
            try:
                prequel_subj = await self._request("GET", f"/v0/subjects/{prequel_id}")
            except Exception:
                break

            prequel_year = extract_year(prequel_subj.get("date"))
            if prequel_year is not None:
                if earliest_year is None or prequel_year < earliest_year:
                    earliest_year = prequel_year
            current_id = prequel_id

        return earliest_year

    async def get_detail(
        self,
        source_id: str,
        media_type: Literal["tv", "movie"] = "tv",
        *,
        season: int = 1,
        trace_prequel_year: bool = True,
    ) -> MediaMetadata:
        subj = await self._request("GET", f"/v0/subjects/{source_id}")
        title = (subj.get("name_cn") or subj.get("name") or "").strip()
        original_title = (subj.get("name") or "").strip()
        subj_year = extract_year(subj.get("date"))

        final_year = subj_year
        if trace_prequel_year and media_type == "tv":
            final_year = await self.trace_first_season_year(source_id, subj_year)

        images = subj.get("images") or {}
        poster = images.get("medium") or images.get("common") or images.get("small")
        meta = MediaMetadata(
            source="bangumi",
            source_id=str(source_id),
            media_type=media_type,
            title=title,
            original_title=original_title,
            year=final_year,
            overview=subj.get("summary") or None,
            poster_url=poster,
            seasons=[season] if media_type == "tv" else [],
        )

        if media_type == "tv":
            # Fetch regular episodes (type=0)
            ep_resp = await self._request(
                "GET",
                "/v0/episodes",
                params={"subject_id": source_id, "type": 0, "limit": 100, "offset": 0},
            )
            ep_list = ep_resp.get("data") or []
            for idx, ep in enumerate(ep_list, start=1):
                ep_num = ep.get("ep") or ep.get("sort") or idx
                try:
                    ep_int = int(ep_num)
                except (TypeError, ValueError):
                    ep_int = idx
                ep_title = (ep.get("name_cn") or ep.get("name") or "").strip() or None
                meta.set_episode(
                    EpisodeInfo(
                        season=season,
                        episode=ep_int,
                        title=ep_title,
                        air_date=ep.get("airdate") or None,
                    )
                )

        return meta
