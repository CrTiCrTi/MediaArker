from __future__ import annotations

import uuid
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.config import AppConfig
from app.core.metadata.base import MediaMetadata
from app.core.parser import ParsedMediaItem
from app.core.path_utils import (
    is_case_only_rename,
    normalize_case_key,
    safe_exists,
    to_display_path,
)
from app.core.renamer.sanitizer import build_safe_stem, utf8_byte_len
from app.core.renamer.template import render_template
from app.core.scanner import ScannedEntry, ScanResult


class EpisodeOverride(BaseModel):
    src_path: str
    season: int | None = None
    episode: int | None = None
    subgroup: str | None = None
    episode_title: str | None = None
    ignore: bool = False


class PlanIssue(BaseModel):
    level: Literal["error", "warning"]
    code: str
    message: str
    src_path: str | None = None
    dst_path: str | None = None


class PlanOperation(BaseModel):
    op_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    item_type: Literal["video", "subtitle", "protected_dir_file", "attachment", "dir"]
    action: Literal["rename", "rename_dir", "keep"]
    src_path: str
    dst_path: str
    src_rel: str = ""
    dst_rel: str = ""
    file_size: int = 0
    truncated: bool = False
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class ExecutionPlan(BaseModel):
    plan_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    mode: Literal["rename", "safe_move", "copy", "hardlink"] = "rename"
    source_root: str
    target_root: str
    summary_title: str = ""
    operations: list[PlanOperation] = Field(default_factory=list)
    issues: list[PlanIssue] = Field(default_factory=list)
    can_execute: bool = True
    total_files: int = 0
    total_bytes: int = 0


def _match_same_dir_subtitles(
    video: ScannedEntry,
    parsed_video: ParsedMediaItem,
    subtitles: list[ScannedEntry],
    claimed_sub_paths: set[str],
) -> list[tuple[ScannedEntry, str]]:
    """
    Associate same-directory subtitles with a video by stem prefix match.
    Returns list of (subtitle_entry, suffix_after_stem) e.g. (sub, '.zh-Hans.ass').
    """
    video_stem = Path(video.name).stem
    video_parent = video.parent_rel
    matched: list[tuple[ScannedEntry, str]] = []

    for sub in subtitles:
        if sub.path in claimed_sub_paths:
            continue
        if sub.parent_rel != video_parent:
            continue
        if sub.name.lower().startswith(video_stem.lower() + "."):
            suffix = sub.name[len(video_stem) :]
            matched.append((sub, suffix))
            claimed_sub_paths.add(sub.path)

    return matched


def _find_case_different_existing_dir(target_dir: Path) -> Path | None:
    """
    On case-insensitive filesystems, if target_dir exists on disk with different
    casing (e.g. 'season 1' vs 'Season 1'), return the actual on-disk path.
    """
    parent = target_dir.parent
    if not safe_exists(parent):
        return None
    desired_name = target_dir.name
    try:
        for child in parent.iterdir():
            if child.is_dir() and child.name.lower() == desired_name.lower():
                if child.name != desired_name:
                    return child
                return None
    except OSError:
        return None
    return None


def build_rename_plan(
    *,
    scan_result: ScanResult,
    parsed_videos: list[ParsedMediaItem],
    metadata: MediaMetadata,
    config: AppConfig,
    profile_name: str | None = None,
    rename_root_folder: bool = True,
    keep_in_current_folder: bool = False,
    season_override: int | None = None,
    episode_offset: int = 0,
    item_overrides: list[EpisodeOverride] | None = None,
) -> ExecutionPlan:
    """
    Generate an immutable Dry Run ExecutionPlan for local in-place renaming,
    performing full conflict, truncation, and case-rename prechecks.
    """
    profile = config.renamer.get_profile(profile_name)
    forbidden_mode = config.renamer.forbidden_char_mode
    normalize_brackets = config.renamer.normalize_brackets
    max_bytes = config.renamer.max_filename_bytes
    custom_rules = config.renamer.custom_regex_rules

    source_root = Path(scan_result.root_dir).resolve()
    media_type = metadata.media_type

    # Determine target show/movie root directory
    if keep_in_current_folder or not rename_root_folder:
        target_root = source_root
    else:
        folder_tmpl = (
            profile.tv_folder_template if media_type == "tv" else profile.movie_folder_template
        )
        folder_name = render_template(
            folder_tmpl,
            {
                "title": metadata.title,
                "original_title": metadata.original_title,
                "year": metadata.year,
            },
            forbidden_char_mode=forbidden_mode,
            normalize_brackets=normalize_brackets,
            custom_rules=custom_rules,
        )
        target_root = source_root.parent / (folder_name or source_root.name)

    override_map = {
        normalize_case_key(o.src_path): o for o in (item_overrides or [])
    }
    entry_by_path = {normalize_case_key(e.path): e for e in scan_result.entries}

    operations: list[PlanOperation] = []
    issues: list[PlanIssue] = []
    claimed_sub_paths: set[str] = set()
    dir_case_renames: dict[str, PlanOperation] = {}

    def _register_dir_case_check(target_dir: Path) -> None:
        # Walk target_dir up to target_root's parent checking for case-only existing dirs
        check_dirs: list[Path] = [target_dir]
        if target_dir != target_root and target_root in target_dir.parents:
            check_dirs.insert(0, target_root)
        for d in check_dirs:
            actual = _find_case_different_existing_dir(d)
            if actual is not None:
                key = normalize_case_key(actual)
                if key not in dir_case_renames:
                    dir_case_renames[key] = PlanOperation(
                        item_type="dir",
                        action="rename_dir",
                        src_path=to_display_path(actual),
                        dst_path=to_display_path(d),
                        src_rel=actual.name,
                        dst_rel=d.name,
                        file_size=0,
                    )

    if target_root != source_root and is_case_only_rename(source_root, target_root):
        dir_case_renames[normalize_case_key(source_root)] = PlanOperation(
            item_type="dir",
            action="rename_dir",
            src_path=to_display_path(source_root),
            dst_path=to_display_path(target_root),
            src_rel=source_root.name,
            dst_rel=target_root.name,
            file_size=0,
        )

    for parsed in parsed_videos:
        key = normalize_case_key(parsed.path)
        entry = entry_by_path.get(key)
        if entry is None:
            continue

        override = override_map.get(key)
        if override and override.ignore:
            continue

        subgroup = (
            override.subgroup
            if (override and override.subgroup is not None)
            else parsed.subgroup
        )
        ext = entry.ext

        related_subs = _match_same_dir_subtitles(
            entry, parsed, scan_result.subtitles, claimed_sub_paths
        )
        all_suffixes = [ext] + [suffix for _, suffix in related_subs]
        max_suffix_bytes = max(utf8_byte_len(s) for s in all_suffixes)

        if media_type == "tv":
            season_num = (
                override.season
                if (override and override.season is not None)
                else (season_override if season_override is not None else (parsed.season if parsed.season is not None else 1))
            )
            ep_num: int | None
            if override and override.episode is not None:
                ep_num = override.episode
            elif parsed.episode is not None:
                ep_num = parsed.episode + episode_offset
            else:
                ep_num = None

            if ep_num is None or ep_num < 0:
                issues.append(
                    PlanIssue(
                        level="warning",
                        code="MISSING_EPISODE",
                        message=f"未能识别有效集号，已跳过：{entry.rel_path}",
                        src_path=entry.path,
                    )
                )
                continue

            ep_meta = metadata.get_episode(season_num, ep_num)
            ep_title = (
                override.episode_title
                if (override and override.episode_title is not None)
                else (ep_meta.title if ep_meta else "")
            ) or ""

            if keep_in_current_folder:
                dest_dir = Path(entry.path).parent
            else:
                if season_num == 0:
                    season_folder = profile.specials_folder_name
                else:
                    season_folder = render_template(
                        profile.season_folder_template,
                        {"season": season_num},
                        forbidden_char_mode=forbidden_mode,
                        normalize_brackets=normalize_brackets,
                    )
                dest_dir = target_root / season_folder
                _register_dir_case_check(dest_dir)

            base_vars = {
                "title": metadata.title,
                "original_title": metadata.original_title,
                "year": metadata.year,
                "season": season_num,
                "episode": ep_num,
                "episode_title": ep_title,
                "subgroup": subgroup,
                "ext": ext,
            }

            full_stem = render_template(
                profile.episode_filename_template,
                base_vars,
                forbidden_char_mode=forbidden_mode,
                normalize_brackets=normalize_brackets,
                custom_rules=custom_rules,
            )
            stem_without_ep = render_template(
                profile.episode_filename_template,
                {**base_vars, "episode_title": ""},
                forbidden_char_mode=forbidden_mode,
                normalize_brackets=normalize_brackets,
                custom_rules=custom_rules,
            )
            anchor = f" S{season_num:02d}E{ep_num:02d}"

            safe_stem, truncated = build_safe_stem(
                full_stem,
                max_filename_bytes=max_bytes,
                max_related_suffix_bytes=max_suffix_bytes,
                stem_without_ep_title=stem_without_ep,
                episode_title=ep_title or None,
                episode_anchor=anchor,
                render_with_ep_title=lambda ep_t, bv=base_vars: render_template(
                    profile.episode_filename_template,
                    {**bv, "episode_title": ep_t},
                    forbidden_char_mode=forbidden_mode,
                    normalize_brackets=normalize_brackets,
                    custom_rules=custom_rules,
                ),
            )
        else:
            dest_dir = Path(entry.path).parent if keep_in_current_folder else target_root
            if not keep_in_current_folder:
                _register_dir_case_check(dest_dir)
            base_vars = {
                "title": metadata.title,
                "original_title": metadata.original_title,
                "year": metadata.year,
                "subgroup": subgroup,
                "ext": ext,
            }
            full_stem = render_template(
                profile.movie_filename_template,
                base_vars,
                forbidden_char_mode=forbidden_mode,
                normalize_brackets=normalize_brackets,
                custom_rules=custom_rules,
            )
            safe_stem, truncated = build_safe_stem(
                full_stem,
                max_filename_bytes=max_bytes,
                max_related_suffix_bytes=max_suffix_bytes,
            )

        dst_video = dest_dir / f"{safe_stem}{ext}"
        op_warnings: list[str] = []
        if truncated:
            msg = f"文件名超出 {max_bytes} 字节上限，已自动安全截断：{dst_video.name}"
            op_warnings.append(msg)
            issues.append(
                PlanIssue(
                    level="warning",
                    code="FILENAME_TRUNCATED",
                    message=msg,
                    src_path=entry.path,
                    dst_path=to_display_path(dst_video),
                )
            )

        action: Literal["rename", "keep"] = (
            "keep" if to_display_path(dst_video) == entry.path else "rename"
        )
        operations.append(
            PlanOperation(
                item_type="video",
                action=action,
                src_path=entry.path,
                dst_path=to_display_path(dst_video),
                src_rel=entry.rel_path,
                dst_rel=_safe_rel(dst_video, target_root),
                file_size=entry.size,
                truncated=truncated,
                warnings=op_warnings,
            )
        )

        # Keep same-directory associated subtitles aligned with the video stem
        for sub_entry, suffix in related_subs:
            dst_sub = dest_dir / f"{safe_stem}{suffix}"
            sub_action: Literal["rename", "keep"] = (
                "keep" if to_display_path(dst_sub) == sub_entry.path else "rename"
            )
            operations.append(
                PlanOperation(
                    item_type="subtitle",
                    action=sub_action,
                    src_path=sub_entry.path,
                    dst_path=to_display_path(dst_sub),
                    src_rel=sub_entry.rel_path,
                    dst_rel=_safe_rel(dst_sub, target_root),
                    file_size=sub_entry.size,
                    truncated=truncated,
                )
            )

    # Preserve protected BD directories intact when root folder changes
    if target_root != source_root and not is_case_only_rename(source_root, target_root):
        for pdir in scan_result.protected_dirs:
            dst_dir = target_root / pdir.rel_path
            operations.append(
                PlanOperation(
                    item_type="dir",
                    action="rename_dir",
                    src_path=pdir.path,
                    dst_path=to_display_path(dst_dir),
                    src_rel=pdir.rel_path,
                    dst_rel=pdir.rel_path,
                    file_size=pdir.size,
                )
            )

    # Prepend directory case-only renames so directories get correct casing cleanly
    all_ops = list(dir_case_renames.values()) + operations

    # === Static Pre-checks (Conflicts) ===
    file_ops = [op for op in all_ops if op.item_type != "dir"]
    src_keys = {normalize_case_key(op.src_path) for op in file_ops}
    dst_seen: dict[str, PlanOperation] = {}

    for op in file_ops:
        if op.action == "keep":
            continue
        dst_key = normalize_case_key(op.dst_path)

        # 1. Batch-internal target collision
        if dst_key in dst_seen:
            other = dst_seen[dst_key]
            msg = f"批次内部目标冲突：{op.src_rel} 与 {other.src_rel} 均映射到 {op.dst_path}"
            op.errors.append(msg)
            issues.append(
                PlanIssue(
                    level="error",
                    code="BATCH_COLLISION",
                    message=msg,
                    src_path=op.src_path,
                    dst_path=op.dst_path,
                )
            )
        else:
            dst_seen[dst_key] = op

        # 2. External target collision (target already exists and is not part of this batch)
        if (
            safe_exists(op.dst_path)
            and dst_key not in src_keys
            and not is_case_only_rename(op.src_path, op.dst_path)
        ):
            msg = f"目标文件已存在，禁止覆盖：{op.dst_path}"
            op.errors.append(msg)
            issues.append(
                PlanIssue(
                    level="error",
                    code="TARGET_EXISTS",
                    message=msg,
                    src_path=op.src_path,
                    dst_path=op.dst_path,
                )
            )

    has_errors = any(issue.level == "error" for issue in issues)
    active_ops = [op for op in all_ops if op.action != "keep"]
    summary = (
        f"{metadata.title} ({metadata.year})"
        if metadata.year
        else metadata.title or source_root.name
    )

    return ExecutionPlan(
        mode="rename",
        source_root=to_display_path(source_root),
        target_root=to_display_path(target_root),
        summary_title=summary,
        operations=all_ops,
        issues=issues,
        can_execute=not has_errors,
        total_files=len(active_ops),
        total_bytes=sum(op.file_size for op in active_ops),
    )


def _safe_rel(path: Path, base: Path) -> str:
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        return path.name
