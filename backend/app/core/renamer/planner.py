from __future__ import annotations

import os
import re
import uuid
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, Field

from app.config import AppConfig
from app.core.metadata.base import MediaMetadata
from app.core.migrator.merger import (
    check_merge_eligibility,
    expand_protected_dir_files,
    get_destination_free_bytes,
)
from app.core.parser import ParsedMediaItem, _infer_season_from_folder
from app.core.path_utils import (
    is_case_only_rename,
    is_same_filesystem,
    normalize_case_key,
    safe_exists,
    to_display_path,
    to_os_path,
)
from app.core.renamer.sanitizer import build_safe_stem, utf8_byte_len
from app.core.renamer.template import render_template
from app.core.scanner import ScannedEntry, ScanResult
from app.core.subtitle.matcher import (
    SubtitleBinding,
    assign_disambiguated_suffixes,
    match_same_dir_subtitles,
)


PURE_SEASON_DIR_RE = re.compile(r"(?i)^(?:season\s*\d+|s0*\d{1,2}|specials?)$")


def _dir_already_has_season_subdirs(dir_path: Path) -> bool:
    """Return True if dir_path already contains Season N / Specials child folders."""
    try:
        with os.scandir(to_os_path(dir_path)) as it:
            for child in it:
                if child.is_dir(follow_symlinks=False) and PURE_SEASON_DIR_RE.match(child.name):
                    return True
    except OSError:
        return False
    return False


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
    action: Literal[
        "rename",
        "rename_dir",
        "copy",
        "transcode_subtitle",
        "safe_move",
        "hardlink",
        "keep",
    ]
    src_path: str
    dst_path: str
    src_rel: str = ""
    dst_rel: str = ""
    file_size: int = 0
    truncated: bool = False
    needs_transcode: bool = False
    original_encoding: str | None = None
    is_external_subtitle: bool = False
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class ExecutionPlan(BaseModel):
    plan_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    mode: Literal["rename", "safe_move", "copy", "hardlink"] = "rename"
    source_root: str
    target_root: str
    summary_title: str = ""
    merged_existing_show: bool = False
    target_free_bytes: int | None = None
    operations: list[PlanOperation] = Field(default_factory=list)
    issues: list[PlanIssue] = Field(default_factory=list)
    can_execute: bool = True
    total_files: int = 0
    total_bytes: int = 0


def _find_case_different_existing_dir(target_dir: Path) -> Path | None:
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
    mode: Literal["rename", "safe_move", "copy", "hardlink"] = "rename",
    target_base_dir: str | None = None,
    profile_name: str | None = None,
    rename_root_folder: bool = True,
    keep_in_current_folder: bool = False,
    season_override: int | None = None,
    episode_offset: int = 0,
    item_overrides: list[EpisodeOverride] | None = None,
    subtitle_bindings: list[SubtitleBinding] | None = None,
    extra_video_actions: dict[str, Literal["ignore", "extras", "specials"]] | None = None,
    protected_dir_actions: dict[str, Literal["keep", "extras", "skip"]] | None = None,
    attachment_actions: dict[str, Literal["keep", "extras", "skip"]] | None = None,
) -> ExecutionPlan:
    """
    Generate an immutable Dry Run ExecutionPlan supporting all 4 modes:
      - rename (in-place)
      - safe_move (atomic same-FS or 5-stage cross-FS streaming + verify + delete source)
      - copy (stream copy + verify)
      - hardlink (same-FS only)
    Includes multi-season smart merge, BD protected directory handling, subtitle alignment,
    220-byte cooperative truncation, conflict detection, and free-space checks.
    """
    profile = config.renamer.get_profile(profile_name)
    forbidden_mode = config.renamer.forbidden_char_mode
    normalize_brackets = config.renamer.normalize_brackets
    max_bytes = config.renamer.max_filename_bytes
    custom_rules = config.renamer.custom_regex_rules

    source_root = Path(scan_result.root_dir).resolve()
    media_type = metadata.media_type
    issues: list[PlanIssue] = []

    folder_tmpl = (
        profile.tv_folder_template if media_type == "tv" else profile.movie_folder_template
    )
    rendered_folder_name = render_template(
        folder_tmpl,
        {
            "title": metadata.title,
            "original_title": metadata.original_title,
            "year": metadata.year,
        },
        forbidden_char_mode=forbidden_mode,
        normalize_brackets=normalize_brackets,
        custom_rules=custom_rules,
    ) or source_root.name

    is_transfer_mode = mode in ("safe_move", "copy", "hardlink")
    if is_transfer_mode:
        if not target_base_dir:
            issues.append(
                PlanIssue(
                    level="error",
                    code="MISSING_TARGET_DIR",
                    message="迁移/复制/硬链接模式必须指定目标归档目录",
                )
            )
            target_root = source_root.parent / rendered_folder_name
        else:
            target_root = Path(target_base_dir).expanduser().resolve() / rendered_folder_name
    elif keep_in_current_folder or not rename_root_folder:
        target_root = source_root
    else:
        target_root = source_root.parent / rendered_folder_name

    merged_existing_show = False
    if normalize_case_key(target_root) != normalize_case_key(source_root):
        is_merging, merge_err = check_merge_eligibility(
            target_root,
            merge_existing_show_folder=config.migration.merge_existing_show_folder,
        )
        merged_existing_show = is_merging
        if merge_err:
            issues.append(
                PlanIssue(
                    level="error",
                    code="MERGE_DISABLED_CONFLICT",
                    message=merge_err,
                    dst_path=to_display_path(target_root),
                )
            )

    if mode == "hardlink" and target_base_dir:
        if not is_same_filesystem(source_root, Path(target_base_dir).expanduser().resolve()):
            issues.append(
                PlanIssue(
                    level="error",
                    code="CROSS_FS_HARDLINK",
                    message="硬链接仅支持同一文件系统/盘符，请改用安全移动或复制模式",
                    src_path=to_display_path(source_root),
                    dst_path=to_display_path(target_root),
                )
            )

    override_map = {normalize_case_key(o.src_path): o for o in (item_overrides or [])}
    entry_by_path = {normalize_case_key(e.path): e for e in scan_result.entries}

    resolved_subs = (
        subtitle_bindings
        if subtitle_bindings is not None
        else match_same_dir_subtitles(
            scan_result.main_videos,
            parsed_videos,
            scan_result.subtitles,
            config.subtitle,
        )
    )
    subs_by_video: dict[str, list[SubtitleBinding]] = {}
    unmatched_subs: list[SubtitleBinding] = []
    for sb in resolved_subs:
        if not sb.keep:
            continue
        if sb.video_path:
            subs_by_video.setdefault(normalize_case_key(sb.video_path), []).append(sb)
        else:
            unmatched_subs.append(sb)

    operations: list[PlanOperation] = []
    dir_case_renames: dict[str, PlanOperation] = {}
    dir_seasons: dict[str, Counter[int]] = {}
    batch_seasons: Counter[int] = Counter()

    def _format_season_folder(s_num: int) -> str:
        if s_num == 0:
            return profile.specials_folder_name
        return render_template(
            profile.season_folder_template,
            {"season": s_num},
            forbidden_char_mode=forbidden_mode,
            normalize_brackets=normalize_brackets,
        )

    for u_sub in unmatched_subs:
        issues.append(
            PlanIssue(
                level="warning",
                code="UNMATCHED_SUBTITLE",
                message=f"未配对的外挂字幕（将保持原位）：{u_sub.subtitle_name}",
                src_path=u_sub.subtitle_path,
            )
        )

    def _register_dir_case_check(target_dir: Path) -> None:
        if is_transfer_mode:
            return
        check_dirs: list[Path] = [target_dir]
        if target_dir != target_root and target_root in target_dir.parents:
            check_dirs.insert(0, target_root)
        for d in check_dirs:
            actual = _find_case_different_existing_dir(d)
            if actual is not None and is_case_only_rename(actual, d):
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

    if not is_transfer_mode and target_root != source_root and is_case_only_rename(source_root, target_root):
        dir_case_renames[normalize_case_key(source_root)] = PlanOperation(
            item_type="dir",
            action="rename_dir",
            src_path=to_display_path(source_root),
            dst_path=to_display_path(target_root),
            src_rel=source_root.name,
            dst_rel=target_root.name,
            file_size=0,
        )

    # Index same-stem external audio sidecars (e.g. .mka) by their paired MAIN_VIDEO
    audio_by_video: dict[str, list[tuple[ScannedEntry, str]]] = {}
    if scan_result.audio_sidecars:
        videos_by_parent: dict[str, list[tuple[str, str]]] = {}
        for v in scan_result.main_videos:
            videos_by_parent.setdefault(v.parent_rel.lower(), []).append(
                (normalize_case_key(v.path), Path(v.name).stem)
            )
        for aud in scan_result.audio_sidecars:
            cand_videos = videos_by_parent.get(aud.parent_rel.lower(), [])
            aud_name_low = aud.name.lower()
            aud_stem_low = Path(aud.name).stem.lower()
            # Prefer longest matching video stem to avoid prefix ambiguity
            matched_vkey: str | None = None
            matched_suffix = aud.ext
            best_len = -1
            for vkey, v_stem in cand_videos:
                v_stem_low = v_stem.lower()
                if aud_stem_low == v_stem_low and len(v_stem_low) > best_len:
                    matched_vkey = vkey
                    matched_suffix = aud.ext
                    best_len = len(v_stem_low)
                elif aud_name_low.startswith(v_stem_low + ".") and len(v_stem_low) > best_len:
                    matched_vkey = vkey
                    matched_suffix = aud.name[len(v_stem) :]
                    best_len = len(v_stem_low)
            if matched_vkey is not None:
                audio_by_video.setdefault(matched_vkey, []).append((aud, matched_suffix))

    primary_file_action: Literal["rename", "safe_move", "copy", "hardlink"] = mode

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

        video_sub_bindings = subs_by_video.get(key, [])
        assigned_subs = assign_disambiguated_suffixes(video_sub_bindings, config.subtitle)
        paired_audios = audio_by_video.get(key, [])
        all_suffixes = (
            [ext]
            + [suffix for _, suffix, _ in assigned_subs]
            + [a_suffix for _, a_suffix in paired_audios]
        )
        max_suffix_bytes = max(utf8_byte_len(s) for s in all_suffixes)

        if media_type == "tv":
            season_num = (
                override.season
                if (override and override.season is not None)
                else (
                    season_override
                    if season_override is not None
                    else (parsed.season if parsed.season is not None else 1)
                )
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

            batch_seasons[season_num] += 1
            if entry.parent_rel:
                p_parts = PurePosixPath(entry.parent_rel).parts
                for idx in range(len(p_parts)):
                    prefix = "/".join(p_parts[: idx + 1]).lower()
                    dir_seasons.setdefault(prefix, Counter())[season_num] += 1

            ep_meta = metadata.get_episode(season_num, ep_num)
            ep_title = (
                override.episode_title
                if (override and override.episode_title is not None)
                else (ep_meta.title if ep_meta else "")
            ) or ""

            if not is_transfer_mode and keep_in_current_folder:
                dest_dir = Path(entry.path).parent
            else:
                season_folder = _format_season_folder(season_num)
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
            dest_dir = (
                Path(entry.path).parent
                if (not is_transfer_mode and keep_in_current_folder)
                else target_root
            )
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

        vid_action = (
            "keep" if to_display_path(dst_video) == entry.path else primary_file_action
        )
        operations.append(
            PlanOperation(
                item_type="video",
                action=vid_action,
                src_path=entry.path,
                dst_path=to_display_path(dst_video),
                src_rel=entry.rel_path,
                dst_rel=_safe_rel(dst_video, target_root),
                file_size=entry.size,
                truncated=truncated,
                warnings=op_warnings,
            )
        )

        # Subtitles bound to this video
        for sub_binding, suffix, had_disambig in assigned_subs:
            dst_sub = dest_dir / f"{safe_stem}{suffix}"
            dst_sub_str = to_display_path(dst_sub)
            sub_warnings: list[str] = []
            if had_disambig:
                msg = f"同集存在多条同语言字幕，已自动消歧命名：{dst_sub.name}"
                sub_warnings.append(msg)
                issues.append(
                    PlanIssue(
                        level="warning",
                        code="SUBTITLE_DISAMBIGUATED",
                        message=msg,
                        src_path=sub_binding.subtitle_path,
                        dst_path=dst_sub_str,
                    )
                )

            needs_tc = (
                sub_binding.needs_transcode
                and config.subtitle.convert_to_utf8
                and not sub_binding.is_binary
            )

            if sub_binding.is_external:
                sub_action: Literal[
                    "rename", "copy", "transcode_subtitle", "safe_move", "hardlink", "keep"
                ] = "copy"
            elif dst_sub_str != sub_binding.subtitle_path:
                # Hardlink + transcode would mutate the original inode, so copy instead when transcoding
                if primary_file_action == "hardlink" and needs_tc:
                    sub_action = "copy"
                else:
                    sub_action = primary_file_action
            elif needs_tc:
                sub_action = "transcode_subtitle"
            else:
                sub_action = "keep"

            operations.append(
                PlanOperation(
                    item_type="subtitle",
                    action=sub_action,
                    src_path=sub_binding.subtitle_path,
                    dst_path=dst_sub_str,
                    src_rel=sub_binding.subtitle_name,
                    dst_rel=_safe_rel(dst_sub, target_root),
                    file_size=sub_binding.size,
                    truncated=truncated,
                    needs_transcode=needs_tc,
                    original_encoding=sub_binding.encoding,
                    is_external_subtitle=sub_binding.is_external,
                    warnings=sub_warnings,
                )
            )

        # Same-stem external audio sidecars (e.g. .mka) renamed in lockstep with video
        for aud_entry, aud_suffix in paired_audios:
            dst_aud = dest_dir / f"{safe_stem}{aud_suffix}"
            dst_aud_str = to_display_path(dst_aud)
            operations.append(
                PlanOperation(
                    item_type="attachment",
                    action="keep" if dst_aud_str == aud_entry.path else primary_file_action,
                    src_path=aud_entry.path,
                    dst_path=dst_aud_str,
                    src_rel=aud_entry.rel_path,
                    dst_rel=_safe_rel(dst_aud, target_root),
                    file_size=aud_entry.size,
                    truncated=truncated,
                )
            )

    def _resolve_entry_season(parent_rel: str) -> int:
        if parent_rel:
            p_parts = PurePosixPath(parent_rel).parts
            for idx in range(len(p_parts), 0, -1):
                prefix = "/".join(p_parts[:idx]).lower()
                if prefix in dir_seasons:
                    return dir_seasons[prefix].most_common(1)[0][0]
            for part in reversed(p_parts):
                inferred = _infer_season_from_folder(part, is_subfolder=True)
                if inferred is not None:
                    return inferred
        if season_override is not None:
            return season_override
        if batch_seasons:
            return batch_seasons.most_common(1)[0][0]
        return 1

    def _build_extras_rel(
        entry_rel: str,
        parent_rel: str,
        *,
        is_dir: bool = False,
        src_path: str = "",
    ) -> str:
        """
        Compute Extras/ relative destination preserving original structure.
        For TV shows, ALWAYS nest under a season folder (e.g. Extras/Season 1/SPs,
        Extras/Season 2/CDs) so adding later seasons never collides with earlier Extras.
        """
        if media_type != "tv":
            if is_dir and entry_rel.lower() == "extras":
                return "Extras"
            return f"Extras/{entry_rel}"

        s_num = _resolve_entry_season(parent_rel)
        season_folder = _format_season_folder(s_num)
        parts = list(PurePosixPath(entry_rel).parts)

        if is_dir and len(parts) == 1 and parts[0].lower() == "extras":
            if src_path and _dir_already_has_season_subdirs(Path(src_path)):
                return "Extras"
            return f"Extras/{season_folder}"

        if parts and PURE_SEASON_DIR_RE.match(parts[0]):
            tail = "/".join(parts[1:])
            return f"Extras/{season_folder}/{tail}" if tail else f"Extras/{season_folder}"

        return f"Extras/{season_folder}/{entry_rel}"

    # Extra videos explicitly moved to Extras/ (always season-scoped for TV shows)
    if extra_video_actions:
        extra_map = {normalize_case_key(k): v for k, v in extra_video_actions.items()}
        for ev in scan_result.extra_videos:
            ev_act = extra_map.get(normalize_case_key(ev.path), "ignore")
            if ev_act == "extras":
                dst_ev_rel = _build_extras_rel(ev.rel_path, ev.parent_rel)
                dst_ev = target_root / Path(dst_ev_rel)
                operations.append(
                    PlanOperation(
                        item_type="attachment",
                        action=(
                            "keep"
                            if to_display_path(dst_ev) == ev.path
                            else primary_file_action
                        ),
                        src_path=ev.path,
                        dst_path=to_display_path(dst_ev),
                        src_rel=ev.rel_path,
                        dst_rel=_safe_rel(dst_ev, target_root),
                        file_size=ev.size,
                    )
                )

    # Protected BD directories (CDs/, Fonts/, Extras/, Scans/, SPs/, etc.)
    pdir_action_map = {
        normalize_case_key(k): v for k, v in (protected_dir_actions or {}).items()
    }
    pdir_rel_map = {k: v for k, v in (protected_dir_actions or {}).items()}
    root_changed = normalize_case_key(target_root) != normalize_case_key(source_root)

    for pdir in scan_result.protected_dirs:
        p_act = pdir_action_map.get(
            normalize_case_key(pdir.path),
            pdir_rel_map.get(pdir.rel_path, "keep"),
        )
        if p_act == "skip":
            continue

        if p_act == "extras":
            dest_rel_prefix = _build_extras_rel(
                pdir.rel_path,
                pdir.parent_rel,
                is_dir=True,
                src_path=pdir.path,
            )

            dst_dir = target_root / Path(dest_rel_prefix)
            if normalize_case_key(pdir.path) == normalize_case_key(dst_dir):
                if pdir.name != dst_dir.name:
                    operations.append(
                        PlanOperation(
                            item_type="dir",
                            action="rename_dir",
                            src_path=pdir.path,
                            dst_path=to_display_path(dst_dir),
                            src_rel=pdir.rel_path,
                            dst_rel=dest_rel_prefix,
                            file_size=pdir.size,
                        )
                    )
                continue

            src_dir_resolved = Path(pdir.path).resolve()
            dst_dir_resolved = dst_dir.resolve()
            dst_inside_src = src_dir_resolved in dst_dir_resolved.parents
            needs_file_expand = (
                is_transfer_mode
                or safe_exists(dst_dir)
                or dst_inside_src
            )
            if needs_file_expand:
                for src_f, dst_f, rel_f, fsize in expand_protected_dir_files(
                    pdir, target_root, dest_rel_prefix=dest_rel_prefix
                ):
                    operations.append(
                        PlanOperation(
                            item_type="protected_dir_file",
                            action=primary_file_action,
                            src_path=to_display_path(src_f),
                            dst_path=to_display_path(dst_f),
                            src_rel=f"{pdir.rel_path}/{src_f.relative_to(Path(pdir.path)).as_posix()}",
                            dst_rel=rel_f,
                            file_size=fsize,
                        )
                    )
            else:
                operations.append(
                    PlanOperation(
                        item_type="dir",
                        action="rename_dir",
                        src_path=pdir.path,
                        dst_path=to_display_path(dst_dir),
                        src_rel=pdir.rel_path,
                        dst_rel=dest_rel_prefix,
                        file_size=pdir.size,
                    )
                )
        elif root_changed:
            dst_dir = target_root / pdir.rel_path
            if is_transfer_mode or safe_exists(dst_dir):
                for src_f, dst_f, rel_f, fsize in expand_protected_dir_files(pdir, target_root):
                    operations.append(
                        PlanOperation(
                            item_type="protected_dir_file",
                            action=primary_file_action,
                            src_path=to_display_path(src_f),
                            dst_path=to_display_path(dst_f),
                            src_rel=rel_f,
                            dst_rel=rel_f,
                            file_size=fsize,
                        )
                    )
            else:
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

    # Other companion attachments (e.g. [Fonts].7z, README.txt, .ttf, .mka, .sfv)
    att_action_map = {
        normalize_case_key(k): v for k, v in (attachment_actions or {}).items()
    }
    att_rel_map = {k: v for k, v in (attachment_actions or {}).items()}
    junk_lower = {j.lower() for j in config.migration.ignore_junk_when_cleaning}
    for att in scan_result.attachments:
        default_act: Literal["keep", "extras", "skip"] = (
            "skip" if att.name.lower() in junk_lower else "keep"
        )
        a_act = att_action_map.get(
            normalize_case_key(att.path),
            att_rel_map.get(att.rel_path, default_act),
        )
        if a_act == "skip":
            continue
        if a_act == "extras":
            dst_att_rel = _build_extras_rel(att.rel_path, att.parent_rel)
            dst_att = target_root / Path(dst_att_rel)
        elif root_changed:
            dst_att = target_root / Path(att.rel_path)
        else:
            continue
        operations.append(
            PlanOperation(
                item_type="attachment",
                action=(
                    "keep"
                    if to_display_path(dst_att) == att.path
                    else primary_file_action
                ),
                src_path=att.path,
                dst_path=to_display_path(dst_att),
                src_rel=att.rel_path,
                dst_rel=_safe_rel(dst_att, target_root),
                file_size=att.size,
            )
        )

    all_ops = list(dir_case_renames.values()) + operations

    # === Static Pre-checks (Conflicts & Disk Space) ===
    file_ops = [op for op in all_ops if op.item_type != "dir"]
    src_keys = {
        normalize_case_key(op.src_path)
        for op in file_ops
        if op.action in ("rename", "safe_move")
    }
    dst_seen: dict[str, PlanOperation] = {}

    for op in file_ops:
        if op.action == "keep":
            continue
        dst_key = normalize_case_key(op.dst_path)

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

        if op.action != "transcode_subtitle":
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

    active_ops = [op for op in all_ops if op.action != "keep"]
    total_bytes = sum(op.file_size for op in active_ops)
    target_free_bytes = get_destination_free_bytes(target_root)

    if mode in ("safe_move", "copy") and target_free_bytes is not None:
        needs_copy_bytes = sum(
            op.file_size
            for op in active_ops
            if op.action == "copy"
            or (
                op.action == "safe_move"
                and not is_same_filesystem(op.src_path, Path(op.dst_path).parent)
            )
        )
        if needs_copy_bytes > 0 and target_free_bytes < needs_copy_bytes:
            issues.append(
                PlanIssue(
                    level="error",
                    code="INSUFFICIENT_DISK_SPACE",
                    message=(
                        f"目标磁盘空间不足：需要 {needs_copy_bytes} 字节，"
                        f"可用仅 {target_free_bytes} 字节"
                    ),
                    dst_path=to_display_path(target_root),
                )
            )

    has_errors = any(issue.level == "error" for issue in issues)
    summary = (
        f"{metadata.title} ({metadata.year})"
        if metadata.year
        else metadata.title or source_root.name
    )

    return ExecutionPlan(
        mode=mode,
        source_root=to_display_path(source_root),
        target_root=to_display_path(target_root),
        summary_title=summary,
        merged_existing_show=merged_existing_show,
        target_free_bytes=target_free_bytes,
        operations=all_ops,
        issues=issues,
        can_execute=not has_errors,
        total_files=len(active_ops),
        total_bytes=total_bytes,
    )


def _safe_rel(path: Path, base: Path) -> str:
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        return path.name
