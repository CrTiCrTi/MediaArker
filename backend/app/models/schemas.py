from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.core.metadata.base import MediaMetadata, SearchCandidate
from app.core.ova_matcher import OvaAlignItemInput, OvaAlignResult
from app.core.parser import ParsedMediaItem
from app.core.renamer.planner import EpisodeOverride, ExecutionPlan
from app.core.scanner import ScanResult
from app.core.subtitle.matcher import SubtitleBinding


class TestConnectionRequest(BaseModel):
    target: Literal["all", "tmdb", "bangumi", "jellyfin"] = "all"
    proxy: str | None = None
    tmdb_api_key: str | None = None
    bangumi_token: str | None = None
    jellyfin_url: str | None = None
    jellyfin_api_key: str | None = None


class FsEntryItem(BaseModel):
    name: str
    path: str
    is_dir: bool
    size: int = 0
    ext: str = ""


class FsListResponse(BaseModel):
    current_path: str
    parent_path: str | None
    entries: list[FsEntryItem] = Field(default_factory=list)


class ScanRequest(BaseModel):
    root_dir: str
    auto_match_metadata: bool = False


class ScanResponse(BaseModel):
    scan: ScanResult
    parsed_videos: list[ParsedMediaItem]
    subtitle_bindings: list[SubtitleBinding] = Field(default_factory=list)
    inferred_media_type: Literal["tv", "movie"]
    inferred_title: str
    inferred_year: int | None = None
    search_queries: list[str] = Field(default_factory=list)
    candidates: list[SearchCandidate] = Field(default_factory=list)


class SubtitleImportRequest(BaseModel):
    root_dir: str
    source_path: str
    episode_offset: int = 0


class SubtitleImportResponse(BaseModel):
    resolved_dir: str
    bindings: list[SubtitleBinding] = Field(default_factory=list)


class PreviewRequest(BaseModel):
    root_dir: str
    metadata: MediaMetadata
    mode: Literal["rename", "safe_move", "copy", "hardlink"] = "rename"
    target_base_dir: str | None = None
    profile_name: str | None = None
    rename_root_folder: bool = True
    keep_in_current_folder: bool = False
    season_override: int | None = None
    episode_offset: int = 0
    item_overrides: list[EpisodeOverride] = Field(default_factory=list)
    subtitle_bindings: list[SubtitleBinding] | None = None
    extra_video_actions: dict[str, Literal["ignore", "extras", "specials"]] | None = None
    protected_dir_actions: dict[str, Literal["keep", "extras", "skip"]] | None = None
    attachment_actions: dict[str, Literal["keep", "extras", "skip"]] | None = None


class OvaAlignRequest(BaseModel):
    root_dir: str
    metadata: MediaMetadata
    mode: Literal["rename", "safe_move", "copy", "hardlink"] = "rename"
    target_base_dir: str | None = None
    profile_name: str | None = None
    rename_root_folder: bool = True
    auto_detect_season: bool = True
    items: list[OvaAlignItemInput] = Field(default_factory=list)


class ArchivePreviewRequest(BaseModel):
    source_dir: str
    target_base_dir: str
    merge_existing: bool = True


class ExecuteJobRequest(BaseModel):
    plan: ExecutionPlan
    async_mode: bool = False


class TaskItemRecord(BaseModel):
    id: int
    batch_id: str
    item_type: str
    action: str
    src_path: str
    dst_path: str
    file_size: int
    checksum: str | None = None
    status: str
    error_message: str | None = None
    seq_order: int


class TaskBatchSummary(BaseModel):
    batch_id: str
    mode: str
    status: str
    summary_title: str
    total_files: int
    completed_files: int
    total_bytes: int
    processed_bytes: int
    created_at: str
    finished_at: str | None = None


class TaskBatchDetail(TaskBatchSummary):
    items: list[TaskItemRecord] = Field(default_factory=list)
