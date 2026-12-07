from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.core.migrator.executor import two_phase_rename_batch
from app.core.path_utils import (
    is_case_only_rename,
    normalize_case_key,
    safe_exists,
    safe_is_dir,
    safe_mkdir,
    safe_rmdir,
    to_os_path,
)
from app.db.database import Database


class UndoConflict(BaseModel):
    item_id: int
    action: str
    current_path: str
    restore_path: str
    reason: str


class UndoPreview(BaseModel):
    batch_id: str
    status: str
    can_undo: bool
    items_to_restore: int
    conflicts: list[UndoConflict] = Field(default_factory=list)


class UndoResult(BaseModel):
    batch_id: str
    status: Literal["undone", "failed"]
    restored_items: int
    errors: list[str] = Field(default_factory=list)


async def preview_undo(
    batch_id: str,
    db: Database,
    *,
    backup_root: Path | None = None,
) -> UndoPreview:
    """Preview reverse operations for a batch and check for missing targets or occupied restore paths."""
    effective_backup_root = backup_root or (db.db_path.parent / "undo_backups")
    async with db.connection() as conn:
        cursor = await conn.execute(
            "SELECT batch_id, status, mode FROM task_batches WHERE batch_id = ?",
            (batch_id,),
        )
        batch = await cursor.fetchone()
        if not batch:
            raise KeyError(f"Batch not found: {batch_id}")

        item_cursor = await conn.execute(
            """
            SELECT id, item_type, action, src_path, dst_path, status, seq_order
            FROM task_items
            WHERE batch_id = ? AND status = 'completed'
            ORDER BY seq_order DESC
            """,
            (batch_id,),
        )
        rows = await item_cursor.fetchall()

        bak_cursor = await conn.execute(
            "SELECT task_item_id, backup_rel_path FROM subtitle_backups WHERE batch_id = ?",
            (batch_id,),
        )
        backups = {r["task_item_id"]: r["backup_rel_path"] for r in await bak_cursor.fetchall()}

    if batch["status"] == "undone":
        return UndoPreview(
            batch_id=batch_id,
            status=batch["status"],
            can_undo=False,
            items_to_restore=0,
            conflicts=[
                UndoConflict(
                    item_id=0,
                    action="batch",
                    current_path="",
                    restore_path="",
                    reason="该批次已回滚，无需重复操作",
                )
            ],
        )

    rename_rows = [r for r in rows if r["action"] == "rename"]
    current_keys = {normalize_case_key(r["dst_path"]) for r in rename_rows}
    conflicts: list[UndoConflict] = []

    for r in rows:
        action = r["action"]
        if action in ("rename", "rename_dir"):
            curr = Path(r["dst_path"])
            orig = Path(r["src_path"])
            if not safe_exists(curr):
                conflicts.append(
                    UndoConflict(
                        item_id=r["id"],
                        action=action,
                        current_path=r["dst_path"],
                        restore_path=r["src_path"],
                        reason=f"当前路径已不存在，无法回滚：{r['dst_path']}",
                    )
                )
                continue
            orig_key = normalize_case_key(orig)
            if (
                safe_exists(orig)
                and orig_key not in current_keys
                and not is_case_only_rename(curr, orig)
            ):
                conflicts.append(
                    UndoConflict(
                        item_id=r["id"],
                        action=action,
                        current_path=r["dst_path"],
                        restore_path=r["src_path"],
                        reason=f"原路径已被外部文件占用：{r['src_path']}",
                    )
                )
        elif action == "transcode_subtitle":
            if not safe_exists(r["dst_path"]):
                conflicts.append(
                    UndoConflict(
                        item_id=r["id"],
                        action=action,
                        current_path=r["dst_path"],
                        restore_path=r["src_path"],
                        reason=f"字幕文件已不存在：{r['dst_path']}",
                    )
                )
            elif r["id"] in backups and not safe_exists(effective_backup_root / backups[r["id"]]):
                conflicts.append(
                    UndoConflict(
                        item_id=r["id"],
                        action=action,
                        current_path=r["dst_path"],
                        restore_path=r["src_path"],
                        reason="原编码备份文件缺失，无法还原字幕编码",
                    )
                )

    return UndoPreview(
        batch_id=batch_id,
        status=batch["status"],
        can_undo=len(conflicts) == 0 and len(rows) > 0,
        items_to_restore=len(rows),
        conflicts=conflicts,
    )


async def execute_undo(
    batch_id: str,
    db: Database,
    *,
    backup_root: Path | None = None,
) -> UndoResult:
    """
    Execute one-click Undo for a completed batch, restoring files, directory casing,
    and original pre-transcode subtitle bytes 100%.
    """
    effective_backup_root = backup_root or (db.db_path.parent / "undo_backups")
    preview = await preview_undo(batch_id, db, backup_root=effective_backup_root)
    if not preview.can_undo:
        reasons = [c.reason for c in preview.conflicts] or ["无可回滚项"]
        return UndoResult(
            batch_id=batch_id,
            status="failed",
            restored_items=0,
            errors=reasons,
        )

    async with db.connection() as conn:
        cursor = await conn.execute(
            """
            SELECT id, item_type, action, src_path, dst_path, seq_order
            FROM task_items
            WHERE batch_id = ? AND status = 'completed'
            ORDER BY seq_order DESC
            """,
            (batch_id,),
        )
        rows = await cursor.fetchall()

        bak_cursor = await conn.execute(
            "SELECT task_item_id, backup_rel_path FROM subtitle_backups WHERE batch_id = ?",
            (batch_id,),
        )
        backups = {r["task_item_id"]: r["backup_rel_path"] for r in await bak_cursor.fetchall()}

    rmdir_rows = [r for r in rows if r["action"] == "rmdir"]
    file_rename_rows = [r for r in rows if r["action"] == "rename"]
    copy_rows = [r for r in rows if r["action"] == "copy"]
    transcode_only_rows = [r for r in rows if r["action"] == "transcode_subtitle"]
    mkdir_rows = [r for r in rows if r["action"] == "mkdir"]
    dir_rename_rows = [r for r in rows if r["action"] == "rename_dir"]

    case_dir_rows = [
        r for r in dir_rename_rows if is_case_only_rename(r["dst_path"], r["src_path"])
    ]
    move_dir_rows = [
        r for r in dir_rename_rows if not is_case_only_rename(r["dst_path"], r["src_path"])
    ]

    restored = 0
    errors: list[str] = []

    try:
        # 1. Recreate removed empty source directories (shallowest first)
        for r in sorted(rmdir_rows, key=lambda x: len(Path(x["src_path"]).parts)):
            safe_mkdir(r["src_path"], parents=True, exist_ok=True)
            restored += 1

        # 2. Move protected directories back to original paths
        for r in move_dir_rows:
            orig_p = Path(r["src_path"])
            safe_mkdir(orig_p.parent, parents=True, exist_ok=True)
            two_phase_rename_batch([(Path(r["dst_path"]), orig_p)])
            restored += 1

        # 3. Reverse file renames via two_phase_rename_batch and restore any subtitle raw bytes
        if file_rename_rows:
            for r in file_rename_rows:
                safe_mkdir(Path(r["src_path"]).parent, parents=True, exist_ok=True)
            reverse_pairs = [
                (Path(r["dst_path"]), Path(r["src_path"])) for r in file_rename_rows
            ]
            two_phase_rename_batch(reverse_pairs)
            for r in file_rename_rows:
                if r["id"] in backups:
                    bak_path = effective_backup_root / backups[r["id"]]
                    if safe_exists(bak_path):
                        raw_orig = Path(to_os_path(bak_path)).read_bytes()
                        Path(to_os_path(r["src_path"])).write_bytes(raw_orig)
            restored += len(file_rename_rows)

        # 3b. Restore transcode-only subtitles from raw byte backups
        for r in transcode_only_rows:
            if r["id"] in backups:
                bak_path = effective_backup_root / backups[r["id"]]
                if safe_exists(bak_path):
                    raw_orig = Path(to_os_path(bak_path)).read_bytes()
                    Path(to_os_path(r["src_path"])).write_bytes(raw_orig)
            restored += 1

        # 3c. Remove copied imported subtitles
        for r in copy_rows:
            dst_p = Path(r["dst_path"])
            if safe_exists(dst_p):
                os.remove(to_os_path(dst_p))
            restored += 1

        # 4. Remove newly created directories if now empty (deepest first)
        for r in sorted(mkdir_rows, key=lambda x: len(Path(x["dst_path"]).parts), reverse=True):
            d_path = Path(r["dst_path"])
            if safe_is_dir(d_path):
                try:
                    if not list(os.scandir(to_os_path(d_path))):
                        safe_rmdir(d_path)
                except OSError:
                    pass
            restored += 1

        # 5. Reverse case-only directory renames (deepest first)
        for r in sorted(case_dir_rows, key=lambda x: len(Path(x["dst_path"]).parts), reverse=True):
            two_phase_rename_batch([(Path(r["dst_path"]), Path(r["src_path"]))])
            restored += 1

    except Exception as exc:
        errors.append(str(exc))
        return UndoResult(
            batch_id=batch_id,
            status="failed",
            restored_items=restored,
            errors=errors,
        )

    async with db.connection() as conn:
        await conn.execute(
            "UPDATE task_items SET status = 'undone' WHERE batch_id = ? AND status = 'completed'",
            (batch_id,),
        )
        await conn.execute(
            "UPDATE task_batches SET status = 'undone' WHERE batch_id = ?",
            (batch_id,),
        )
        await conn.commit()

    return UndoResult(
        batch_id=batch_id,
        status="undone",
        restored_items=restored,
        errors=[],
    )
