from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.core.migrator.executor import BatchExecutionResult
from app.core.migrator.job_manager import JobManager
from app.core.path_utils import assert_path_allowed
from app.models.schemas import ExecuteJobRequest, TaskBatchDetail, TaskBatchSummary, TaskItemRecord

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])


def _get_job_manager(request: Request) -> JobManager:
    return request.app.state.job_manager


@router.get("/stream")
async def stream_jobs(request: Request) -> StreamingResponse:
    """SSE stream broadcasting real-time transfer progress, speed (MB/s), ETA, and job state."""
    jm = _get_job_manager(request)
    return StreamingResponse(
        jm.subscribe(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/execute")
async def execute_job(payload: ExecuteJobRequest, request: Request) -> dict:
    plan = payload.plan
    if not plan.can_execute:
        raise HTTPException(status_code=400, detail="Execution plan has blocking conflicts.")

    try:
        assert_path_allowed(plan.source_root)
        assert_path_allowed(plan.target_root)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    jm = _get_job_manager(request)
    batch_id = await jm.submit(plan)

    if payload.async_mode:
        return {
            "batch_id": batch_id,
            "status": "pending",
            "completed_files": 0,
            "total_files": plan.total_files,
            "errors": [],
            "warnings": [],
        }

    result: BatchExecutionResult = await jm.wait_for_batch(batch_id)
    return result.model_dump(mode="json")


@router.post("/{batch_id}/cancel")
async def cancel_job(batch_id: str, request: Request) -> dict:
    jm = _get_job_manager(request)
    cancelled = await jm.cancel(batch_id)
    if not cancelled:
        raise HTTPException(status_code=404, detail=f"Active job not found: {batch_id}")
    return {"batch_id": batch_id, "status": "cancelling"}


@router.post("/{batch_id}/retry")
async def retry_job(batch_id: str, request: Request, async_mode: bool = False) -> dict:
    jm = _get_job_manager(request)
    try:
        await jm.retry(batch_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if async_mode:
        return {"batch_id": batch_id, "status": "pending"}
    result = await jm.wait_for_batch(batch_id)
    return result.model_dump(mode="json")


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
