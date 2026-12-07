from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request

from app.core.path_utils import (
    assert_path_allowed,
    list_available_roots,
    to_display_path,
    to_os_path,
)
from app.models.schemas import FsEntryItem, FsListResponse

router = APIRouter(prefix="/api/v1/fs", tags=["fs"])


@router.get("/roots")
async def get_fs_roots(request: Request) -> dict:
    cfg = request.app.state.config_manager.get()
    return {
        "roots": list_available_roots(),
        "presets": [p.model_dump(mode="json") for p in cfg.paths.presets],
    }


@router.get("/list", response_model=FsListResponse)
async def list_fs(path: str = Query(..., description="Directory path to list")) -> FsListResponse:
    try:
        resolved = assert_path_allowed(path)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    if not os.path.isdir(to_os_path(resolved)):
        raise HTTPException(status_code=404, detail=f"Directory not found: {resolved}")

    entries: list[FsEntryItem] = []
    try:
        with os.scandir(to_os_path(resolved)) as it:
            for item in it:
                try:
                    is_dir = item.is_dir(follow_symlinks=False)
                    size = 0 if is_dir else item.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
                entries.append(
                    FsEntryItem(
                        name=item.name,
                        path=to_display_path(resolved / item.name),
                        is_dir=is_dir,
                        size=size,
                        ext="" if is_dir else Path(item.name).suffix.lower(),
                    )
                )
    except OSError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    entries.sort(key=lambda e: (not e.is_dir, e.name.lower()))
    parent_path: str | None = None
    if resolved.parent != resolved:
        try:
            assert_path_allowed(resolved.parent)
            parent_path = to_display_path(resolved.parent)
        except PermissionError:
            parent_path = None

    return FsListResponse(
        current_path=to_display_path(resolved),
        parent_path=parent_path,
        entries=entries,
    )
