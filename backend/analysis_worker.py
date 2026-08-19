"""
Async analysis pipeline.

Flow per response:
  1. If hybrid mode is enabled and a local model exists, try local first.
     If local confidence >= threshold, use it and STOP (no cloud call,
     no cost, works even if offline).
  2. Otherwise call the configured cloud provider.
  3. Persist result to `analysis` (status: complete/failed) and log a
     row to `training_examples` (cloud results only — that's the label
     source for future local training).

Runs on a background asyncio task queue so form submission never blocks
on network latency to a third-party API.
"""
import json
import random
import asyncio
import logging
import datetime as dt
from sqlalchemy.orm import Session

import models
import local_model
from ai_adapters import get_provider, AIProviderError
from database import SessionLocal
import settings_service

logger = logging.getLogger("analysis_worker")

_queue: asyncio.Queue = asyncio.Queue()
_MAX_RETRIES = 3
_RETRY_BACKOFF_SECONDS = [2, 5, 15]


async def enqueue(response_id: str):
    await _queue.put(response_id)


def _normalize_label(sentiment: str) -> str:
    s = (sentiment or "").strip().lower()
    return s if s in ("positive", "neutral", "negative") else "neutral"


async def _run_cloud_analysis(db: Session, response: "models.Response") -> dict:
    cfg = settings_service.get_ai_config(db)
    if not cfg or not cfg.get("api_key"):
        raise AIProviderError("No AI provider configured. Add an API key in Settings.")

    provider = get_provider(
        provider_key=cfg["provider"],
        api_key=cfg["api_key"],
        model=cfg["model"],
        base_url=cfg.get("base_url"),
    )

    last_err = None
    for attempt in range(_MAX_RETRIES):
        try:
            result = await provider.analyze(response.response_text or "")
            result["_provider"] = cfg["provider"]
            result["_model"] = cfg["model"]
            return result
        except AIProviderError as e:
            last_err = e
            if attempt < _MAX_RETRIES - 1:
                base_delay = e.retry_after if e.retry_after is not None else _RETRY_BACKOFF_SECONDS[attempt]
                await asyncio.sleep(base_delay + random.uniform(0, base_delay * 0.25))
    raise last_err


async def _process_one(response_id: str):
    db = SessionLocal()
    try:
        response = db.get(models.Response, response_id)
        if not response:
            return

        analysis = db.get(models.Analysis, response_id)
        if not analysis:
            analysis = models.Analysis(response_id=response_id, status="pending")
            db.add(analysis)
            db.commit()

        result = None
        source = "cloud"

        # 1. Try local model first if hybrid mode is on.
        meta = db.get(models.LocalModelMeta, 1)
        if meta and meta.hybrid_enabled and local_model.is_trained():
            try:
                local_result = local_model.predict(response.response_text or "")
                if local_result["confidence"] >= (meta.confidence_threshold or 0.65):
                    result = local_result
                    source = "local"
            except local_model.LocalModelNotReady:
                pass

        # 2. Fall back to cloud.
        if result is None:
            cloud_result = await _run_cloud_analysis(db, response)
            result = cloud_result
            source = "cloud"

        analysis.sentiment = result.get("sentiment")
        analysis.sentiment_score = result.get("sentiment_score")
        analysis.emotion = result.get("emotion")
        analysis.topics = json.dumps(result.get("topics", []))
        analysis.confidence = result.get("confidence")
        analysis.status = "complete"
        analysis.source = source
        analysis.provider = result.get("_provider")
        analysis.model = result.get("_model")
        analysis.error = None
        analysis.updated_at = dt.datetime.now(dt.UTC)

        # Log cloud results as training data for the future local model.
        # Upsert by response_id so re-analysis (via /reanalyze) updates the
        # existing example instead of piling up duplicate/conflicting labels.
        if source == "cloud":
            example = db.query(models.TrainingExample).filter(
                models.TrainingExample.response_id == response_id
            ).first()
            if not example:
                example = models.TrainingExample(response_id=response_id)
                db.add(example)
            example.response_text = response.response_text or ""
            example.provider = result.get("_provider")
            example.model = result.get("_model")
            example.provider_output_json = json.dumps(result)
            example.sentiment_label = _normalize_label(result.get("sentiment"))

        db.commit()

    except Exception as e:
        logger.exception("Analysis failed for response %s", response_id)
        analysis = db.get(models.Analysis, response_id)
        if analysis:
            analysis.status = "failed"
            analysis.error = str(e)[:500]
            db.commit()
    finally:
        db.close()


async def worker_loop():
    while True:
        response_id = await _queue.get()
        try:
            await _process_one(response_id)
        finally:
            _queue.task_done()


async def _requeue_pending():
    """Re-enqueue analyses left at status='pending' by a previous process
    exit — the queue itself is in-memory only, so these would otherwise
    be stuck forever."""
    db = SessionLocal()
    try:
        pending_ids = [
            a.response_id for a in
            db.query(models.Analysis).filter(models.Analysis.status == "pending").all()
        ]
    finally:
        db.close()
    for response_id in pending_ids:
        await enqueue(response_id)


def start_background_worker(app):
    @app.on_event("startup")
    async def _start():
        asyncio.create_task(worker_loop())
        await _requeue_pending()


async def reanalyze(response_id: str):
    """Manual re-analysis trigger (provider switch, retry failed, refresh)."""
    db = SessionLocal()
    try:
        analysis = db.get(models.Analysis, response_id)
        if analysis:
            analysis.status = "pending"
            db.commit()
    finally:
        db.close()
    await enqueue(response_id)
