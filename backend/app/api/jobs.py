from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from app.core.migrator.executor import BatchExecutionResult, execute_rename_plan
from app.core.path_utils import assert_path_allowed
from app.models.schemas import ExecuteJobRequest, TaskBatchDetail, TaskBatchSummary, TaskItemRecord

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])


@router.post("/execute", response_model=BatchExecutionResult)
async def execute_job(payload: ExecuteJobRequest, request: Request) -> BatchExecutionResult:
    plan = payload.plan
    if not plan.can_execute:
        raise HTTPException(status_code=400, detail="Execution plan has blocking conflicts.")

    try:
        assert_path_allowed(plan.source_root)
        assert_path_allowed(plan.target_root)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    cfg = request.app.state.config_manager.get()
    backup_root = request.app.state.config_manager.config_dir / "undo_backups"
    db = request.app.state.db
    return await execute_rename_plan(
        plan,
        db,
        clean_empty_source_dirs=cfg.migration.clean_empty_source_dirs,
        backup_root=backup_root,
        keep_undo_backups_batches=cfg.subtitle.keep_undo_backups_batches,
    )


@router.get("", response_model=list[TaskBatchSummary])
async def list_jobs(request: Request, limit: int = 50, offset: int = 0) -> list[TaskBatchSummary]:
    db = request.app.state.db
    async with db.connection() as conn:
        cursor = await conn.execute(
            """
            SELECT batch_id, mode, status, summary_title,
                   total_files, completed_files, total_bytes, processed_bytes,
                   created_at, finished_at
            FROM task_batches
            ORDER BY created_at DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        )
        rows = await cursor.fetchall()
    return [TaskBatchSummary(**dict(r)) for r in rows]


@router.get("/{batch_id}", response_model=TaskBatchDetail)
async def get_job_detail(batch_id: str, request: Request) -> TaskBatchDetail:
    db = request.app.state.db
    async with db.connection() as conn:
        cursor = await conn.execute(
            """
            SELECT batch_id, mode, status, summary_title,
                   total_files, completed_files, total_bytes, processed_bytes,
                   created_at, finished_at
            FROM task_batches
            WHERE batch_id = ?
            """,
            (batch_id,),
        )
        batch = await cursor.fetchone()
        if not batch:
            raise HTTPException(status_code=404, detail=f"Job batch not found: {batch_id}")

        item_cursor = await conn.execute(
            """
            SELECT id, batch_id, item_type, action, src_path, dst_path,
                   file_size, checksum, status, error_message, seq_order
            FROM task_items
            WHERE batch_id = ?
            ORDER BY seq_order ASC
            """,
            (batch_id,),
        )
        items = [TaskItemRecord(**dict(r)) for r in await item_cursor.fetchall()]

    return TaskBatchDetail(**dict(batch), items=items)
