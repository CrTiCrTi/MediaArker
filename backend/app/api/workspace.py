from __future__ import annotations

import re
import tempfile
from collections import Counter
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile

from app.core.metadata.base import MediaMetadata, SearchCandidate
from app.core.metadata.resolver import MetadataResolver
from app.core.migrator.archive import build_archive_move_plan
from app.core.ova_matcher import OvaAlignResult, align_ova_episodes
from app.core.parser import CJK_RE, _clean_title_from_folder, _infer_season_from_text, parse_media_filename
from app.core.path_utils import assert_path_allowed
from app.core.renamer.planner import ExecutionPlan, build_rename_plan
from app.core.renamer.template import render_template
from app.core.scanner import scan_directory
from app.core.subtitle.archive import ARCHIVE_EXTENSIONS, UnsafeArchiveError
from app.core.subtitle.matcher import import_external_subtitles, match_same_dir_subtitles
from app.models.schemas import (
    ArchivePreviewRequest,
    OvaAlignRequest,
    PreviewRequest,
    ScanRequest,
    ScanResponse,
    SubtitleImportRequest,
    SubtitleImportResponse,
)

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

    # Auto-number decimal special episodes (e.g. [14.5(OVA)], [12.5]) sequentially under Season 0
    # (S00E01, S00E02, ...) so they never collide with integer episodes like S01E14.
    decimal_specials = [p for p in parsed if p.is_special_decimal]
    if decimal_specials:
        used_s0_eps = {
            p.episode
            for p in parsed
            if not p.is_special_decimal and p.season == 0 and p.episode is not None
        }
        decimal_specials.sort(
            key=lambda p: (
                float(p.episode_raw) if p.episode_raw else 0.0,
                p.rel_path.lower(),
            )
        )
        next_s0_ep = 1
        for sp in decimal_specials:
            while next_s0_ep in used_s0_eps:
                next_s0_ep += 1
            sp.season = 0
            sp.episode = next_s0_ep
            used_s0_eps.add(next_s0_ep)
            next_s0_ep += 1

    sub_bindings = match_same_dir_subtitles(
        main_videos,
        parsed,
        scan.subtitles,
        cfg.subtitle,
    )

    inferred_type: Literal["tv", "movie"] = "tv"
    if parsed and all(p.media_type == "movie" for p in parsed):
        inferred_type = "movie"

    titles = [p.title for p in parsed if p.title]
    file_title = Counter(titles).most_common(1)[0][0] if titles else ""
    has_release_brackets = "[" in resolved.name and "]" in resolved.name
    folder_title = (
        ""
        if _infer_season_from_text(resolved.name) is not None
        else _clean_title_from_folder(resolved.name)
    )

    # Prefer clean CJK folder title (e.g. '86-不存在的战区-') over English rip title ('EIGHTY SIX'),
    # but for noisy BD release folders (e.g. '素晴1 [VCB-Studio] KonoSuba... [Ma10p_1080p]'),
    # prefer the clean parsed file_title first!
    if (
        folder_title
        and not has_release_brackets
        and CJK_RE.search(folder_title)
        and not CJK_RE.search(file_title)
    ):
        inferred_title = folder_title
    elif file_title:
        inferred_title = file_title
    else:
        inferred_title = folder_title or resolved.name

    years = [p.year for p in parsed if p.year is not None]
    inferred_year = Counter(years).most_common(1)[0][0] if years else None

    # Build deduplicated candidate search queries for auto-search and UI dropdown
    query_order: list[str] = []
    seen_q: set[str] = set()

    def _push_query(target_list: list[str], val: str) -> None:
        cleaned = val.strip()
        if not cleaned or len(cleaned) < 2:
            return
        key = cleaned.lower()
        if key not in seen_q:
            seen_q.add(key)
            target_list.append(cleaned)

    for q_cand in (inferred_title, file_title, folder_title):
        _push_query(query_order, q_cand)

    search_queries = list(query_order)
    # Add extra helpful dropdown candidates: clean CJK prefixes & parent show folder if applicable
    for raw_folder in (resolved.name, resolved.parent.name if resolved.parent else ""):
        if not raw_folder or raw_folder.lower().lstrip("_") in {
            "anime", "amine", "tv", "shows", "movies", "movie", "media", "video", "videos", "downloads", "download",
        }:
            continue
        cleaned_f = _clean_title_from_folder(raw_folder)
        _push_query(search_queries, cleaned_f)
        # Extract leading CJK title before '[' e.g. '为美好世界献上祝福[VCB-Studio] KonoSuba' -> '为美好世界献上祝福'
        cjk_head_m = re.match(r"^\s*([\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff][\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff0-9\s\-·：:！!？?]{1,40}?)(?:\s*[\[\(【])", raw_folder)
        if cjk_head_m:
            cjk_head = re.sub(r"[1-9]\s*$", "", cjk_head_m.group(1).strip()).strip(" ._-")
            _push_query(search_queries, cjk_head)

    for alt_title, _ in Counter(titles).most_common(4):
        _push_query(search_queries, alt_title)
    search_queries = search_queries[:8]

    candidates: list[SearchCandidate] = []
    if payload.auto_match_metadata and query_order:
        resolver = _build_resolver(request)

        # Try higher-priority source (e.g. TMDB) across all candidate queries
        # before falling back to lower-priority sources (e.g. Bangumi)
        configured_sources = [
            src
            for src in cfg.metadata.anime_source_priority
            if not (src == "tmdb" and not cfg.metadata.tmdb_api_key)
        ]
        for src in configured_sources:
            for q in query_order:
                try:
                    candidates = await resolver.search(
                        q,
                        media_type=inferred_type,
                        source=src,
                        year=inferred_year,
                    )
                except Exception:
                    candidates = []
                if candidates:
                    break
            if candidates:
                break

    return ScanResponse(
        scan=scan,
        parsed_videos=parsed,
        subtitle_bindings=sub_bindings,
        inferred_media_type=inferred_type,
        inferred_title=inferred_title,
        inferred_year=inferred_year,
        search_queries=search_queries,
        candidates=candidates,
    )


@router.post("/subtitle/import", response_model=SubtitleImportResponse)
async def import_subtitles(
    payload: SubtitleImportRequest,
    request: Request,
) -> SubtitleImportResponse:
    cfg = request.app.state.config_manager.get()
    try:
        root_resolved = assert_path_allowed(payload.root_dir)
        src_resolved = assert_path_allowed(payload.source_path)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    try:
        scan = scan_directory(root_resolved, exclude_folder_regex=cfg.renamer.exclude_folder_regex)
        parsed = [
            parse_media_filename(
                v.path,
                root_dir=root_resolved,
                custom_rules=cfg.renamer.custom_regex_rules,
                sibling_video_count=len(scan.main_videos),
            )
            for v in scan.main_videos
        ]
        resolved_dir, bindings = import_external_subtitles(
            src_resolved,
            parsed,
            cfg.subtitle,
            episode_offset=payload.episode_offset,
        )
    except UnsafeArchiveError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return SubtitleImportResponse(resolved_dir=resolved_dir, bindings=bindings)


@router.post("/subtitle/upload", response_model=SubtitleImportResponse)
async def upload_subtitle_archive(
    request: Request,
    root_dir: str = Form(...),
    episode_offset: int = Form(0),
    file: UploadFile = File(...),
) -> SubtitleImportResponse:
    cfg = request.app.state.config_manager.get()
    try:
        root_resolved = assert_path_allowed(root_dir)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    suffix = Path(file.filename or "upload.zip").suffix.lower()
    if suffix not in ARCHIVE_EXTENSIONS:
        raise HTTPException(status_code=400, detail="仅支持上传 .zip 或 .7z 字幕压缩包")

    tmp_dir = Path(tempfile.mkdtemp(prefix="mediaarker_upload_"))
    archive_file = tmp_dir / f"archive{suffix}"
    content = await file.read()
    archive_file.write_bytes(content)

    try:
        scan = scan_directory(root_resolved, exclude_folder_regex=cfg.renamer.exclude_folder_regex)
        parsed = [
            parse_media_filename(
                v.path,
                root_dir=root_resolved,
                custom_rules=cfg.renamer.custom_regex_rules,
                sibling_video_count=len(scan.main_videos),
            )
            for v in scan.main_videos
        ]
        resolved_dir, bindings = import_external_subtitles(
            archive_file,
            parsed,
            cfg.subtitle,
            episode_offset=episode_offset,
            extract_dir=tmp_dir / "extracted",
        )
    except UnsafeArchiveError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return SubtitleImportResponse(resolved_dir=resolved_dir, bindings=bindings)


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
    try:
        return await resolver.search(
            query,
            media_type=media_type,
            source=source,
            year=year,
            force_refresh=force_refresh,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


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


@router.post("/workspace/align-ova", response_model=OvaAlignResult)
async def align_workspace_ova(payload: OvaAlignRequest, request: Request) -> OvaAlignResult:
    cfg = request.app.state.config_manager.get()
    try:
        resolved = assert_path_allowed(payload.root_dir)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    profile_key = payload.profile_name or cfg.renamer.active_profile
    profile = cfg.renamer.profiles.get(profile_key) or next(iter(cfg.renamer.profiles.values()))
    folder_tpl = (
        profile.tv_folder_template
        if payload.metadata.media_type == "tv"
        else profile.movie_folder_template
    )
    rendered_root_name = render_template(
        folder_tpl,
        {
            "title": payload.metadata.title,
            "original_title": payload.metadata.original_title,
            "year": payload.metadata.year,
        },
        forbidden_char_mode=cfg.renamer.forbidden_char_mode,
        normalize_brackets=cfg.renamer.normalize_brackets,
        custom_rules=cfg.renamer.custom_regex_rules,
    )

    target_root: Path | None = None
    if payload.mode != "rename" and payload.target_base_dir:
        try:
            base = assert_path_allowed(payload.target_base_dir)
            target_root = base / rendered_root_name
        except PermissionError:
            target_root = None
    elif payload.rename_root_folder and rendered_root_name:
        target_root = resolved.parent / rendered_root_name
    else:
        target_root = resolved

    return align_ova_episodes(
        payload.items,
        payload.metadata,
        target_root=target_root,
        root_dir_name=resolved.name,
        auto_detect_season=payload.auto_detect_season,
    )


@router.post("/archive/preview", response_model=ExecutionPlan)
async def preview_archive_move(
    payload: ArchivePreviewRequest,
    request: Request,
) -> ExecutionPlan:
    cfg = request.app.state.config_manager.get()
    try:
        src_resolved = assert_path_allowed(payload.source_dir)
        dst_base_resolved = assert_path_allowed(payload.target_base_dir)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    try:
        return build_archive_move_plan(
            src_resolved,
            dst_base_resolved,
            cfg,
            merge_existing_show_folder=payload.merge_existing,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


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

    if payload.target_base_dir:
        try:
            assert_path_allowed(payload.target_base_dir)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    return build_rename_plan(
        scan_result=scan,
        parsed_videos=parsed,
        metadata=payload.metadata,
        config=cfg,
        mode=payload.mode,
        target_base_dir=payload.target_base_dir,
        profile_name=payload.profile_name,
        rename_root_folder=payload.rename_root_folder,
        keep_in_current_folder=payload.keep_in_current_folder,
        season_override=payload.season_override,
        episode_offset=payload.episode_offset,
        item_overrides=payload.item_overrides,
        subtitle_bindings=payload.subtitle_bindings,
        extra_video_actions=payload.extra_video_actions,
        protected_dir_actions=payload.protected_dir_actions,
        attachment_actions=payload.attachment_actions,
    )
