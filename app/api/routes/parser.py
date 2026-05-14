from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import db_session
from app.config import get_settings
from app.ingestion.loader import IngestionLoader
from app.ingestion.periods import SUPPORTED_PERIODS, resolve_parse_period
from app.models.parser import ParserError, ParserRun
from app.platform.fanout_client import enqueue_fanout_job
from app.processing.background_worker import BackgroundArticleProcessor  # Backward-compatible test patch target.


router = APIRouter(prefix="/parser", tags=["parser"])
admin_router = APIRouter(prefix="/admin/parser", tags=["admin-parser"])
_last_parser_run: float = 0
PARSER_LOCK_TTL_SECONDS = 45 * 60


class ParserRunRequest(BaseModel):
    period: str = Field(default="today")
    date_from: datetime | None = None
    date_to: datetime | None = None
    source_ids: list[int] | None = None
    preset: str | None = Field(default=None, max_length=64)
    query: str | None = Field(default=None, max_length=300)
    instruction: str | None = Field(default=None, max_length=500)
    limit: int | None = Field(default=None, ge=1, le=100)


@router.post("/run")
@admin_router.post("/run")
async def run_parser(payload: ParserRunRequest | None = None, db: Session = Depends(db_session)) -> dict:
    global _last_parser_run
    settings = get_settings()
    _expire_stale_parser_runs(db, settings)
    now = monotonic()
    if now - _last_parser_run < settings.parser_run_min_interval_seconds:
        raise HTTPException(status_code=429, detail="Parser run is rate limited")
    _last_parser_run = now

    payload = payload or ParserRunRequest()
    if payload.period not in SUPPORTED_PERIODS:
        raise HTTPException(status_code=422, detail=f"Unsupported period: {payload.period}")
    try:
        period = resolve_parse_period(payload.period, payload.date_from, payload.date_to)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    lock_path = _parser_lock_path(settings)
    lock_acquired = _acquire_parser_lock(lock_path, ttl_seconds=settings.parser_run_timeout_seconds + 60)
    if not lock_acquired:
        raise HTTPException(status_code=429, detail="Parser is already running")

    parser_run = ParserRun(
        period=period.name,
        date_from=period.date_from,
        date_to=period.date_to,
        status="running",
        logs_json="[]",
    )
    db.add(parser_run)
    db.commit()
    db.refresh(parser_run)

    try:
        ingest_limit = payload.limit or (60 if period.name in {"today", "last_24h"} else None)
        result = await asyncio.wait_for(
            IngestionLoader(db).run_period(
                period=period,
                source_ids=payload.source_ids,
                query=payload.query or payload.instruction,
                preset=payload.preset,
                limit=ingest_limit,
            ),
            timeout=settings.parser_run_timeout_seconds,
        )
        _store_parser_errors(db, parser_run.id, result.get("errors", []))
        parser_run.status = "failed" if result.get("errors_count", 0) and not result.get("articles_created", 0) else "success"
        parser_run.finished_at = datetime.now(tz=UTC)
        parser_run.sources_processed = result["sources_processed"]
        parser_run.articles_found = result["articles_found"]
        parser_run.articles_created = result["articles_created"]
        parser_run.articles_skipped_duplicates = result["articles_skipped_duplicates"]
        parser_run.articles_rejected = result["articles_rejected"]
        parser_run.errors_count = result["errors_count"]
        parser_run.logs_json = json.dumps(result.get("errors", []), ensure_ascii=False)
        db.add(parser_run)
        db.commit()
        processing = {
            "deferred": True,
            "worker": "article-worker",
            "queued": parser_run.articles_created,
        }
        fanout_job_id = enqueue_fanout_job(
            "parser.completed",
            {
                "parser_run_id": parser_run.id,
                "period": period.name,
                "preset": payload.preset,
                "presets": [payload.preset] if payload.preset else None,
                "articles_created": parser_run.articles_created,
                "backend_url": settings.backend_url,
            },
        )
        return {
            "parser_run_id": parser_run.id,
            "fanout_job_id": fanout_job_id,
            "period": period.name,
            "date_from": period.date_from.isoformat(),
            "date_to": period.date_to.isoformat(),
            "sources_processed": parser_run.sources_processed,
            "articles_found": parser_run.articles_found,
            "articles_created": parser_run.articles_created,
            "articles_skipped_duplicates": parser_run.articles_skipped_duplicates,
            "articles_rejected": parser_run.articles_rejected,
            "errors_count": parser_run.errors_count,
            "processing": processing,
        }
    except Exception:
        db.rollback()
        failed_run = db.scalar(select(ParserRun).where(ParserRun.id == parser_run.id))
        if failed_run:
            failed_run.status = "failed"
            failed_run.finished_at = datetime.now(tz=UTC)
            db.add(failed_run)
            db.commit()
        raise
    finally:
        _release_parser_lock(lock_path)


@router.get("/runs")
def list_parser_runs(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(db_session),
) -> dict:
    runs = db.scalars(
        select(ParserRun)
        .order_by(ParserRun.started_at.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    return {
        "items": [
            {
                "id": item.id,
                "started_at": item.started_at,
                "finished_at": item.finished_at,
                "period": item.period,
                "date_from": item.date_from,
                "date_to": item.date_to,
                "status": item.status,
                "sources_processed": item.sources_processed,
                "articles_found": item.articles_found,
                "articles_created": item.articles_created,
                "articles_skipped_duplicates": item.articles_skipped_duplicates,
                "articles_rejected": item.articles_rejected,
                "errors_count": item.errors_count,
            }
            for item in runs
        ],
        "limit": limit,
        "offset": offset,
    }


@router.get("/errors")
def list_parser_errors(
    parser_run_id: int | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(db_session),
) -> dict:
    query = select(ParserError).order_by(ParserError.created_at.desc())
    if parser_run_id:
        query = query.where(ParserError.parser_run_id == parser_run_id)
    items = db.scalars(query.offset(offset).limit(limit)).all()
    return {
        "items": [
            {
                "id": item.id,
                "parser_run_id": item.parser_run_id,
                "source_id": item.source_id,
                "url": item.url,
                "error_type": item.error_type,
                "error_message": item.error_message,
                "created_at": item.created_at,
            }
            for item in items
        ],
        "limit": limit,
        "offset": offset,
    }


def _store_parser_errors(db: Session, parser_run_id: int, errors: list[dict]) -> None:
    for error in errors:
        db.add(
            ParserError(
                parser_run_id=parser_run_id,
                source_id=error.get("source_id"),
                url=error.get("url"),
                error_type=str(error.get("error_type") or "ParserError")[:128],
                error_message=str(error.get("error") or error.get("error_message") or error),
            )
        )


def _parser_lock_path(settings) -> Path:
    path = settings.queue_dir / "parser-run.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _acquire_parser_lock(path: Path, ttl_seconds: int = PARSER_LOCK_TTL_SECONDS) -> bool:
    now = datetime.now(tz=UTC).timestamp()
    if path.exists():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            lock_pid = int(payload.get("pid") or 0)
            lock_age = now - float(payload.get("created_at", 0))
            if lock_age < ttl_seconds and (not lock_pid or _pid_is_running(lock_pid)):
                return False
        except Exception:
            pass
        try:
            path.unlink()
        except OSError:
            return False
    try:
        handle = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(handle, "w", encoding="utf-8") as file:
        json.dump({"pid": os.getpid(), "created_at": now}, file)
    return True


def _release_parser_lock(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _pid_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _expire_stale_parser_runs(db: Session, settings) -> None:
    cutoff_seconds = settings.parser_run_timeout_seconds + 60
    cutoff = datetime.now(tz=UTC).timestamp() - cutoff_seconds
    stale_runs = db.scalars(
        select(ParserRun).where(ParserRun.status == "running").where(ParserRun.finished_at.is_(None))
    ).all()
    changed = False
    for run in stale_runs:
        started = run.started_at
        if started is None:
            continue
        if started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        if started.timestamp() <= cutoff:
            run.status = "failed"
            run.finished_at = datetime.now(tz=UTC)
            run.logs_json = json.dumps([{"error": "Parser run expired after timeout"}], ensure_ascii=False)
            db.add(run)
            changed = True
    if changed:
        db.commit()
