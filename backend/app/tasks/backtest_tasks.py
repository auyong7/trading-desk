"""
Backtests as Celery jobs (audit roadmap P2-15): long multi-symbol runs move
off the request path. Job state lives in Redis under backtest:job:{id} —
queued → running → done (with the full /backtest/run response) or error.
Runs through backtest/service.py, the same delivery-neutral pipeline
app/api/backtest.py enqueues from — this module never imports the HTTP
adapter layer (audit 2026-09-25 §1.3).
"""
import json
import logging

from fastapi import HTTPException

from app.worker import celery_app

logger = logging.getLogger(__name__)

JOB_KEY = "backtest:job:{job_id}"
JOB_TTL = 24 * 3600


def _set_state(job_id: str, doc: dict) -> None:
    from app.core.redis_client import redis_client
    redis_client.setex(JOB_KEY.format(job_id=job_id), JOB_TTL,
                       json.dumps(doc, default=str))


@celery_app.task(name="app.tasks.backtest_tasks.run_backtest_job",
                 soft_time_limit=1500, time_limit=1800)
def run_backtest_job(payload: dict, job_id: str) -> None:
    # owner rides in the payload (not just the initial queued state written
    # by the submitting request) so every state transition below can carry
    # it forward — job_status uses it to 404 a non-owner's lookup exactly
    # like an unknown job id (audit 2026-09-25 M-12).
    owner = payload.pop("owner", None)
    # State goes to "running" before anything that can fail (imports included),
    # so a crash always lands in an except branch and the job never reads
    # "queued" forever from the polling API.
    _set_state(job_id, {"status": "running", "owner": owner})
    try:
        from backtest.service import (
            RunRequest,
            WalkForwardRequest,
            execute_run,
            execute_walk_forward,
        )
        if payload.pop("kind", None) == "walk_forward":
            result = execute_walk_forward(WalkForwardRequest.model_validate(payload))
        else:
            result = execute_run(RunRequest.model_validate(payload))
        _set_state(job_id, {"status": "done", "result": result, "owner": owner})
        logger.info("Backtest job %s complete (%s)", job_id, payload.get("strategy"))
    except HTTPException as exc:
        _set_state(job_id, {"status": "error", "detail": exc.detail, "owner": owner})
    except Exception as exc:
        logger.exception("Backtest job %s failed", job_id)
        _set_state(job_id, {"status": "error", "detail": str(exc), "owner": owner})
        raise
