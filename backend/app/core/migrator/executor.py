from __future__ import annotations

import errno
import hashlib
import os
import shutil
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.core.path_utils import (
    is_case_only_rename,
    is_same_filesystem,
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
from app.core.subtitle.detector import (
    prune_old_subtitle_backups,
    save_subtitle_undo_backup,
    transcode_subtitle_file_to_utf8,
)
from app.db.database import Database

STREAM_CHUNK_SIZE = 4 * 1024 * 1024  # 4 MiB optimal for NAS RAID 5 & SMB
FAST_HASH_SAMPLE_SIZE = 1 * 1024 * 1024  # 1 MiB head + mid + tail
TMP_SUFFIX = ".mediaarker.tmp"


class TransferCancelledError(RuntimeError):
    """Raised when a user cancels an active transfer mid-stream."""


class ChecksumMismatchError(IOError):
    """Raised when destination verification fails; source file is never deleted."""


class BatchExecutionResult(BaseModel):
    batch_id: str
    status: Literal["completed", "partial_failed", "failed", "cancelled"]
    completed_files: int
    total_files: int
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _make_temp_sibling(path: Path) -> Path:
    token = uuid.uuid4().hex[:10]
    return path.parent / f".__ma_tmp_{token}__"


def compute_fast_hash(file_path: Path | str) -> str:
    """SHA-256 over head 1 MiB + middle 1 MiB + tail 1 MiB + file size."""
    os_p = to_os_path(file_path)
    size = os.path.getsize(os_p)
    h = hashlib.sha256()
    h.update(str(size).encode("ascii"))
    with open(os_p, "rb") as fh:
        if size <= FAST_HASH_SAMPLE_SIZE * 3:
            while True:
                chunk = fh.read(STREAM_CHUNK_SIZE)
                if not chunk:
                    break
                h.update(chunk)
        else:
            h.update(fh.read(FAST_HASH_SAMPLE_SIZE))
            mid_offset = (size - FAST_HASH_SAMPLE_SIZE) // 2
            fh.seek(mid_offset)
            h.update(fh.read(FAST_HASH_SAMPLE_SIZE))
            fh.seek(size - FAST_HASH_SAMPLE_SIZE)
            h.update(fh.read(FAST_HASH_SAMPLE_SIZE))
    return h.hexdigest()


def compute_full_sha256(file_path: Path | str) -> str:
    h = hashlib.sha256()
    with open(to_os_path(file_path), "rb") as fh:
        while True:
            chunk = fh.read(STREAM_CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def safe_transfer_file(
    src: Path | str,
    dst: Path | str,
    *,
    mode: Literal["safe_move", "copy", "hardlink"],
    verify_mode: Literal["size", "fast_hash", "full_hash"] = "size",
    force_cross_fs: bool = False,
    cancel_event: threading.Event | None = None,
    on_progress: Callable[[int], None] | None = None,
) -> tuple[str | None, str | None]:
    """
    Five-stage atomic file transfer state machine:
      1. PENDING -> Same-FS atomic os.rename (for safe_move) or os.link (for hardlink)
      2. COPYING -> 4 MiB streaming write into <dst>.mediaarker.tmp (checks cancel_event each chunk)
      3. VERIFYING -> size / fast_hash / full_hash check (on mismatch: remove .tmp, keep src!)
      4. COMMITTING -> atomic os.replace(.tmp -> dst) + copystat mtime
      5. CLEANING_SOURCE -> (safe_move only) delete src; failure yields warning while dst stays intact.

    Returns (checksum_or_None, warning_or_None).
    """
    src_p = Path(to_display_path(src))
    dst_p = Path(to_display_path(dst))
    src_os = to_os_path(src_p)
    dst_os = to_os_path(dst_p)

    safe_mkdir(dst_p.parent, parents=True, exist_ok=True)
    src_size = os.path.getsize(src_os)

    if cancel_event and cancel_event.is_set():
        raise TransferCancelledError("任务已取消")

    if mode == "hardlink":
        os.link(src_os, dst_os)
        if on_progress:
            on_progress(src_size)
        return None, None

    if mode == "safe_move" and not force_cross_fs and is_same_filesystem(src_p, dst_p.parent):
        try:
            os.rename(src_os, dst_os)
            if on_progress:
                on_progress(src_size)
            return None, None
        except OSError as exc:
            # EXDEV (18 on POSIX, 17 on Windows) -> transparently fall back to cross-FS Safe Move
            if exc.errno not in (errno.EXDEV, 17):
                raise

    tmp_p = dst_p.with_name(dst_p.name + TMP_SUFFIX)
    tmp_os = to_os_path(tmp_p)
    src_hasher = hashlib.sha256() if verify_mode == "full_hash" else None

    try:
        # Stage 2: COPYING (4 MiB stream)
        with open(src_os, "rb") as reader, open(tmp_os, "wb") as writer:
            while True:
                if cancel_event and cancel_event.is_set():
                    raise TransferCancelledError("任务在复制阶段被用户取消，源文件完好无损")
                chunk = reader.read(STREAM_CHUNK_SIZE)
                if not chunk:
                    break
                writer.write(chunk)
                if src_hasher is not None:
                    src_hasher.update(chunk)
                if on_progress:
                    on_progress(len(chunk))
            writer.flush()

        # Stage 3: VERIFYING
        tmp_size = os.path.getsize(tmp_os)
        if tmp_size != src_size:
            raise ChecksumMismatchError(
                f"文件大小校验失败（源 {src_size} B != 目标 {tmp_size} B），已清理临时文件并保留源文件"
            )

        checksum: str | None = None
        if verify_mode == "fast_hash":
            src_h = compute_fast_hash(src_p)
            dst_h = compute_fast_hash(tmp_p)
            if src_h != dst_h:
                raise ChecksumMismatchError("快速 Hash 校验不一致，已清理临时文件并保留源文件")
            checksum = f"fast_sha256:{dst_h}"
        elif verify_mode == "full_hash":
            src_h = src_hasher.hexdigest() if src_hasher else compute_full_sha256(src_p)
            dst_h = compute_full_sha256(tmp_p)
            if src_h != dst_h:
                raise ChecksumMismatchError("全量 SHA-256 校验不一致，已清理临时文件并保留源文件")
            checksum = f"sha256:{dst_h}"

        # Stage 4: COMMITTING (atomic replace + preserve mtime)
        os.replace(tmp_os, dst_os)
        try:
            shutil.copystat(src_os, dst_os)
        except OSError:
            pass
    except BaseException:
        # Always clean .mediaarker.tmp on cancel / I/O error / checksum failure; NEVER touch src!
        if os.path.exists(tmp_os):
            try:
                os.remove(tmp_os)
            except OSError:
                pass
        raise

    # Stage 5: CLEANING_SOURCE (only for safe_move)
    warning: str | None = None
    if mode == "safe_move":
        try:
            os.remove(src_os)
        except OSError as exc:
            warning = f"目标文件已安全校验落盘，但删除源文件失败：{exc}"

    return checksum, warning


def two_phase_rename_batch(pairs: list[tuple[Path, Path]]) -> list[tuple[Path, Path]]:
    """
    Safely execute a batch of same-filesystem renames using Two-Phase Rename:
    - Handles cyclic/chained renames (e.g. E02->E01, E03->E02) without overwriting.
    - Handles case-only renames on Windows NTFS (e.g. season 1 -> Season 1).
    """
    active: list[tuple[Path, Path]] = [
        (src, dst)
        for src, dst in pairs
        if to_display_path(src) != to_display_path(dst)
    ]
    if not active:
        return []

    src_keys = {normalize_case_key(src) for src, _ in active}
    staged: list[tuple[Path, Path, Path]] = []

    for src, dst in active:
        dst_key = normalize_case_key(dst)
        needs_temp = dst_key in src_keys or is_case_only_rename(src, dst)
        if needs_temp:
            tmp_path = _make_temp_sibling(src)
            while safe_exists(tmp_path):
                tmp_path = _make_temp_sibling(src)
            safe_rename(src, tmp_path)
            staged.append((src, tmp_path, dst))
        else:
            staged.append((src, src, dst))

    completed: list[tuple[Path, Path]] = []
    for orig_src, current, final_dst in staged:
        safe_rename(current, final_dst)
        completed.append((orig_src, final_dst))

    return completed


def _collect_missing_dirs(target_dir: Path) -> list[Path]:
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
    delete_junk: bool = False,
) -> list[Path]:
    removed: list[Path] = []
    junk_lower = {j.lower() for j in (ignore_junk or [])}
    stop_key = normalize_case_key(stop_before)

    # Expand all candidate dirs and their ancestors up to stop_before, then check deepest-first
    all_dirs: dict[str, Path] = {}
    for directory in candidate_dirs:
        current = directory
        while True:
            key = normalize_case_key(current)
            if key == stop_key or current == current.parent:
                break
            all_dirs.setdefault(key, current)
            current = current.parent

    ordered = sorted(all_dirs.values(), key=lambda p: len(p.parts), reverse=True)
    for current in ordered:
        if not safe_is_dir(current):
            continue
        try:
            entries = list(os.scandir(to_os_path(current)))
        except OSError:
            continue
        non_junk = [e for e in entries if e.name.lower() not in junk_lower]
        if non_junk:
            continue
        if entries and not delete_junk:
            continue
        if entries and delete_junk:
            for junk_e in entries:
                try:
                    os.remove(junk_e.path)
                except OSError:
                    pass
        try:
            safe_rmdir(current)
            removed.append(current)
        except OSError:
            continue

    return removed


async def execute_rename_plan(
    plan: ExecutionPlan,
    db: Database,
    *,
    batch_id: str | None = None,
    skip_src_keys: set[str] | None = None,
    clean_empty_source_dirs: bool = True,
    ignore_junk_when_cleaning: list[str] | None = None,
    backup_root: Path | None = None,
    keep_undo_backups_batches: int = 30,
    verify_mode: Literal["size", "fast_hash", "full_hash"] = "size",
    force_cross_fs: bool = False,
    cancel_event: threading.Event | None = None,
    on_item_progress: Callable[[str, int, int, int, int], None] | None = None,
) -> BatchExecutionResult:
    """
    Execute an approved ExecutionPlan across all 4 modes (rename, safe_move, copy, hardlink)
    with full SQLite audit log, lossless subtitle UTF-8 backup, and cancel/retry support.
    """
    if not plan.can_execute:
        raise ValueError("ExecutionPlan contains blocking errors and cannot be executed.")

    actual_batch_id = batch_id or uuid.uuid4().hex
    now_iso = _utc_now_iso()
    effective_backup_root = backup_root or (db.db_path.parent / "undo_backups")
    skip_set = skip_src_keys or set()

    active_ops = [
        op
        for op in plan.operations
        if op.action != "keep" and normalize_case_key(op.src_path) not in skip_set
    ]

    case_dir_ops: list[PlanOperation] = []
    move_dir_ops: list[PlanOperation] = []
    rename_file_ops: list[PlanOperation] = []
    transfer_file_ops: list[PlanOperation] = []
    transcode_only_ops: list[PlanOperation] = []

    for op in active_ops:
        if op.action == "rename_dir":
            if is_case_only_rename(op.src_path, op.dst_path):
                case_dir_ops.append(op)
            else:
                move_dir_ops.append(op)
        elif op.action in ("safe_move", "copy", "hardlink"):
            transfer_file_ops.append(op)
        elif op.action == "transcode_subtitle":
            transcode_only_ops.append(op)
        else:
            rename_file_ops.append(op)

    async with db.connection() as conn:
        existing_cur = await conn.execute(
            "SELECT batch_id FROM task_batches WHERE batch_id = ?",
            (actual_batch_id,),
        )
        exists_row = await existing_cur.fetchone()
        if exists_row is None:
            await conn.execute(
                """
                INSERT INTO task_batches (
                    batch_id, mode, status, summary_title,
                    total_files, completed_files, total_bytes, processed_bytes,
                    plan_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    actual_batch_id,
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
        else:
            await conn.execute(
                "UPDATE task_batches SET status = 'running' WHERE batch_id = ?",
                (actual_batch_id,),
            )
        await conn.commit()

    # (item_type, action, src, dst, size, checksum, status, error, backup_info)
    recorded_items: list[
        tuple[str, str, str, str, int, str | None, str, str | None, tuple[str, str] | None]
    ] = []
    errors: list[str] = []
    warnings: list[str] = []
    completed_count = 0
    processed_bytes = 0
    cancelled = False

    def _emit_progress(current_name: str, delta: int) -> None:
        nonlocal processed_bytes
        processed_bytes += delta
        if on_item_progress:
            on_item_progress(
                current_name,
                completed_count,
                len(active_ops),
                processed_bytes,
                plan.total_bytes,
            )

    try:
        # Step 1: Case-only directory renames first
        case_dir_ops.sort(key=lambda o: len(Path(o.src_path).parts))
        for op in case_dir_ops:
            two_phase_rename_batch([(Path(op.src_path), Path(op.dst_path))])
            recorded_items.append(
                ("dir", "rename_dir", op.src_path, op.dst_path, 0, None, "completed", None, None)
            )
            completed_count += 1

        # Step 2: Create missing destination directories
        created_dirs_seen: set[str] = set()
        for op in rename_file_ops + transfer_file_ops + move_dir_ops:
            dst_parent = Path(op.dst_path).parent
            for missing_dir in _collect_missing_dirs(dst_parent):
                key = normalize_case_key(missing_dir)
                if key not in created_dirs_seen:
                    safe_mkdir(missing_dir, parents=True, exist_ok=True)
                    created_dirs_seen.add(key)
                    d_str = to_display_path(missing_dir)
                    recorded_items.append(
                        ("mkdir", "mkdir", d_str, d_str, 0, None, "completed", None, None)
                    )

        # Step 3: In-place two-phase file renames
        if rename_file_ops:
            pairs = [(Path(op.src_path), Path(op.dst_path)) for op in rename_file_ops]
            two_phase_rename_batch(pairs)
            for op in rename_file_ops:
                backup_info: tuple[str, str] | None = None
                if op.item_type == "subtitle" and op.needs_transcode:
                    orig_enc, orig_raw = transcode_subtitle_file_to_utf8(op.dst_path)
                    seq_idx = len(recorded_items) + 1
                    rel_bak = save_subtitle_undo_backup(
                        effective_backup_root, actual_batch_id, seq_idx, orig_raw
                    )
                    backup_info = (orig_enc, rel_bak)

                recorded_items.append(
                    (
                        op.item_type,
                        "rename",
                        op.src_path,
                        op.dst_path,
                        op.file_size,
                        None,
                        "completed",
                        None,
                        backup_info,
                    )
                )
                completed_count += 1
                _emit_progress(Path(op.dst_path).name, op.file_size)

        # Step 3b: Transfer file operations (safe_move / copy / hardlink)
        for op in transfer_file_ops:
            if cancel_event and cancel_event.is_set():
                cancelled = True
                break
            mode_arg: Literal["safe_move", "copy", "hardlink"] = (
                op.action if op.action in ("safe_move", "copy", "hardlink") else "copy"
            )
            fname = Path(op.dst_path).name
            checksum, warn = safe_transfer_file(
                op.src_path,
                op.dst_path,
                mode=mode_arg,
                verify_mode=verify_mode,
                force_cross_fs=force_cross_fs,
                cancel_event=cancel_event,
                on_progress=lambda delta, fn=fname: _emit_progress(fn, delta),
            )
            if warn:
                warnings.append(warn)

            backup_info = None
            if op.item_type == "subtitle" and op.needs_transcode:
                orig_enc, orig_raw = transcode_subtitle_file_to_utf8(op.dst_path)
                if mode_arg == "safe_move":
                    seq_idx = len(recorded_items) + 1
                    rel_bak = save_subtitle_undo_backup(
                        effective_backup_root, actual_batch_id, seq_idx, orig_raw
                    )
                    backup_info = (orig_enc, rel_bak)

            recorded_items.append(
                (
                    op.item_type,
                    mode_arg,
                    op.src_path,
                    op.dst_path,
                    op.file_size,
                    checksum,
                    "completed",
                    warn,
                    backup_info,
                )
            )
            completed_count += 1

        # Step 3c: In-place UTF-8 transcode-only subtitles
        if not cancelled:
            for op in transcode_only_ops:
                orig_enc, orig_raw = transcode_subtitle_file_to_utf8(op.dst_path)
                seq_idx = len(recorded_items) + 1
                rel_bak = save_subtitle_undo_backup(
                    effective_backup_root, actual_batch_id, seq_idx, orig_raw
                )
                recorded_items.append(
                    (
                        "subtitle",
                        "transcode_subtitle",
                        op.src_path,
                        op.dst_path,
                        op.file_size,
                        None,
                        "completed",
                        None,
                        (orig_enc, rel_bak),
                    )
                )
                completed_count += 1
                _emit_progress(Path(op.dst_path).name, op.file_size)

        # Step 4: Move protected BD directories (in-place mode)
        if not cancelled:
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
                            None,
                            "completed",
                            None,
                            None,
                        )
                    )
                    completed_count += 1
                    _emit_progress(dst_p.name, op.file_size)

        # Step 5: Clean empty source directories (only for rename & safe_move when not cancelled)
        if not cancelled and clean_empty_source_dirs and plan.mode in ("rename", "safe_move"):
            source_root_p = Path(plan.source_root)
            moved_ops = [
                op for op in (rename_file_ops + transfer_file_ops)
                if op.action in ("rename", "safe_move")
            ]
            candidates: set[Path] = {Path(op.src_path).parent for op in moved_ops}
            if normalize_case_key(plan.source_root) != normalize_case_key(plan.target_root):
                candidates.add(source_root_p)
            removed_dirs = _cleanup_empty_dirs(
                candidates,
                stop_before=source_root_p.parent,
                ignore_junk=ignore_junk_when_cleaning,
                delete_junk=(plan.mode == "safe_move"),
            )
            for rdir in removed_dirs:
                r_str = to_display_path(rdir)
                recorded_items.append(
                    ("dir", "rmdir", r_str, r_str, 0, None, "completed", None, None)
                )

        prune_old_subtitle_backups(effective_backup_root, keep_undo_backups_batches)
        status: Literal["completed", "partial_failed", "failed", "cancelled"] = (
            "cancelled" if cancelled else "completed"
        )
    except TransferCancelledError as exc:
        warnings.append(str(exc))
        status = "cancelled"
    except Exception as exc:
        errors.append(str(exc))
        status = "partial_failed" if completed_count > 0 else "failed"

    finished_iso = _utc_now_iso()
    async with db.connection() as conn:
        # Determine starting seq_order (supports retry appending cleanly)
        seq_cur = await conn.execute(
            "SELECT COALESCE(MAX(seq_order), 0) FROM task_items WHERE batch_id = ?",
            (actual_batch_id,),
        )
        base_seq = (await seq_cur.fetchone())[0]

        for offset, item in enumerate(recorded_items, start=1):
            item_type, action, src_p, dst_p, fsize, cksum, st, err_msg, bak = item
            cursor = await conn.execute(
                """
                INSERT INTO task_items (
                    batch_id, item_type, action, src_path, dst_path,
                    file_size, checksum, status, error_message, seq_order
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    actual_batch_id,
                    item_type,
                    action,
                    src_p,
                    dst_p,
                    fsize,
                    cksum,
                    st,
                    err_msg,
                    base_seq + offset,
                ),
            )
            task_item_id = cursor.lastrowid
            if bak is not None:
                orig_enc, rel_bak = bak
                await conn.execute(
                    """
                    INSERT INTO subtitle_backups (
                        batch_id, task_item_id, original_encoding, backup_rel_path, created_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (actual_batch_id, task_item_id, orig_enc, rel_bak, finished_iso),
                )

        # Compute cumulative completed counts in DB (handles retry accurately)
        tot_cur = await conn.execute(
            """
            SELECT COUNT(*), COALESCE(SUM(file_size), 0)
            FROM task_items
            WHERE batch_id = ? AND status = 'completed'
              AND action NOT IN ('mkdir', 'rmdir')
            """,
            (actual_batch_id,),
        )
        cum_files, cum_bytes = await tot_cur.fetchone()

        await conn.execute(
            """
            UPDATE task_batches
            SET status = ?, completed_files = ?, processed_bytes = ?, finished_at = ?
            WHERE batch_id = ?
            """,
            (status, cum_files, cum_bytes, finished_iso, actual_batch_id),
        )
        await conn.commit()

    return BatchExecutionResult(
        batch_id=actual_batch_id,
        status=status,
        completed_files=completed_count,
        total_files=len(active_ops),
        errors=errors,
        warnings=warnings,
    )
