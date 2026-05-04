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


def fanout_queue() -> FileMessageQueue:
    return FileMessageQueue("fanout")
