from __future__ import annotations

import time
from typing import Any

import httpx

from app.core.metadata.base import build_async_http_client

JELLYFIN_TIMEOUT = 10


class JellyfinClient:
    """Async Jellyfin API client for incremental path refresh with full-library fallback."""

    def __init__(
        self,
        url: str,
        api_key: str,
        *,
        timeout: int = JELLYFIN_TIMEOUT,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.url = url.strip().rstrip("/")
        self.api_key = api_key.strip()
        self.timeout = timeout
        self.transport = transport

    def _headers(self) -> dict[str, str]:
        return {
            "X-Emby-Token": self.api_key,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    async def test_connection(self) -> dict[str, Any]:
        if not self.url or not self.api_key:
            return {"ok": False, "latency_ms": 0, "message": "Jellyfin URL 或 API Key 未配置"}
        start = time.perf_counter()
        try:
            async with build_async_http_client(
                timeout=self.timeout,
                headers=self._headers(),
                transport=self.transport,
            ) as client:
                resp = await client.get(f"{self.url}/System/Info")
                resp.raise_for_status()
                info = resp.json()
                server_name = info.get("ServerName") or "Jellyfin"
                version = info.get("Version") or ""
                latency = int((time.perf_counter() - start) * 1000)
                return {
                    "ok": True,
                    "latency_ms": latency,
                    "message": f"连接成功 ({server_name} {version})".strip(),
                }
        except Exception as exc:
            latency = int((time.perf_counter() - start) * 1000)
            return {"ok": False, "latency_ms": latency, "message": str(exc)}

    async def notify_updated(self, paths: list[str]) -> dict[str, Any]:
        """
        Trigger incremental Jellyfin scan via POST /Library/Media/Updated.
        Falls back to POST /Library/Refresh if incremental notification fails.
        Never raises so file operation results remain unaffected.
        """
        if not self.url or not self.api_key:
            return {"ok": False, "method": "skipped", "message": "Jellyfin 未配置"}

        unique_paths = list(dict.fromkeys(p for p in paths if p))
        try:
            async with build_async_http_client(
                timeout=self.timeout,
                headers=self._headers(),
                transport=self.transport,
            ) as client:
                if unique_paths:
                    payload = {
                        "Updates": [
                            {"Path": p, "UpdateType": "Modified"} for p in unique_paths
                        ]
                    }
                    resp = await client.post(
                        f"{self.url}/Library/Media/Updated",
                        json=payload,
                    )
                    if 200 <= resp.status_code < 300:
                        return {
                            "ok": True,
                            "method": "incremental",
                            "message": f"已通知 Jellyfin 增量刷新 {len(unique_paths)} 个目录",
                        }

                # Fallback to full library refresh
                fb_resp = await client.post(f"{self.url}/Library/Refresh")
                fb_resp.raise_for_status()
                return {
                    "ok": True,
                    "method": "full_refresh",
                    "message": "增量通知不可用，已回退触发 Jellyfin 全库刷新",
                }
        except Exception as exc:
            return {
                "ok": False,
                "method": "error",
                "message": f"Jellyfin 刷新通知失败（不影响已完成的文件操作）：{exc}",
            }
