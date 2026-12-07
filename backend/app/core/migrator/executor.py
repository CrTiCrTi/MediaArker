from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.core.path_utils import (
    is_case_only_rename,
    normalize_case_key,
    safe_exists,
    safe_is_dir,
    safe_mkdir,
    safe_rename,
    safe_rmdir,
    to_display_path,
    to_os_path,
)
from app.core.renamer.planner import ExecutionPlan, PlanOperation
from app.db.database import Database


class BatchExecutionResult(BaseModel):
    batch_id: str
    status: Literal["completed", "partial_failed", "failed"]
    completed_files: int
    total_files: int
    errors: list[str] = Field(default_factory=list)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _make_temp_sibling(path: Path) -> Path:
    token = uuid.uuid4().hex[:10]
    return path.parent / f".__ma_tmp_{token}__"


def two_phase_rename_batch(pairs: list[tuple[Path, Path]]) -> list[tuple[Path, Path]]:
    """
    Safely execute a batch of same-filesystem renames using Two-Phase Rename:
    - Handles cyclic/chained renames (e.g. E02->E01, E03->E02) without overwriting.
    - Handles case-only renames on Windows NTFS (e.g. season 1 -> Season 1).
    Returns the list of successfully completed (src, dst) pairs.
    """
    active: list[tuple[Path, Path]] = [
        (src, dst)
        for src, dst in pairs
        if to_display_path(src) != to_display_path(dst)
    ]
    if not active:
        return []

    src_keys = {normalize_case_key(src) for src, _ in active}
    staged: list[tuple[Path, Path, Path]] = []  # (orig_src, current_path, final_dst)

    # Phase 1: Move any item that is case-only OR whose target collides with another source (or itself)
    for src, dst in active:
        dst_key = normalize_case_key(dst)
        needs_temp = (
            dst_key in src_keys
            or is_case_only_rename(src, dst)
        )
        if needs_temp:
            tmp_path = _make_temp_sibling(src)
            while safe_exists(tmp_path):
                tmp_path = _make_temp_sibling(src)
            safe_rename(src, tmp_path)
            staged.append((src, tmp_path, dst))
        else:
            staged.append((src, src, dst))

    # Phase 2: Move all staged items into their final destinations
    completed: list[tuple[Path, Path]] = []
    for orig_src, current, final_dst in staged:
        safe_rename(current, final_dst)
        completed.append((orig_src, final_dst))

    return completed


def _collect_missing_dirs(target_dir: Path) -> list[Path]:
    """Return ordered list (top-down) of directories that do not yet exist."""
    missing: list[Path] = []
    probe = target_dir
    while probe != probe.parent and not safe_exists(probe):
        missing.append(probe)
        probe = probe.parent
    missing.reverse()
    return missing


def _cleanup_empty_dirs(
    candidate_dirs: set[Path],
    *,
    stop_before: Path,
    ignore_junk: list[str] | None = None,
) -> list[Path]:
    """Remove directories that became completely empty (bottom-up), returning removed paths."""
    removed: list[Path] = []
    junk_lower = {j.lower() for j in (ignore_junk or [])}
    stop_key = normalize_case_key(stop_before)

    # Sort deepest paths first
    ordered = sorted(candidate_dirs, key=lambda p: len(p.parts), reverse=True)
    visited: set[str] = set()

    for directory in ordered:
        current = directory
        while True:
            key = normalize_case_key(current)
            if key in visited or key == stop_key or current == current.parent:
                break
            visited.add(key)
            if not safe_is_dir(current):
                break
            try:
                entries = list(os.scandir(to_os_path(current)))
            except OSError:
                break
            non_junk = [e for e in entries if e.name.lower() not in junk_lower]
            if non_junk:
                break
            # Only remove if truly empty (don't delete junk files silently in rename mode)
            if entries:
                break
            try:
                safe_rmdir(current)
                removed.append(current)
            except OSError:
                break
            current = current.parent

    return removed


async def execute_rename_plan(
    plan: ExecutionPlan,
    db: Database,
    *,
    clean_empty_source_dirs: bool = True,
) -> BatchExecutionResult:
    """
    Execute an approved local in-place ExecutionPlan with two-phase renaming and full SQLite audit log.
    """
    if not plan.can_execute:
        raise ValueError("ExecutionPlan contains blocking errors and cannot be executed.")

    batch_id = uuid.uuid4().hex
    now_iso = _utc_now_iso()

    active_ops = [op for op in plan.operations if op.action != "keep"]
    case_dir_ops: list[PlanOperation] = []
    move_dir_ops: list[PlanOperation] = []
    file_ops: list[PlanOperation] = []

    for op in active_ops:
        if op.action == "rename_dir":
            if is_case_only_rename(op.src_path, op.dst_path):
                case_dir_ops.append(op)
            else:
                move_dir_ops.append(op)
        else:
            file_ops.append(op)

    async with db.connection() as conn:
        await conn.execute(
            """
            INSERT INTO task_batches (
                batch_id, mode, status, summary_title,
                total_files, completed_files, total_bytes, processed_bytes,
                plan_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                plan.mode,
                "running",
                plan.summary_title,
                len(active_ops),
                0,
                plan.total_bytes,
                0,
                plan.model_dump_json(),
                now_iso,
            ),
        )
        await conn.commit()

    recorded_items: list[tuple[str, str, str, str, int, str, str | None]] = []
    errors: list[str] = []
    completed_count = 0
    processed_bytes = 0

    try:
        # Step 1: Execute case-only directory renames first (shallowest first)
        case_dir_ops.sort(key=lambda o: len(Path(o.src_path).parts))
        for op in case_dir_ops:
            src_p, dst_p = Path(op.src_path), Path(op.dst_path)
            two_phase_rename_batch([(src_p, dst_p)])
            recorded_items.append(
                ("dir", "rename_dir", op.src_path, op.dst_path, 0, "completed", None)
            )
            completed_count += 1

        # Step 2: Create missing destination directories (recording each created dir for Undo)
        created_dirs_seen: set[str] = set()
        for op in file_ops + move_dir_ops:
            dst_parent = Path(op.dst_path).parent
            for missing_dir in _collect_missing_dirs(dst_parent):
                key = normalize_case_key(missing_dir)
                if key not in created_dirs_seen:
                    safe_mkdir(missing_dir, parents=True, exist_ok=True)
                    created_dirs_seen.add(key)
                    d_str = to_display_path(missing_dir)
                    recorded_items.append(
                        ("mkdir", "mkdir", d_str, d_str, 0, "completed", None)
                    )

        # Step 3: Two-phase rename for all files (chain/cycle & case-only safe!)
        if file_ops:
            pairs = [(Path(op.src_path), Path(op.dst_path)) for op in file_ops]
            two_phase_rename_batch(pairs)
            for op in file_ops:
                recorded_items.append(
                    (
                        op.item_type,
                        "rename",
                        op.src_path,
                        op.dst_path,
                        op.file_size,
                        "completed",
                        None,
                    )
                )
                completed_count += 1
                processed_bytes += op.file_size

        # Step 4: Move protected BD directories cleanly
        for op in move_dir_ops:
            src_p, dst_p = Path(op.src_path), Path(op.dst_path)
            if safe_exists(src_p):
                two_phase_rename_batch([(src_p, dst_p)])
                recorded_items.append(
                    (
                        "dir",
                        "rename_dir",
                        op.src_path,
                        op.dst_path,
                        op.file_size,
                        "completed",
                        None,
                    )
                )
                completed_count += 1
                processed_bytes += op.file_size

        # Step 5: Clean empty source directories left behind (recording rmdir for Undo)
        if clean_empty_source_dirs:
            source_root_p = Path(plan.source_root)
            candidates: set[Path] = {Path(op.src_path).parent for op in file_ops}
            if normalize_case_key(plan.source_root) != normalize_case_key(plan.target_root):
                candidates.add(source_root_p)
            removed_dirs = _cleanup_empty_dirs(
                candidates,
                stop_before=source_root_p.parent,
            )
            for rdir in removed_dirs:
                r_str = to_display_path(rdir)
                recorded_items.append(
                    ("dir", "rmdir", r_str, r_str, 0, "completed", None)
                )

        status: Literal["completed", "partial_failed", "failed"] = "completed"
    except Exception as exc:
        errors.append(str(exc))
        status = "partial_failed" if completed_count > 0 else "failed"

    finished_iso = _utc_now_iso()
    async with db.connection() as conn:
        for seq_order, item in enumerate(recorded_items, start=1):
            await conn.execute(
                """
                INSERT INTO task_items (
                    batch_id, item_type, action, src_path, dst_path,
                    file_size, status, error_message, seq_order
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (batch_id, *item, seq_order),
            )
        await conn.execute(
            """
            UPDATE task_batches
            SET status = ?, completed_files = ?, processed_bytes = ?, finished_at = ?
            WHERE batch_id = ?
            """,
            (status, completed_count, processed_bytes, finished_iso, batch_id),
        )
        await conn.commit()

    return BatchExecutionResult(
        batch_id=batch_id,
        status=status,
        completed_files=completed_count,
        total_files=len(active_ops),
        errors=errors,
    )
