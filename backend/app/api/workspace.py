from __future__ import annotations

from collections import Counter
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request

from app.core.metadata.base import MediaMetadata, SearchCandidate
from app.core.metadata.resolver import MetadataResolver
from app.core.parser import parse_media_filename
from app.core.path_utils import assert_path_allowed
from app.core.renamer.planner import ExecutionPlan, build_rename_plan
from app.core.scanner import scan_directory
from app.models.schemas import PreviewRequest, ScanRequest, ScanResponse

router = APIRouter(prefix="/api/v1", tags=["workspace"])


def _build_resolver(request: Request) -> MetadataResolver:
    cfg = request.app.state.config_manager.get()
    db = request.app.state.db
    return MetadataResolver(cfg, db)


@router.post("/workspace/scan", response_model=ScanResponse)
async def scan_workspace(payload: ScanRequest, request: Request) -> ScanResponse:
    cfg = request.app.state.config_manager.get()
    try:
        resolved = assert_path_allowed(payload.root_dir)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    try:
        scan = scan_directory(resolved, exclude_folder_regex=cfg.renamer.exclude_folder_regex)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    main_videos = scan.main_videos
    parsed = [
        parse_media_filename(
            v.path,
            root_dir=resolved,
            custom_rules=cfg.renamer.custom_regex_rules,
            sibling_video_count=len(main_videos),
        )
        for v in main_videos
    ]

    inferred_type: Literal["tv", "movie"] = "tv"
    if parsed and all(p.media_type == "movie" for p in parsed):
        inferred_type = "movie"

    titles = [p.title for p in parsed if p.title]
    inferred_title = Counter(titles).most_common(1)[0][0] if titles else resolved.name
    years = [p.year for p in parsed if p.year is not None]
    inferred_year = Counter(years).most_common(1)[0][0] if years else None

    candidates: list[SearchCandidate] = []
    if payload.auto_match_metadata and inferred_title:
        resolver = _build_resolver(request)
        candidates = await resolver.search(
            inferred_title,
            media_type=inferred_type,
            source="auto",
            year=inferred_year,
        )

    return ScanResponse(
        scan=scan,
        parsed_videos=parsed,
        inferred_media_type=inferred_type,
        inferred_title=inferred_title,
        inferred_year=inferred_year,
        candidates=candidates,
    )


@router.get("/metadata/search", response_model=list[SearchCandidate])
async def search_metadata(
    request: Request,
    query: str = Query(..., min_length=1),
    media_type: Literal["tv", "movie"] = "tv",
    source: Literal["tmdb", "bangumi", "auto"] = "auto",
    year: int | None = None,
    force_refresh: bool = False,
) -> list[SearchCandidate]:
    resolver = _build_resolver(request)
    return await resolver.search(
        query,
        media_type=media_type,
        source=source,
        year=year,
        force_refresh=force_refresh,
    )


@router.get("/metadata/detail", response_model=MediaMetadata)
async def get_metadata_detail(
    request: Request,
    source: Literal["tmdb", "bangumi"] = Query(...),
    source_id: str = Query(..., min_length=1),
    media_type: Literal["tv", "movie"] = "tv",
    seasons: str | None = None,
    force_refresh: bool = False,
) -> MediaMetadata:
    season_list: list[int] | None = None
    if seasons:
        try:
            season_list = [int(s.strip()) for s in seasons.split(",") if s.strip()]
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid seasons parameter") from exc

    resolver = _build_resolver(request)
    try:
        return await resolver.get_detail(
            source=source,
            source_id=source_id,
            media_type=media_type,
            seasons=season_list,
            force_refresh=force_refresh,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/workspace/preview", response_model=ExecutionPlan)
async def preview_workspace(payload: PreviewRequest, request: Request) -> ExecutionPlan:
    cfg = request.app.state.config_manager.get()
    try:
        resolved = assert_path_allowed(payload.root_dir)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    try:
        scan = scan_directory(resolved, exclude_folder_regex=cfg.renamer.exclude_folder_regex)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    main_videos = scan.main_videos
    parsed = [
        parse_media_filename(
            v.path,
            root_dir=resolved,
            custom_rules=cfg.renamer.custom_regex_rules,
            sibling_video_count=len(main_videos),
        )
        for v in main_videos
    ]

    return build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=payload.metadata,
        config=cfg,
        profile_name=payload.profile_name,
        rename_root_folder=payload.rename_root_folder,
        keep_in_current_folder=payload.keep_in_current_folder,
        season_override=payload.season_override,
        episode_offset=payload.episode_offset,
        item_overrides=payload.item_overrides,
    )
