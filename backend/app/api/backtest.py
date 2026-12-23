"""
Backtesting API: strategy registry, on-demand backtests with approval
checklist and optional Monte Carlo, and walk-forward validation.
All routes require a valid JWT bearer token. This is the data surface the
Phase 6 dashboard renders (equity curve, drawdown, metrics, trade log).

The request models and execution pipeline live in backtest/service.py (a
delivery-neutral application service) so the Celery job path
(app/tasks/backtest_tasks.py) can run a backtest without importing this
HTTP adapter module.
"""
import logging
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException

from app.core.auth import get_current_user
from backtest.service import (
    RunRequest,
    WalkForwardRequest,
    validate_run_request,
    validate_walk_forward_request,
)
from backtest.strategies import available_strategies

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/backtest", tags=["backtest"])


@router.get("/strategies")
def list_strategies(_user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """List the pre-built strategy templates with categories and parameters."""
    strategies = available_strategies()
    return {
        "count": len(strategies),
        "strategies": [
            {"name": name, "category": meta["category"],
             "description": meta["description"], "params": meta["params"]}
            for name, meta in strategies.items()
        ],
    }


MAX_ACTIVE_JOBS_PER_USER = 3

# Prune finished/expired/malformed members, then admit if under the cap — one
# atomic step so concurrent submits can't both see free capacity.
# KEYS[1]=owner set, ARGV: job id, cap, ttl, job-key prefix (JOB_KEY minus "{job_id}").
_ADMIT_LUA = """
for _, jid in ipairs(redis.call('SMEMBERS', KEYS[1])) do
    local raw = redis.call('GET', ARGV[4] .. jid)
    local active = false
    if raw then
        local ok, doc = pcall(cjson.decode, raw)
        if ok and type(doc) == 'table' and (doc['status'] == 'queued' or doc['status'] == 'running') then
            active = true
        end
    end
    if not active then redis.call('SREM', KEYS[1], jid) end
end
if redis.call('SCARD', KEYS[1]) >= tonumber(ARGV[2]) then return 0 end
redis.call('SADD', KEYS[1], ARGV[1])
redis.call('EXPIRE', KEYS[1], ARGV[3])
return 1
"""


def _admit_job(owner: str | None, job_id: str) -> None:
    """Per-user admission: at most MAX_ACTIVE_JOBS_PER_USER queued/running jobs."""
    from app.core.redis_client import redis_client
    from app.tasks.backtest_tasks import JOB_KEY, JOB_TTL
    admitted = redis_client.eval(
        _ADMIT_LUA, 1, f"backtest:active:{owner}",
        job_id, MAX_ACTIVE_JOBS_PER_USER, JOB_TTL, JOB_KEY.format(job_id=""))
    if not admitted:
        raise HTTPException(status_code=429,
                            detail=f"Too many active backtest jobs (max {MAX_ACTIVE_JOBS_PER_USER}); wait for one to finish")


def _enqueue_or_fail(job_id: str, payload: dict) -> None:
    """Dispatch the Celery job; if the broker rejects it, drop the 'queued'
    state so the poller doesn't see a job that will never run."""
    from app.core.redis_client import redis_client
    from app.tasks.backtest_tasks import JOB_KEY, run_backtest_job
    try:
        run_backtest_job.delay(payload, job_id)
    except Exception:
        logger.exception("Failed to enqueue backtest job %s", job_id)
        redis_client.delete(JOB_KEY.format(job_id=job_id))
        raise HTTPException(status_code=503, detail="Backtest queue unavailable; try again shortly") from None


@router.post("/run", status_code=202)
def run(req: RunRequest, _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """
    Run a backtest and return metrics, approval checklist, equity/drawdown
    curves, and the trade log. POST /backtest/run
    {"strategy": "ema_crossover", "symbols": ["AAPL"], "start": "2024-01-01", "end": "2025-01-01"}

    Backtests are always queued so simulation CPU cannot occupy an API worker.
    This compatibility route has the same response as POST /backtest/jobs.
    """
    return submit_job(req, _user)


@router.post("/jobs", status_code=202)
def submit_job(req: RunRequest,
               _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """Enqueue the same backtest as a Celery job (audit roadmap P2-15).
    Returns {"job_id"} to poll at GET /backtest/jobs/{job_id}."""
    import json
    import uuid

    from app.core.redis_client import redis_client
    from app.tasks.backtest_tasks import JOB_KEY, JOB_TTL

    validate_run_request(req)
    job_id = uuid.uuid4().hex
    _admit_job(_user, job_id)
    redis_client.setex(JOB_KEY.format(job_id=job_id), JOB_TTL,
                       json.dumps({"status": "queued", "owner": _user}))
    _enqueue_or_fail(job_id, {"owner": _user, **req.model_dump(mode="json")})
    return {"job_id": job_id, "status": "queued"}


@router.get("/jobs/{job_id}")
def job_status(job_id: str,
               _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """Job state: queued / running / done (includes the result) / error.
    404s on another user's job id exactly like an unknown one — existence
    isn't revealed to a non-owner (audit 2026-09-25 M-12)."""
    import json

    from app.core.redis_client import redis_client
    from app.tasks.backtest_tasks import JOB_KEY

    raw = redis_client.get(JOB_KEY.format(job_id=job_id))
    if raw is None:
        raise HTTPException(status_code=404, detail="Unknown or expired job id")
    doc = json.loads(raw)
    if doc.get("owner") != _user:
        raise HTTPException(status_code=404, detail="Unknown or expired job id")
    return {"job_id": job_id, **doc}


@router.post("/walk-forward", status_code=202)
def walk_forward_endpoint(req: WalkForwardRequest,
                          _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """
    Walk-forward validation: optimize on rolling train windows (when a
    param_space is given) and evaluate out-of-sample on the test windows.
    """
    validate_walk_forward_request(req)

    import json
    import uuid

    from app.core.redis_client import redis_client
    from app.tasks.backtest_tasks import JOB_KEY, JOB_TTL
    job_id = uuid.uuid4().hex
    _admit_job(_user, job_id)
    redis_client.setex(JOB_KEY.format(job_id=job_id), JOB_TTL,
                       json.dumps({"status": "queued", "owner": _user}))
    _enqueue_or_fail(job_id, {"kind": "walk_forward", "owner": _user, **req.model_dump(mode="json")})
    return {"job_id": job_id, "status": "queued"}
