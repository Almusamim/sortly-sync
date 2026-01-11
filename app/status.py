"""
Status tracker using SQLite for persistent state.

Tracks sync history, per-store status, and system health.
"""

import sqlite3
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator


def get_default_db_path() -> Path:
    """Get default database path from environment."""
    data_path = Path(os.environ.get("DATA_PATH", "data"))
    return data_path / "status.db"


@dataclass
class SyncRun:
    id: int | None
    started_at: datetime
    completed_at: datetime | None
    status: str  # running, success, failed, partial
    stores_total: int
    stores_completed: int
    items_checked: int
    items_updated: int
    items_failed: int
    duration_seconds: float | None
    error_message: str | None


@dataclass
class StoreStatus:
    store_key: str
    store_name: str
    last_sync_at: datetime | None
    last_status: str | None  # success, failed, skipped
    items_in_sortly: int
    items_updated_last: int
    items_failed_last: int
    error_message: str | None
    consecutive_failures: int


class StatusTracker:
    """Persistent status tracking with SQLite."""
    
    def __init__(self, db_path: Path = None):
        if db_path is None:
            db_path = get_default_db_path()
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
    
    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()
    
    def _init_db(self) -> None:
        """Initialize database schema."""
        with self._conn() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS sync_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at TIMESTAMP NOT NULL,
                    completed_at TIMESTAMP,
                    status TEXT NOT NULL DEFAULT 'running',
                    stores_total INTEGER DEFAULT 0,
                    stores_completed INTEGER DEFAULT 0,
                    items_checked INTEGER DEFAULT 0,
                    items_updated INTEGER DEFAULT 0,
                    items_failed INTEGER DEFAULT 0,
                    duration_seconds REAL,
                    error_message TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                
                CREATE TABLE IF NOT EXISTS store_syncs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL,
                    store_key TEXT NOT NULL,
                    store_name TEXT NOT NULL,
                    started_at TIMESTAMP NOT NULL,
                    completed_at TIMESTAMP,
                    status TEXT NOT NULL DEFAULT 'running',
                    items_in_sortly INTEGER DEFAULT 0,
                    items_in_rowriter INTEGER DEFAULT 0,
                    items_matched INTEGER DEFAULT 0,
                    items_updated INTEGER DEFAULT 0,
                    items_skipped INTEGER DEFAULT 0,
                    items_failed INTEGER DEFAULT 0,
                    error_message TEXT,
                    FOREIGN KEY (run_id) REFERENCES sync_runs(id)
                );
                
                CREATE TABLE IF NOT EXISTS store_status (
                    store_key TEXT PRIMARY KEY,
                    store_name TEXT NOT NULL,
                    last_sync_at TIMESTAMP,
                    last_status TEXT,
                    items_in_sortly INTEGER DEFAULT 0,
                    items_updated_last INTEGER DEFAULT 0,
                    items_failed_last INTEGER DEFAULT 0,
                    error_message TEXT,
                    consecutive_failures INTEGER DEFAULT 0,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                
                CREATE TABLE IF NOT EXISTS system_status (
                    key TEXT PRIMARY KEY,
                    value TEXT,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                
                CREATE INDEX IF NOT EXISTS idx_sync_runs_started ON sync_runs(started_at DESC);
                CREATE INDEX IF NOT EXISTS idx_store_syncs_run ON store_syncs(run_id);
                CREATE INDEX IF NOT EXISTS idx_store_syncs_store ON store_syncs(store_key);
            """)
    
    # ========== Sync Run Methods ==========
    
    def start_run(self, stores_total: int) -> int:
        """Start a new sync run, returns run ID."""
        with self._conn() as conn:
            cursor = conn.execute("""
                INSERT INTO sync_runs (started_at, status, stores_total)
                VALUES (?, 'running', ?)
            """, (datetime.now(), stores_total))
            
            run_id = cursor.lastrowid
            
            conn.execute("""
                INSERT OR REPLACE INTO system_status (key, value, updated_at)
                VALUES ('current_run_id', ?, ?)
            """, (str(run_id), datetime.now()))
            
            conn.execute("""
                INSERT OR REPLACE INTO system_status (key, value, updated_at)
                VALUES ('last_run_started', ?, ?)
            """, (datetime.now().isoformat(), datetime.now()))
            
            return run_id
    
    def update_run(self, run_id: int, **kwargs) -> None:
        """Update a sync run with new values."""
        if not kwargs:
            return
        
        fields = ", ".join(f"{k} = ?" for k in kwargs.keys())
        values = list(kwargs.values()) + [run_id]
        
        with self._conn() as conn:
            conn.execute(f"UPDATE sync_runs SET {fields} WHERE id = ?", values)
    
    def complete_run(self, run_id: int, status: str, error_message: str = None) -> None:
        """Mark a sync run as complete."""
        now = datetime.now()
        
        with self._conn() as conn:
            row = conn.execute(
                "SELECT started_at FROM sync_runs WHERE id = ?", (run_id,)
            ).fetchone()
            
            duration = None
            if row:
                started = datetime.fromisoformat(row["started_at"])
                duration = (now - started).total_seconds()
            
            conn.execute("""
                UPDATE sync_runs 
                SET completed_at = ?, status = ?, duration_seconds = ?, error_message = ?
                WHERE id = ?
            """, (now, status, duration, error_message, run_id))
            
            conn.execute("""
                INSERT OR REPLACE INTO system_status (key, value, updated_at)
                VALUES ('current_run_id', NULL, ?)
            """, (now,))
            
            conn.execute("""
                INSERT OR REPLACE INTO system_status (key, value, updated_at)
                VALUES ('last_run_completed', ?, ?)
            """, (now.isoformat(), now))
            
            conn.execute("""
                INSERT OR REPLACE INTO system_status (key, value, updated_at)
                VALUES ('last_run_status', ?, ?)
            """, (status, now))
    
    def get_current_run(self) -> SyncRun | None:
        """Get currently running sync, if any."""
        with self._conn() as conn:
            row = conn.execute("""
                SELECT * FROM sync_runs WHERE status = 'running' 
                ORDER BY started_at DESC LIMIT 1
            """).fetchone()
            
            if row:
                return self._row_to_sync_run(row)
        return None
    
    def get_last_run(self) -> SyncRun | None:
        """Get most recent completed sync run."""
        with self._conn() as conn:
            row = conn.execute("""
                SELECT * FROM sync_runs 
                WHERE status != 'running'
                ORDER BY started_at DESC LIMIT 1
            """).fetchone()
            
            if row:
                return self._row_to_sync_run(row)
        return None
    
    def get_run_history(self, limit: int = 20) -> list[SyncRun]:
        """Get recent sync run history."""
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT * FROM sync_runs 
                ORDER BY started_at DESC LIMIT ?
            """, (limit,)).fetchall()
            
            return [self._row_to_sync_run(row) for row in rows]
    
    # ========== Store Methods ==========
    
    def start_store_sync(self, run_id: int, store_key: str, store_name: str) -> int:
        """Start syncing a store, returns store sync ID."""
        with self._conn() as conn:
            cursor = conn.execute("""
                INSERT INTO store_syncs (run_id, store_key, store_name, started_at, status)
                VALUES (?, ?, ?, ?, 'running')
            """, (run_id, store_key, store_name, datetime.now()))
            return cursor.lastrowid
    
    def complete_store_sync(
        self, 
        store_sync_id: int, 
        store_key: str,
        status: str,
        items_updated: int = 0,
        items_failed: int = 0,
        items_in_sortly: int = 0,
        error_message: str = None
    ) -> None:
        """Mark store sync as complete and update store status."""
        now = datetime.now()
        
        with self._conn() as conn:
            conn.execute("""
                UPDATE store_syncs 
                SET completed_at = ?, status = ?, items_updated = ?, items_failed = ?, error_message = ?
                WHERE id = ?
            """, (now, status, items_updated, items_failed, error_message, store_sync_id))
            
            row = conn.execute(
                "SELECT store_name FROM store_syncs WHERE id = ?", 
                (store_sync_id,)
            ).fetchone()
            store_name = row["store_name"] if row else store_key
            
            existing = conn.execute(
                "SELECT consecutive_failures FROM store_status WHERE store_key = ?",
                (store_key,)
            ).fetchone()
            
            if status == "success":
                consecutive_failures = 0
            else:
                consecutive_failures = (existing["consecutive_failures"] + 1) if existing else 1
            
            conn.execute("""
                INSERT OR REPLACE INTO store_status 
                (store_key, store_name, last_sync_at, last_status, items_in_sortly,
                 items_updated_last, items_failed_last, error_message, 
                 consecutive_failures, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                store_key, store_name, now, status, items_in_sortly,
                items_updated, items_failed, error_message,
                consecutive_failures, now
            ))
    
    def get_all_store_status(self) -> list[StoreStatus]:
        """Get status for all stores."""
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT * FROM store_status ORDER BY store_name
            """).fetchall()
            
            return [StoreStatus(
                store_key=row["store_key"],
                store_name=row["store_name"],
                last_sync_at=datetime.fromisoformat(row["last_sync_at"]) if row["last_sync_at"] else None,
                last_status=row["last_status"],
                items_in_sortly=row["items_in_sortly"],
                items_updated_last=row["items_updated_last"],
                items_failed_last=row["items_failed_last"],
                error_message=row["error_message"],
                consecutive_failures=row["consecutive_failures"]
            ) for row in rows]
    
    # ========== Statistics ==========
    
    def get_stats(self, days: int = 7) -> dict:
        """Get sync statistics for the last N days."""
        since = datetime.now() - timedelta(days=days)
        
        with self._conn() as conn:
            row = conn.execute("""
                SELECT 
                    COUNT(*) as total_runs,
                    SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) as successful_runs,
                    SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) as failed_runs,
                    SUM(items_updated) as total_items_updated,
                    SUM(items_failed) as total_items_failed,
                    AVG(duration_seconds) as avg_duration
                FROM sync_runs
                WHERE started_at > ?
            """, (since,)).fetchone()
            
            store_failures = conn.execute("""
                SELECT store_key, consecutive_failures 
                FROM store_status 
                WHERE consecutive_failures > 0
            """).fetchall()
            
            return {
                "period_days": days,
                "total_runs": row["total_runs"] or 0,
                "successful_runs": row["successful_runs"] or 0,
                "failed_runs": row["failed_runs"] or 0,
                "success_rate": (row["successful_runs"] / row["total_runs"] * 100) if row["total_runs"] else 0,
                "total_items_updated": row["total_items_updated"] or 0,
                "total_items_failed": row["total_items_failed"] or 0,
                "avg_duration_seconds": row["avg_duration"] or 0,
                "stores_with_failures": [
                    {"store": r["store_key"], "failures": r["consecutive_failures"]} 
                    for r in store_failures
                ]
            }
    
    def _row_to_sync_run(self, row: sqlite3.Row) -> SyncRun:
        return SyncRun(
            id=row["id"],
            started_at=datetime.fromisoformat(row["started_at"]),
            completed_at=datetime.fromisoformat(row["completed_at"]) if row["completed_at"] else None,
            status=row["status"],
            stores_total=row["stores_total"],
            stores_completed=row["stores_completed"],
            items_checked=row["items_checked"],
            items_updated=row["items_updated"],
            items_failed=row["items_failed"],
            duration_seconds=row["duration_seconds"],
            error_message=row["error_message"]
        )
