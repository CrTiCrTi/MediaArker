from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Literal

from app.config import AppConfig
from app.core.migrator.merger import check_merge_eligibility, get_destination_free_bytes
from app.core.path_utils import (
    normalize_case_key,
    safe_exists,
    safe_is_dir,
    to_display_path,
    to_os_path,
)
from app.core.renamer.planner import ExecutionPlan, PlanIssue, PlanOperation
from app.core.scanner import SUBTITLE_EXTENSIONS, VIDEO_EXTENSIONS


def build_archive_move_plan(
    source_dir: Path | str,
    target_base_dir: Path | str,
    config: AppConfig,
    *,
    merge_existing_show_folder: bool = True,
) -> ExecutionPlan:
    """
    Build a pure safe_move ExecutionPlan for an already-organized media directory
    (e.g. SSD -> HDD cold archive) without re-scraping metadata or renaming files.
    Preserves exact relative structure, detects per-file conflicts, checks free space,
    and integrates seamlessly with JobManager, SSE progress, Jellyfin refresh, and Undo.
    """
    source_root = Path(to_display_path(source_dir)).resolve()
    if not safe_is_dir(source_root):
        raise FileNotFoundError(f"源目录不存在或不是文件夹：{to_display_path(source_root)}")

    base_root = Path(to_display_path(target_base_dir)).resolve()
    target_root = base_root / source_root.name

    issues: list[PlanIssue] = []
    operations: list[PlanOperation] = []

    src_key = normalize_case_key(source_root)
    dst_key = normalize_case_key(target_root)
    if src_key == dst_key:
        issues.append(
            PlanIssue(
                level="error",
                code="SAME_SOURCE_AND_TARGET",
                message=f"源目录与目标目录相同，无需搬运：{to_display_path(target_root)}",
                src_path=to_display_path(source_root),
                dst_path=to_display_path(target_root),
            )
        )
    elif source_root in target_root.parents:
        issues.append(
            PlanIssue(
                level="error",
                code="TARGET_INSIDE_SOURCE",
                message=f"不能将目录搬运到其自身子目录中：{to_display_path(target_root)}",
                src_path=to_display_path(source_root),
                dst_path=to_display_path(target_root),
            )
        )

    merged_existing, merge_err = check_merge_eligibility(
        target_root,
        merge_existing_show_folder=merge_existing_show_folder,
    )
    if merge_err:
        issues.append(
            PlanIssue(
                level="error",
                code="TARGET_SHOW_EXISTS",
                message=merge_err,
                dst_path=to_display_path(target_root),
            )
        )
    elif merged_existing:
        issues.append(
            PlanIssue(
                level="warning",
                code="MERGE_EXISTING_SHOW",
                message=f"目标目录已存在，将采用安全合并搬运（已有同名文件不会被覆盖）：{to_display_path(target_root)}",
                dst_path=to_display_path(target_root),
            )
        )

    junk_lower = {j.lower() for j in config.migration.ignore_junk_when_cleaning}

    if not any(i.level == "error" for i in issues):
        for dirpath, dirnames, filenames in os.walk(to_os_path(source_root)):
            dirnames.sort(key=str.lower)
            for fname in sorted(filenames, key=str.lower):
                if fname.lower() in junk_lower:
                    continue
                src_file = Path(to_display_path(os.path.join(dirpath, fname)))
                rel_posix = src_file.relative_to(source_root).as_posix()
                dst_file = target_root / Path(rel_posix)
                try:
                    fsize = os.path.getsize(to_os_path(src_file))
                except OSError:
                    fsize = 0

                ext = src_file.suffix.lower()
                item_type: Literal["video", "subtitle", "attachment"]
                if ext in VIDEO_EXTENSIONS:
                    item_type = "video"
                elif ext in SUBTITLE_EXTENSIONS:
                    item_type = "subtitle"
                else:
                    item_type = "attachment"

                op_errors: list[str] = []
                if safe_exists(dst_file):
                    msg = f"目标路径已存在同名文件（禁止覆盖）：{rel_posix}"
                    op_errors.append(msg)
                    issues.append(
                        PlanIssue(
                            level="error",
                            code="TARGET_EXISTS",
                            message=msg,
                            src_path=to_display_path(src_file),
                            dst_path=to_display_path(dst_file),
                        )
                    )

                operations.append(
                    PlanOperation(
                        item_type=item_type,
                        action="safe_move",
                        src_path=to_display_path(src_file),
                        dst_path=to_display_path(dst_file),
                        src_rel=rel_posix,
                        dst_rel=rel_posix,
                        file_size=fsize,
                        errors=op_errors,
                    )
                )

        if not operations:
            issues.append(
                PlanIssue(
                    level="error",
                    code="EMPTY_SOURCE_DIR",
                    message=f"源目录内没有可搬运的文件：{to_display_path(source_root)}",
                    src_path=to_display_path(source_root),
                )
            )

    total_bytes = sum(op.file_size for op in operations)
    free_bytes = get_destination_free_bytes(target_root)
    if total_bytes > 0 and free_bytes is not None:
        required_bytes = int(total_bytes * 1.05)
        if free_bytes < required_bytes:
            issues.append(
                PlanIssue(
                    level="error",
                    code="INSUFFICIENT_SPACE",
                    message=(
                        f"目标磁盘空间不足：需要约 {required_bytes / (1024**3):.2f} GB，"
                        f"剩余 {free_bytes / (1024**3):.2f} GB"
                    ),
                    dst_path=to_display_path(target_root),
                )
            )

    has_blocking = any(i.level == "error" for i in issues)
    return ExecutionPlan(
        plan_id=uuid.uuid4().hex[:16],
        mode="safe_move",
        source_root=to_display_path(source_root),
        target_root=to_display_path(target_root),
        summary_title=source_root.name,
        merged_existing_show=merged_existing,
        target_free_bytes=free_bytes,
        operations=operations,
        issues=issues,
        can_execute=not has_blocking and len(operations) > 0,
        total_files=len(operations),
        total_bytes=total_bytes,
    )
