from __future__ import annotations

from fastapi.testclient import TestClient

from app.microservices.cache_app import create_cache_app
from app.platform.message_queue import FileMessageQueue


def test_cache_service_stores_and_returns_value():
    client = TestClient(create_cache_app("test"))

    response = client.put("/cache/feed:test", json={"value": {"items": [1]}, "ttl_seconds": 60})
    assert response.status_code == 200

    response = client.get("/cache/feed:test")
    assert response.status_code == 200
    assert response.json()["value"] == {"items": [1]}


def test_file_message_queue_publishes_pops_and_acks(tmp_path):
    queue = FileMessageQueue("test", root=tmp_path)
    message = queue.publish("parser.completed", {"preset": "games"})

    assert queue.size() == 1
    popped = queue.pop()
    assert popped == message
    assert queue.size() == 0

    queue.ack(message, {"ok": True})
    assert "parser.completed" in (tmp_path / "test.done.jsonl").read_text(encoding="utf-8")
