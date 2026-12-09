"""审计执行轨迹持久化（SQLite，标准库实现）。

合规场景要求任务执行可追溯：谁在什么时间执行了什么任务、耗时多久、
成功还是失败、产出摘要是什么。本模块以单文件 SQLite 落盘这些事件，
与内存中的任务状态解耦；不传 trail 时编排器行为完全不变。

用法::

    from bank_audit_agents.utils.audit_trail import AuditTrail

    trail = AuditTrail("./data/audit_trail.db")
    orch = AgentOrchestrator(trail=trail)
    # ... 运行任务 ...
    for event in trail.query(task_id="..."):
        print(event["timestamp"], event["status"])
"""

import json
import sqlite3
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class TrailEvent:
    """一条审计轨迹事件"""

    task_id: str
    agent_id: str
    status: str
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    duration_seconds: float = 0.0
    findings_count: int = 0
    error: str = ""
    summary: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class AuditTrail:
    """SQLite 审计轨迹（线程安全，FIFO 无关，按时间追加）。"""

    def __init__(self, db_path: str):
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        parent = Path(self.db_path).parent
        if str(parent):
            parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_trail (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                agent_id TEXT,
                status TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                duration_seconds REAL DEFAULT 0,
                findings_count INTEGER DEFAULT 0,
                error TEXT DEFAULT '',
                summary TEXT DEFAULT '{}'
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_trail_task ON audit_trail(task_id)")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.commit()

    def record(
        self,
        task_id: str,
        agent_id: str,
        status: str,
        duration_seconds: float = 0.0,
        findings_count: int = 0,
        error: str = "",
        summary: Optional[Dict[str, Any]] = None,
    ) -> TrailEvent:
        """记录一条事件并落盘。"""
        event = TrailEvent(
            task_id=task_id,
            agent_id=agent_id,
            status=status,
            duration_seconds=duration_seconds,
            findings_count=findings_count,
            error=error,
            summary=summary or {},
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_trail
                    (task_id, agent_id, status, timestamp, duration_seconds, findings_count, error, summary)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.task_id,
                    event.agent_id,
                    event.status,
                    event.timestamp,
                    event.duration_seconds,
                    event.findings_count,
                    event.error,
                    json.dumps(event.summary, ensure_ascii=False),
                ),
            )
        return event

    def query(
        self,
        task_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """按条件查询事件（按时间倒序，最新在前）。"""
        sql = "SELECT task_id, agent_id, status, timestamp, duration_seconds, findings_count, error, summary FROM audit_trail WHERE 1=1"
        params: List[Any] = []
        if task_id:
            sql += " AND task_id = ?"
            params.append(task_id)
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        results = []
        for row in rows:
            item = dict(
                zip(
                    (
                        "task_id",
                        "agent_id",
                        "status",
                        "timestamp",
                        "duration_seconds",
                        "findings_count",
                        "error",
                        "summary",
                    ),
                    row,
                    strict=True,
                )
            )
            item["summary"] = json.loads(item["summary"] or "{}")
            results.append(item)
        return results

    def count(self) -> int:
        """事件总数"""
        with self._lock, self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM audit_trail").fetchone()[0])
