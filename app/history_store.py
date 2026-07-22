"""对话历史持久化。

每个对话一个 JSON 文件，文件名由"第一条消息发送时间"决定：

    文件名（磁盘）: M-D_HH-MM-SS_<rand4>.json
    显示标题（UI）: M/D HH:MM

例：7/22/14:05:30 这个时刻创建 → 文件 `7-22_14-05-30_a3f2.json`，标题 `7/22 14:05`。

线程安全：每个对话一个 lock（懒创建），全局锁保护锁字典。
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

LOGGER = logging.getLogger(__name__)

_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_\-]")


@dataclass
class ConversationMeta:
    """对话元数据（列表 API 返回用）。"""

    id: str
    title: str
    created_at: float
    updated_at: float
    message_count: int


class HistoryStore:
    """JSON 文件持久化的对话历史存储。"""

    def __init__(
        self,
        storage_dir: Path,
        max_turns: int,
        filename_template: str = "{month}-{day}_{hour:02d}-{minute:02d}-{second:02d}",
        display_template: str = "{month}/{day} {hour:02d}:{minute:02d}",
        idle_ttl_days: int = 30,
    ):
        self.storage_dir = Path(storage_dir)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.max_turns = max(1, int(max_turns))
        self.filename_template = filename_template
        self.display_template = display_template
        self.idle_ttl_seconds = max(0, int(idle_ttl_days)) * 86400
        self._global_lock = threading.Lock()
        self._session_locks: dict[str, threading.Lock] = {}

    # ---------- filename helpers ----------

    def _format(self, ts: float, template: str) -> str:
        dt = datetime.fromtimestamp(ts)
        return template.format(
            month=dt.month,
            day=dt.day,
            hour=dt.hour,
            minute=dt.minute,
            second=dt.second,
        )

    def _generate_id(self, ts: float) -> str:
        """根据 ts 生成文件名 base（不含后缀）。"""
        base = self._format(ts, self.filename_template)
        # 二次保险：把任何非字母数字 / _- 的字符替换为 _
        base = _SAFE_ID_RE.sub("_", base)
        candidate = base
        for _ in range(8):
            full = self.storage_dir / f"{candidate}.json"
            if not full.exists():
                return candidate
            # 冲突：追加 4 字符随机后缀
            candidate = f"{base}_{secrets.token_hex(2)}"
        return candidate

    def _display_title(self, ts: float) -> str:
        try:
            return self._format(ts, self.display_template)
        except Exception:
            return self._format(ts, self.filename_template)

    # ---------- lock management ----------

    def _lock_for(self, conversation_id: str) -> threading.Lock:
        with self._global_lock:
            lk = self._session_locks.get(conversation_id)
            if lk is None:
                lk = threading.Lock()
                self._session_locks[conversation_id] = lk
            return lk

    # ---------- core CRUD ----------

    def _path(self, conversation_id: str) -> Path:
        safe = _SAFE_ID_RE.sub("", conversation_id)
        if not safe or safe != conversation_id:
            raise ValueError(f"invalid conversation_id: {conversation_id!r}")
        return self.storage_dir / f"{safe}.json"

    def exists(self, conversation_id: str) -> bool:
        try:
            return self._path(conversation_id).exists()
        except ValueError:
            return False

    def get(self, conversation_id: str) -> list[dict]:
        """读取对话历史；不存在/读失败返回空列表。"""
        try:
            path = self._path(conversation_id)
        except ValueError:
            return []
        if not path.exists():
            return []
        try:
            import json
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception as e:
            LOGGER.warning("HistoryStore.get failed for %s: %s", conversation_id, e)
            return []

    def create(self, ts: Optional[float] = None) -> str:
        """懒创建空对话文件。返回新对话 id。

        调用方应在第一条消息进来时调用，确保文件名用"第一条消息的发送时间"。
        """
        ts = ts if ts is not None else time.time()
        conversation_id = self._generate_id(ts)
        path = self._path(conversation_id)
        with self._lock_for(conversation_id):
            import json
            path.write_text("[]", encoding="utf-8")
        LOGGER.info("HistoryStore.create id=%s path=%s", conversation_id, path)
        return conversation_id

    def append(
        self,
        conversation_id: str,
        user_msg: str,
        assistant_msg: str,
        user_ts: Optional[float] = None,
        assistant_ts: Optional[float] = None,
    ) -> list[dict]:
        """追加一对 user/assistant 消息；自动裁剪到 max_turns。返回更新后的完整历史。"""
        user_ts = user_ts if user_ts is not None else time.time()
        assistant_ts = assistant_ts if assistant_ts is not None else time.time()
        try:
            path = self._path(conversation_id)
        except ValueError:
            LOGGER.warning("HistoryStore.append invalid id: %s", conversation_id)
            return []
        with self._lock_for(conversation_id):
            import json
            try:
                history = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
            except Exception:
                history = []
            if not isinstance(history, list):
                history = []
            history.append({"role": "user", "content": user_msg, "ts": user_ts})
            history.append({"role": "assistant", "content": assistant_msg, "ts": assistant_ts})
            # FIFO 裁剪：每个 turn = 2 条消息
            max_messages = self.max_turns * 2
            if len(history) > max_messages:
                history = history[-max_messages:]
            try:
                path.write_text(
                    json.dumps(history, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except Exception as e:
                LOGGER.warning("HistoryStore.append write failed for %s: %s", conversation_id, e)
            return history

    def clear(self, conversation_id: str) -> bool:
        try:
            path = self._path(conversation_id)
        except ValueError:
            return False
        with self._lock_for(conversation_id):
            try:
                if path.exists():
                    path.unlink()
                    return True
            except Exception as e:
                LOGGER.warning("HistoryStore.clear failed for %s: %s", conversation_id, e)
        return False

    def list_all(self) -> list[ConversationMeta]:
        """列所有对话，按 updated_at desc 排序。"""
        out: list[ConversationMeta] = []
        if not self.storage_dir.exists():
            return out
        for path in self.storage_dir.glob("*.json"):
            conversation_id = path.stem
            try:
                stat = path.stat()
                mtime = stat.st_mtime
                import json
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    data = []
                if not isinstance(data, list):
                    data = []
                count = len(data)
                # created_at: 第一条消息的 ts，若无消息则用文件 ctime
                if data and isinstance(data[0], dict) and "ts" in data[0]:
                    created_at = float(data[0]["ts"])
                else:
                    created_at = stat.st_ctime
                title = self._display_title(created_at)
                out.append(
                    ConversationMeta(
                        id=conversation_id,
                        title=title,
                        created_at=created_at,
                        updated_at=mtime,
                        message_count=count,
                    )
                )
            except Exception as e:
                LOGGER.warning("HistoryStore.list_all skip %s: %s", path.name, e)
        out.sort(key=lambda m: m.updated_at, reverse=True)
        return out

    def cleanup_idle(self) -> int:
        """删除超过 idle_ttl_days 未访问的文件。返回清理数量。"""
        if self.idle_ttl_seconds <= 0:
            return 0
        now = time.time()
        removed = 0
        if not self.storage_dir.exists():
            return 0
        for path in self.storage_dir.glob("*.json"):
            try:
                age = now - path.stat().st_mtime
                if age > self.idle_ttl_seconds:
                    cid = path.stem
                    if self.clear(cid):
                        removed += 1
                        LOGGER.info("HistoryStore.cleanup removed %s (age=%.1fd)", cid, age / 86400)
            except Exception as e:
                LOGGER.warning("HistoryStore.cleanup_idle skip %s: %s", path.name, e)
        return removed