from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import SECRET_MASK
from app.main import create_app


def test_api_end_to_end_scan_preview_execute_undo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    media_root = tmp_path / "media"
    show_dir = media_root / "raw_show"
    show_dir.mkdir(parents=True)
    (show_dir / "[VCB-Studio] Frieren 01.mkv").write_bytes(b"ep1")
    (show_dir / "[VCB-Studio] Frieren 02.mkv").write_bytes(b"ep2")

    # Enforce ALLOWED_ROOTS path jail
    monkeypatch.setenv("ALLOWED_ROOTS", str(media_root))

    app = create_app(config_dir=tmp_path / "config")
    with TestClient(app) as client:
        # 1. Health check
        resp = client.get("/api/v1/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

        # 2. Settings GET/PUT with secret masking
        s_resp = client.get("/api/v1/settings")
        assert s_resp.status_code == 200
        cfg = s_resp.json()
        cfg["metadata"]["tmdb_api_key"] = "my-secret-key"
        u_resp = client.put("/api/v1/settings", json=cfg)
        assert u_resp.status_code == 200
        assert u_resp.json()["metadata"]["tmdb_api_key"] == SECRET_MASK

        # 3. FS roots & path jail enforcement
        roots_resp = client.get("/api/v1/fs/roots")
        assert roots_resp.status_code == 200
        assert any(r["path"] == str(media_root.resolve()) for r in roots_resp.json()["roots"])

        denied_resp = client.get("/api/v1/fs/list", params={"path": str(tmp_path)})
        assert denied_resp.status_code == 403

        ok_list = client.get("/api/v1/fs/list", params={"path": str(media_root)})
        assert ok_list.status_code == 200
        assert [e["name"] for e in ok_list.json()["entries"]] == ["raw_show"]

        # 4. Scan workspace
        scan_resp = client.post(
            "/api/v1/workspace/scan",
            json={"root_dir": str(show_dir), "auto_match_metadata": False},
        )
        assert scan_resp.status_code == 200
        scan_data = scan_resp.json()
        assert len(scan_data["parsed_videos"]) == 2
        assert scan_data["inferred_media_type"] == "tv"

        # 5. Dry Run Preview
        preview_resp = client.post(
            "/api/v1/workspace/preview",
            json={
                "root_dir": str(show_dir),
                "metadata": {
                    "source": "tmdb",
                    "source_id": "209867",
                    "media_type": "tv",
                    "title": "葬送的芙莉莲",
                    "original_title": "葬送のフリーレン",
                    "year": 2023,
                },
            },
        )
        assert preview_resp.status_code == 200
        plan = preview_resp.json()
        assert plan["can_execute"] is True
        assert plan["total_files"] == 2

        # 6. Execute rename plan
        exec_resp = client.post("/api/v1/jobs/execute", json={"plan": plan})
        assert exec_resp.status_code == 200
        batch_id = exec_resp.json()["batch_id"]
        assert exec_resp.json()["status"] == "completed"

        renamed_dir = media_root / "葬送的芙莉莲 (2023)"
        assert (renamed_dir / "Season 1" / "[VCB-Studio] 葬送的芙莉莲 S01E01.mkv").exists()
        assert (renamed_dir / "Season 1" / "[VCB-Studio] 葬送的芙莉莲 S01E02.mkv").exists()

        # 7. History & Job Detail
        hist_resp = client.get("/api/v1/history")
        assert hist_resp.status_code == 200
        assert any(h["batch_id"] == batch_id for h in hist_resp.json())

        detail_resp = client.get(f"/api/v1/jobs/{batch_id}")
        assert detail_resp.status_code == 200
        assert len(detail_resp.json()["items"]) >= 2

        # 8. Undo Preview & Execute Undo
        uprev_resp = client.post(f"/api/v1/history/{batch_id}/undo-preview")
        assert uprev_resp.status_code == 200
        assert uprev_resp.json()["can_undo"] is True

        undo_resp = client.post(f"/api/v1/history/{batch_id}/undo")
        assert undo_resp.status_code == 200
        assert undo_resp.json()["status"] == "undone"

        assert (show_dir / "[VCB-Studio] Frieren 01.mkv").exists()
        assert (show_dir / "[VCB-Studio] Frieren 02.mkv").exists()
        assert not renamed_dir.exists()


def test_fastapi_auto_serves_built_vue_spa(tmp_path: Path):
    import re

    repo_root = Path(__file__).resolve().parents[2]
    dist_index = repo_root / "frontend" / "dist" / "index.html"
    if not dist_index.is_file():
        pytest.skip("frontend/dist not built")

    app = create_app(config_dir=tmp_path / "config")
    with TestClient(app) as client:
        r = client.get("/")
        assert r.status_code == 200
        assert "MediaArker" in r.text
        assert '<div id="app"></div>' in r.text

        # Verify built JS & CSS assets are served with valid browser MIME types (not text/plain!)
        js_match = re.search(r'src="(/assets/[^"]+\.js)"', r.text)
        css_match = re.search(r'href="(/assets/[^"]+\.css)"', r.text)
        assert js_match is not None
        assert css_match is not None

        r_js = client.get(js_match.group(1))
        assert r_js.status_code == 200
        assert "javascript" in r_js.headers.get("content-type", "").lower()

        r_css = client.get(css_match.group(1))
        assert r_css.status_code == 200
        assert "text/css" in r_css.headers.get("content-type", "").lower()

        # API routes still work alongside SPA fallback
        h = client.get("/api/v1/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"

