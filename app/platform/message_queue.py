from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config import get_settings


@dataclass(frozen=True)
class QueueMessage:
    id: str
    type: str
    payload: dict[str, Any]
    created_at: str


class FileMessageQueue:
    def __init__(self, name: str, root: Path | None = None) -> None:
        self.name = name
        self.root = root or get_settings().queue_dir
        self.root.mkdir(parents=True, exist_ok=True)
        self.pending_path = self.root / f"{name}.jsonl"
        self.done_path = self.root / f"{name}.done.jsonl"

    def publish(self, message_type: str, payload: dict[str, Any]) -> QueueMessage:
        message = QueueMessage(
            id=str(uuid.uuid4()),
            type=message_type,
            payload=payload,
            created_at=datetime.now(tz=UTC).isoformat(),
        )
        with self.pending_path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(message.__dict__, ensure_ascii=False) + "\n")
        return message

    def pop(self) -> QueueMessage | None:
        if not self.pending_path.exists():
            return None
        lines = [line for line in self.pending_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if not lines:
            return None
        first, rest = lines[0], lines[1:]
        self.pending_path.write_text("\n".join(rest) + ("\n" if rest else ""), encoding="utf-8")
        data = json.loads(first)
        return QueueMessage(**data)

    def ack(self, message: QueueMessage, result: dict[str, Any] | None = None) -> None:
        record = {**message.__dict__, "acked_at": datetime.now(tz=UTC).isoformat(), "result": result or {}}
        with self.done_path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")

    def size(self) -> int:
        if not self.pending_path.exists():
            return 0
        return sum(1 for line in self.pending_path.read_text(encoding="utf-8").splitlines() if line.strip())


class RedisMessageQueue:
    def __init__(self, name: str) -> None:
        self.name = name
        self.pending_key = f"pixelnews:queue:{name}:pending"
        self.done_key = f"pixelnews:queue:{name}:done"
        import redis

        settings = get_settings()
        self.client = redis.Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=0.25,
            socket_timeout=0.75,
        )
        self.client.ping()

    def publish(self, message_type: str, payload: dict[str, Any]) -> QueueMessage:
        message = QueueMessage(
            id=str(uuid.uuid4()),
            type=message_type,
            payload=payload,
            created_at=datetime.now(tz=UTC).isoformat(),
        )
        self.client.rpush(self.pending_key, json.dumps(message.__dict__, ensure_ascii=False))
        return message

    def pop(self) -> QueueMessage | None:
        raw = self.client.lpop(self.pending_key)
        if not raw:
            return None
        data = json.loads(raw)
        return QueueMessage(**data)

    def ack(self, message: QueueMessage, result: dict[str, Any] | None = None) -> None:
        record = {**message.__dict__, "acked_at": datetime.now(tz=UTC).isoformat(), "result": result or {}}
        self.client.rpush(self.done_key, json.dumps(record, ensure_ascii=False))
        self.client.ltrim(self.done_key, -1000, -1)

    def size(self) -> int:
        return int(self.client.llen(self.pending_key))


def fanout_queue() -> FileMessageQueue | RedisMessageQueue:
    settings = get_settings()
    if settings.cache_services_enabled:
        try:
            return RedisMessageQueue("fanout")
        except Exception:
            pass
    return FileMessageQueue("fanout")
