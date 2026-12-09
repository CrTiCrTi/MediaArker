from __future__ import annotations

from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field


class EpisodeInfo(BaseModel):
    season: int
    episode: int
    title: str | None = None
    air_date: str | None = None


class SeasonInfo(BaseModel):
    season: int
    name: str = ""
    alt_names: list[str] = Field(default_factory=list)
    episode_count: int = 0
    air_date: str | None = None


class SearchCandidate(BaseModel):
    source: Literal["tmdb", "bangumi"]
    source_id: str
    media_type: Literal["tv", "movie"]
    title: str
    original_title: str = ""
    year: int | None = None
    overview: str | None = None
    poster_url: str | None = None
    score: float = 0.0


class MediaMetadata(BaseModel):
    source: Literal["tmdb", "bangumi"]
    source_id: str
    media_type: Literal["tv", "movie"]
    title: str
    original_title: str = ""
    year: int | None = None
    overview: str | None = None
    poster_url: str | None = None
    seasons: list[int] = Field(default_factory=list)
    season_infos: list[SeasonInfo] = Field(default_factory=list)
    episodes: dict[str, EpisodeInfo] = Field(default_factory=dict)

    def get_episode(self, season: int, episode: int) -> EpisodeInfo | None:
        return self.episodes.get(f"{season}:{episode}")

    def set_episode(self, info: EpisodeInfo) -> None:
        self.episodes[f"{info.season}:{info.episode}"] = info


def build_async_http_client(
    *,
    proxy: str = "",
    timeout: int = 15,
    headers: dict[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> httpx.AsyncClient:
    """Create an httpx.AsyncClient honoring HTTP/HTTPS/SOCKS5 proxy settings."""
    kwargs: dict[str, Any] = {
        "timeout": httpx.Timeout(float(timeout)),
        "follow_redirects": True,
    }
    if headers:
        kwargs["headers"] = headers
    if transport is not None:
        kwargs["transport"] = transport
    elif proxy and proxy.strip():
        kwargs["proxy"] = proxy.strip()
    return httpx.AsyncClient(**kwargs)


def extract_year(date_str: str | None) -> int | None:
    if not date_str or len(date_str) < 4:
        return None
    head = date_str[:4]
    if head.isdigit():
        return int(head)
    return None
