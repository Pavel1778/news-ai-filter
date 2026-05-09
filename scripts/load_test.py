from __future__ import annotations

import argparse
import asyncio
import random
import statistics
import time
from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class Sample:
    ok: bool
    status_code: int | None
    elapsed_ms: float
    error: str | None = None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Small PixelNews HTTP load test.")
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="Base URL, for example http://127.0.0.1:8000")
    parser.add_argument("--requests", type=int, default=200, help="Total request count")
    parser.add_argument("--concurrency", type=int, default=20, help="Concurrent workers")
    parser.add_argument("--timeout", type=float, default=10.0, help="Per-request timeout seconds")
    return parser.parse_args()


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(int(round((len(ordered) - 1) * p)), len(ordered) - 1)
    return ordered[index]


def endpoint_pool() -> list[tuple[str, dict[str, str]]]:
    return [
        ("/health", {}),
        ("/auth/captcha", {}),
        ("/articles", {"period": "last_24h", "limit": "30", "summary_size": "short"}),
        ("/articles", {"period": "today", "limit": "60", "summary_size": "short"}),
        ("/articles", {"period": "last_24h", "feed_mode": "important", "limit": "30", "summary_size": "short"}),
        ("/articles/search", {"q": "новости дня", "period": "today", "limit": "60", "summary_size": "short"}),
        ("/articles/search", {"q": "технологии", "period": "last_24h", "limit": "30", "summary_size": "short"}),
    ]


async def run_request(client: httpx.AsyncClient, base_url: str) -> Sample:
    path, params = random.choice(endpoint_pool())
    started = time.perf_counter()
    try:
        response = await client.get(base_url.rstrip("/") + path, params=params)
        elapsed_ms = (time.perf_counter() - started) * 1000
        return Sample(ok=response.status_code < 500, status_code=response.status_code, elapsed_ms=elapsed_ms)
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000
        return Sample(ok=False, status_code=None, elapsed_ms=elapsed_ms, error=exc.__class__.__name__)


async def main_async() -> None:
    args = parse_args()
    total = max(args.requests, 1)
    concurrency = max(min(args.concurrency, total), 1)
    queue: asyncio.Queue[int] = asyncio.Queue()
    for index in range(total):
        queue.put_nowait(index)

    samples: list[Sample] = []
    started = time.perf_counter()
    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(timeout=args.timeout, limits=limits, trust_env=False) as client:
        async def worker() -> None:
            while True:
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                samples.append(await run_request(client, args.url))
                queue.task_done()

        await asyncio.gather(*(worker() for _ in range(concurrency)))

    duration = max(time.perf_counter() - started, 0.001)
    latencies = [sample.elapsed_ms for sample in samples]
    ok = sum(1 for sample in samples if sample.ok)
    failed = len(samples) - ok
    status_counts: dict[str, int] = {}
    for sample in samples:
        key = str(sample.status_code or sample.error or "unknown")
        status_counts[key] = status_counts.get(key, 0) + 1

    print(f"base_url={args.url}")
    print(f"requests={len(samples)} concurrency={concurrency} duration={duration:.2f}s rps={len(samples) / duration:.2f}")
    print(f"ok={ok} failed={failed} statuses={status_counts}")
    print(
        "latency_ms "
        f"avg={statistics.mean(latencies):.1f} "
        f"p50={percentile(latencies, 0.50):.1f} "
        f"p95={percentile(latencies, 0.95):.1f} "
        f"p99={percentile(latencies, 0.99):.1f} "
        f"max={max(latencies):.1f}"
    )


def main() -> None:
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
