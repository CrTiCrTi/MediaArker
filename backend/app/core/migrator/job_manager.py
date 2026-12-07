from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import uuid
from collections import deque
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import ConfigManager
from app.core.jellyfin import JellyfinClient
from app.core.migrator.executor import TMP_SUFFIX, BatchExecutionResult, execute_rename_plan
from app.core.path_utils import normalize_case_key, safe_exists, to_os_path
from app.core.renamer.planner import ExecutionPlan
from app.db.database import Database


class JobManager:
    """
    Serial background job queue with ThreadPoolExecutor(max_workers=2) for heavy disk I/O,
    SSE live progress/speed/ETA broadcast, safe cancellation, retry, and crash recovery.
    """

    def __init__(
        self,
        config_manager: ConfigManager,
        db: Database,
        *,
        jellyfin_transport=None,
    ) -> None:
        self.config_manager = config_manager
        self.db = db
        self.jellyfin_transport = jellyfin_transport
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ma-io")
        self._queue: asyncio.Queue[tuple[str, ExecutionPlan, set[str], bool]] = asyncio.Queue()
        self._worker_task: asyncio.Task[None] | None = None
        self._cancel_events: dict[str, threading.Event] = {}
        self._batch_done_events: dict[str, asyncio.Event] = {}
        self._batch_results: dict[str, BatchExecutionResult] = {}
        self._live_state: dict[str, dict[str, Any]] = {}
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        await self.recover_interrupted_jobs()
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._worker_loop())

    async def stop(self) -> None:
        for ev in self._cancel_events.values():
            ev.set()
        if self._worker_task is not None and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
        self._executor.shutdown(wait=False)

    async def recover_interrupted_jobs(self) -> list[str]:
        """
        On service startup, mark any orphaned 'running'/'pending' batches as 'interrupted'
        and sweep leftover *.mediaarker.tmp files in their target directories.
        """
        recovered: list[str] = []
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self.db.connection() as conn:
            cursor = await conn.execute(
                "SELECT batch_id, plan_json FROM task_batches WHERE status IN ('running', 'pending')"
            )
            rows = await cursor.fetchall()
            for r in rows:
                batch_id = r["batch_id"]
                recovered.append(batch_id)
                try:
                    plan = ExecutionPlan.model_validate_json(r["plan_json"])
                    self._cleanup_orphan_tmps(Path(plan.target_root))
                except Exception:
                    pass
                await conn.execute(
                    "UPDATE task_batches SET status = 'interrupted', finished_at = ? WHERE batch_id = ?",
                    (now_iso, batch_id),
                )
            await conn.commit()
        return recovered

    @staticmethod
    def _cleanup_orphan_tmps(target_root: Path) -> int:
        removed = 0
        if not safe_exists(target_root):
            return 0
        for dirpath, _, filenames in os.walk(to_os_path(target_root)):
            for fname in filenames:
                if fname.endswith(TMP_SUFFIX):
                    try:
                        os.remove(os.path.join(dirpath, fname))
                        removed += 1
                    except OSError:
                        pass
        return removed

    def _broadcast(self, event: dict[str, Any]) -> None:
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def _broadcast_threadsafe(self, event: dict[str, Any]) -> None:
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._broadcast, event)

    async def subscribe(self) -> AsyncIterator[str]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        self._subscribers.add(q)
        try:
            # Immediately push snapshot of active jobs
            snapshot = {"type": "snapshot", "jobs": list(self._live_state.values())}
            yield f"data: {json.dumps(snapshot, ensure_ascii=False)}\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            self._subscribers.discard(q)

    async def submit(
        self,
        plan: ExecutionPlan,
        *,
        force_cross_fs: bool = False,
    ) -> str:
        if not plan.can_execute:
            raise ValueError("ExecutionPlan contains blocking errors and cannot be executed.")

        batch_id = uuid.uuid4().hex
        now_iso = datetime.now(timezone.utc).isoformat()
        active_ops = [op for op in plan.operations if op.action != "keep"]

        async with self.db.connection() as conn:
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
                    "pending",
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

        self._cancel_events[batch_id] = threading.Event()
        self._batch_done_events[batch_id] = asyncio.Event()
        state = {
            "batch_id": batch_id,
            "mode": plan.mode,
            "status": "pending",
            "summary_title": plan.summary_title,
            "current_file": "",
            "completed_files": 0,
            "total_files": len(active_ops),
            "processed_bytes": 0,
            "total_bytes": plan.total_bytes,
            "progress_percent": 0.0,
            "speed_mbps": 0.0,
            "eta_seconds": None,
        }
        self._live_state[batch_id] = state
        self._broadcast({"type": "job_queued", **state})

        if self._worker_task is None or self._worker_task.done():
            await self.start()
        await self._queue.put((batch_id, plan, set(), force_cross_fs))
        return batch_id

    async def wait_for_batch(self, batch_id: str, timeout: float = 60.0) -> BatchExecutionResult:
        ev = self._batch_done_events.get(batch_id)
        if ev is not None:
            await asyncio.wait_for(ev.wait(), timeout=timeout)
        res = self._batch_results.get(batch_id)
        if res is None:
            raise KeyError(f"Batch result not found: {batch_id}")
        return res

    async def cancel(self, batch_id: str) -> bool:
        ev = self._cancel_events.get(batch_id)
        if ev is None:
            return False
        ev.set()
        if batch_id in self._live_state:
            self._live_state[batch_id]["status"] = "cancelling"
            self._broadcast({"type": "job_cancelling", **self._live_state[batch_id]})
        return True

    async def retry(self, batch_id: str, *, force_cross_fs: bool = False) -> str:
        """Resume an interrupted/failed/cancelled batch, skipping already-completed files."""
        async with self.db.connection() as conn:
            cur = await conn.execute(
                "SELECT status, plan_json FROM task_batches WHERE batch_id = ?",
                (batch_id,),
            )
            row = await cur.fetchone()
            if not row:
                raise KeyError(f"Batch not found: {batch_id}")
            if row["status"] not in ("interrupted", "failed", "partial_failed", "cancelled"):
                raise ValueError(f"批次状态为 {row['status']}，无需续跑")

            plan = ExecutionPlan.model_validate_json(row["plan_json"])
            done_cur = await conn.execute(
                """
                SELECT src_path FROM task_items
                WHERE batch_id = ? AND status = 'completed'
                  AND action NOT IN ('mkdir', 'rmdir')
                """,
                (batch_id,),
            )
            done_keys = {normalize_case_key(r["src_path"]) for r in await done_cur.fetchall()}

        self._cancel_events[batch_id] = threading.Event()
        self._batch_done_events[batch_id] = asyncio.Event()
        if self._worker_task is None or self._worker_task.done():
            await self.start()
        await self._queue.put((batch_id, plan, done_keys, force_cross_fs))
        return batch_id

    async def _worker_loop(self) -> None:
        while True:
            batch_id, plan, skip_keys, force_cross_fs = await self._queue.get()
            try:
                await self._run_single_job(batch_id, plan, skip_keys, force_cross_fs)
            finally:
                self._queue.task_done()

    async def _run_single_job(
        self,
        batch_id: str,
        plan: ExecutionPlan,
        skip_keys: set[str],
        force_cross_fs: bool,
    ) -> None:
        cfg = self.config_manager.get()
        cancel_ev = self._cancel_events.setdefault(batch_id, threading.Event())
        backup_root = self.config_manager.config_dir / "undo_backups"
        samples: deque[tuple[float, int]] = deque(maxlen=16)
        last_push = 0.0

        def _on_progress(
            current_file: str,
            completed_files: int,
            total_files: int,
            processed_bytes: int,
            total_bytes: int,
        ) -> None:
            nonlocal last_push
            now = time.monotonic()
            samples.append((now, processed_bytes))
            speed_mbps = 0.0
            eta_seconds: int | None = None
            if len(samples) >= 2:
                dt = samples[-1][0] - samples[0][0]
                db_bytes = samples[-1][1] - samples[0][1]
                if dt > 0.05 and db_bytes >= 0:
                    bps = db_bytes / dt
                    speed_mbps = round(bps / (1024 * 1024), 2)
                    if bps > 0 and total_bytes > processed_bytes:
                        eta_seconds = int((total_bytes - processed_bytes) / bps)

            pct = (
                round(min(100.0, (processed_bytes / total_bytes) * 100.0), 1)
                if total_bytes > 0
                else (round((completed_files / total_files) * 100.0, 1) if total_files else 100.0)
            )
            state = {
                "batch_id": batch_id,
                "mode": plan.mode,
                "status": "running",
                "summary_title": plan.summary_title,
                "current_file": current_file,
                "completed_files": completed_files,
                "total_files": total_files,
                "processed_bytes": processed_bytes,
                "total_bytes": total_bytes,
                "progress_percent": pct,
                "speed_mbps": speed_mbps,
                "eta_seconds": eta_seconds,
            }
            self._live_state[batch_id] = state
            if now - last_push >= 0.15 or completed_files == total_files:
                last_push = now
                self._broadcast_threadsafe({"type": "job_progress", **state})

        def _sync_entry() -> BatchExecutionResult:
            return asyncio.run(
                execute_rename_plan(
                    plan,
                    self.db,
                    batch_id=batch_id,
                    skip_src_keys=skip_keys,
                    clean_empty_source_dirs=cfg.migration.clean_empty_source_dirs,
                    ignore_junk_when_cleaning=cfg.migration.ignore_junk_when_cleaning,
                    backup_root=backup_root,
                    keep_undo_backups_batches=cfg.subtitle.keep_undo_backups_batches,
                    verify_mode=cfg.migration.verify_mode,
                    force_cross_fs=force_cross_fs,
                    cancel_event=cancel_ev,
                    on_item_progress=_on_progress,
                )
            )

        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(self._executor, _sync_entry)

        # Jellyfin incremental notification on clean completion
        jf_notice: dict[str, Any] | None = None
        if (
            result.status == "completed"
            and cfg.jellyfin.enabled
            and cfg.jellyfin.auto_refresh_after_job
        ):
            jf_client = JellyfinClient(
                url=cfg.jellyfin.url,
                api_key=cfg.jellyfin.api_key,
                transport=self.jellyfin_transport,
            )
            jf_notice = await jf_client.notify_updated([plan.target_root])
            if not jf_notice.get("ok"):
                result.warnings.append(jf_notice.get("message", "Jellyfin 通知失败"))

        self._batch_results[batch_id] = result
        final_state = {
            **self._live_state.get(batch_id, {}),
            "batch_id": batch_id,
            "mode": plan.mode,
            "status": result.status,
            "summary_title": plan.summary_title,
            "completed_files": result.completed_files,
            "total_files": result.total_files,
            "progress_percent": 100.0 if result.status == "completed" else self._live_state.get(batch_id, {}).get("progress_percent", 0.0),
            "errors": result.errors,
            "warnings": result.warnings,
            "jellyfin_notice": jf_notice,
        }
        self._live_state[batch_id] = final_state
        self._broadcast({"type": "job_finished", **final_state})

        done_ev = self._batch_done_events.get(batch_id)
        if done_ev is not None:
            done_ev.set()
