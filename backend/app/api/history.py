from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from app.core.undo import UndoPreview, UndoResult, execute_undo, preview_undo
from app.models.schemas import TaskBatchSummary

router = APIRouter(prefix="/api/v1/history", tags=["history"])


@router.get("", response_model=list[TaskBatchSummary])
async def list_history(request: Request, limit: int = 50, offset: int = 0) -> list[TaskBatchSummary]:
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


@router.post("/{batch_id}/undo-preview", response_model=UndoPreview)
async def get_undo_preview(batch_id: str, request: Request) -> UndoPreview:
    db = request.app.state.db
    backup_root = request.app.state.config_manager.config_dir / "undo_backups"
    try:
        return await preview_undo(batch_id, db, backup_root=backup_root)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{batch_id}/undo", response_model=UndoResult)
async def run_undo(batch_id: str, request: Request) -> UndoResult:
    db = request.app.state.db
    backup_root = request.app.state.config_manager.config_dir / "undo_backups"
    try:
        result = await execute_undo(batch_id, db, backup_root=backup_root)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if result.status != "undone":
        raise HTTPException(status_code=409, detail="; ".join(result.errors))
    return result
