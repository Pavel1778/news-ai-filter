# PixelNews Service Mode

This mode splits the local MVP into separate runtime processes:

- `gateway` on `:8000`: HTTP load balancer and reverse proxy.
- `backend-a` on `:8001`: FastAPI application replica.
- `backend-b` on `:8002`: second FastAPI application replica.
- `feed-cache` on `:8011`: feed response cache server.
- `user-cache` on `:8012`: user profile/preferences cache server.
- `fanout` on `:8013`: fanout job API backed by the file queue.
- `data/queues/fanout.jsonl`: local durable message queue fallback.

Local Windows start:

```powershell
.\scripts\start_service_mode.ps1
```

Docker start:

```powershell
docker compose -f docker-compose.microservices.yml up --build
```

Important behavior:

- The browser still opens `http://127.0.0.1:8000/`.
- Gateway forwards requests to backend replicas round-robin.
- `CACHE_SERVICES_ENABLED=true` makes the backend read/write feed and user cache services.
- `POST /parser/run` publishes a `parser.completed` fanout job after ingestion.
- `POST /fanout/run-once` processes one queued fanout job and warms preset feed cache.

This is a practical local service architecture, not a cloud production cluster yet. For production, replace the file queue with Redis Streams, RabbitMQ, Kafka, or a managed queue and add health-based load balancing.
