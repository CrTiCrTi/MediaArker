from __future__ import annotations

import aiosqlite

MIGRATIONS: list[tuple[int, str, str]] = [
    (
        1,
        "initial_schema",
        """
        CREATE TABLE IF NOT EXISTS task_batches (
            batch_id TEXT PRIMARY KEY,
            mode TEXT NOT NULL,
            status TEXT NOT NULL,
            summary_title TEXT NOT NULL DEFAULT '',
            total_files INTEGER NOT NULL DEFAULT 0,
            completed_files INTEGER NOT NULL DEFAULT 0,
            total_bytes INTEGER NOT NULL DEFAULT 0,
            processed_bytes INTEGER NOT NULL DEFAULT 0,
            plan_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            finished_at TEXT
        );

        CREATE TABLE IF NOT EXISTS task_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT NOT NULL,
            item_type TEXT NOT NULL,
            action TEXT NOT NULL,
            src_path TEXT NOT NULL,
            dst_path TEXT NOT NULL,
            file_size INTEGER NOT NULL DEFAULT 0,
            checksum TEXT,
            status TEXT NOT NULL,
            error_message TEXT,
            seq_order INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (batch_id) REFERENCES task_batches(batch_id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_task_items_batch_seq
            ON task_items(batch_id, seq_order);

        CREATE TABLE IF NOT EXISTS subtitle_backups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT NOT NULL,
            task_item_id INTEGER NOT NULL,
            original_encoding TEXT NOT NULL,
            backup_rel_path TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (batch_id) REFERENCES task_batches(batch_id) ON DELETE CASCADE,
            FOREIGN KEY (task_item_id) REFERENCES task_items(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS metadata_cache (
            cache_key TEXT PRIMARY KEY,
            source TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_metadata_cache_expires
            ON metadata_cache(expires_at);
        """,
    ),
]


async def apply_migrations(conn: aiosqlite.Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    cursor = await conn.execute("SELECT version FROM schema_migrations")
    applied = {row[0] for row in await cursor.fetchall()}

    for version, name, sql in MIGRATIONS:
        if version in applied:
            continue
        await conn.executescript(sql)
        await conn.execute(
            "INSERT INTO schema_migrations (version, name) VALUES (?, ?)",
            (version, name),
        )
    await conn.commit()
