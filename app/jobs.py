"""Async scrape jobs: submit now, collect the result later.

`POST /scrape/async` and `POST /scrape/batch/async` return a job id at once (202) and run the
scrape in the background; the client polls `GET /jobs/{id}` or names a `webhook_url` that gets
the finished job POSTed to it. This keeps long browser solves and big batches from running
into a client's (or a reverse proxy's) HTTP timeout.

- A job's state lives in this process; with REDIS_URL it is also written to Redis
  (`solverr:job:<id>`, ASYNC_JOB_TTL_SECONDS), so any replica can answer GET /jobs/{id}.
  Cancelling works only on the replica running the job.
- At most MAX_ASYNC_JOBS jobs are queued or running per process; more get a 429.
- Finished jobs are kept for ASYNC_JOB_TTL_SECONDS.
- Webhooks are SSRF-checked when the job is submitted, then sent through Solverr's egress proxy,
  which checks the resolved address again (so DNS rebinding can't turn them inward). Redirects are
  not followed. With ASYNC_JOB_WEBHOOK_SECRET set, each delivery carries
  `X-Solverr-Signature: sha256=<HMAC-SHA256 of the body>`.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import re
import time
import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional

import httpx
from pydantic import BaseModel

from app.config import settings
from app.egress_proxy import egress_proxy
from app.logging_config import get_request_id
from app.security import SSRFBlockedError, check_target_url_async

logger = logging.getLogger("solverr.jobs")

REDIS_KEY_PREFIX = "solverr:job:"
REDIS_RECONNECT_INTERVAL_SECONDS = 30.0
_ID_RE = re.compile(r"^[0-9a-f]{32}$")

QUEUED, RUNNING, SUCCEEDED, FAILED, CANCELLED = "queued", "running", "succeeded", "failed", "cancelled"
ACTIVE_STATES = {QUEUED, RUNNING}


class TooManyJobsError(Exception):
    """MAX_ASYNC_JOBS jobs are already queued or running in this process."""


class JobError(Exception):
    """A job failure whose message is safe to show the client, with the HTTP status the
    synchronous endpoint would have answered."""

    def __init__(self, message: str, status_code: int = 500):
        super().__init__(message)
        self.status_code = status_code


class Job:
    def __init__(self, kind: str, url: Optional[str], webhook_url: Optional[str]):
        self.id = uuid.uuid4().hex
        self.kind = kind
        self.url = url
        self.webhook_url = webhook_url
        self.status = QUEUED
        self.created_at = time.time()
        self.started_at: Optional[float] = None
        self.finished_at: Optional[float] = None
        self.result: Optional[Dict[str, Any]] = None
        self.error: Optional[Dict[str, Any]] = None
        self.webhook: Optional[Dict[str, Any]] = None
        self.task: Optional[asyncio.Task] = None

    def to_dict(self, include_result: bool = True) -> Dict[str, Any]:
        data = {
            "job_id": self.id,
            "kind": self.kind,
            "status": self.status,
            "url": self.url,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": round((self.finished_at - self.started_at) * 1000, 2)
            if self.finished_at and self.started_at else None,
            "error": self.error,
            "webhook": self.webhook,
        }
        if include_result:
            data["result"] = self.result
        return data


class JobManager:
    def __init__(self, redis_url: Optional[str] = None):
        self._jobs: Dict[str, Job] = {}
        self.redis_url = redis_url if redis_url is not None else settings.REDIS_URL
        self.redis_client = None
        self._redis_last_attempt = 0.0

    # --- Redis (optional, same reconnect-on-cooldown pattern as the cookie cache) ---

    def _redis(self):
        if self.redis_client is not None:
            return self.redis_client
        if not self.redis_url:
            return None
        now = time.time()
        if now - self._redis_last_attempt < REDIS_RECONNECT_INTERVAL_SECONDS:
            return None
        self._redis_last_attempt = now
        try:
            import redis
            client = redis.Redis.from_url(self.redis_url, decode_responses=True, socket_connect_timeout=2)
            client.ping()
            self.redis_client = client
        except Exception as e:
            logger.warning(f"[Jobs] Redis unavailable ({e}); job state stays in this process until the next retry.")
        return self.redis_client

    def _persist(self, job: Job) -> None:
        client = self._redis()
        if not client:
            return
        try:
            client.set(f"{REDIS_KEY_PREFIX}{job.id}", json.dumps(job.to_dict()), ex=max(1, settings.ASYNC_JOB_TTL_SECONDS))
        except Exception as e:
            logger.debug(f"[Jobs] Redis persist error for job {job.id}: {e}")
            self.redis_client = None
            self._redis_last_attempt = time.time()

    def _load(self, job_id: str) -> Optional[Dict[str, Any]]:
        client = self._redis()
        if not client:
            return None
        try:
            raw = client.get(f"{REDIS_KEY_PREFIX}{job_id}")
            return json.loads(raw) if raw else None
        except Exception as e:
            logger.debug(f"[Jobs] Redis load error for job {job_id}: {e}")
            self.redis_client = None
            self._redis_last_attempt = time.time()
            return None

    # --- lifecycle ---

    def _prune(self) -> None:
        cutoff = time.time() - max(0, settings.ASYNC_JOB_TTL_SECONDS)
        for job_id in [j.id for j in self._jobs.values()
                       if j.status not in ACTIVE_STATES and (j.finished_at or 0) < cutoff]:
            self._jobs.pop(job_id, None)

    def active_count(self) -> int:
        return sum(1 for j in self._jobs.values() if j.status in ACTIVE_STATES)

    async def submit(self, kind: str, url: Optional[str], run: Callable[[], Awaitable[BaseModel]],
                     webhook_url: Optional[str] = None) -> Job:
        """Start `run` in the background. Raises SSRFBlockedError for a webhook pointing inward,
        TooManyJobsError when this process is at MAX_ASYNC_JOBS."""
        if webhook_url:
            await check_target_url_async(webhook_url, label="Webhook")
        self._prune()
        if self.active_count() >= max(1, settings.MAX_ASYNC_JOBS):
            raise TooManyJobsError(f"{settings.MAX_ASYNC_JOBS} async jobs are already queued or running")
        job = Job(kind, url, webhook_url)
        self._jobs[job.id] = job
        await asyncio.to_thread(self._persist, job)
        job.task = asyncio.create_task(self._run(job, run), name=f"solverr-job-{job.id}")
        logger.info(f"[Jobs] Accepted {kind} job {job.id}")
        return job

    async def _run(self, job: Job, run: Callable[[], Awaitable[BaseModel]]) -> None:
        job.status = RUNNING
        job.started_at = time.time()
        await asyncio.to_thread(self._persist, job)
        try:
            result = await run()
            job.result = result.model_dump(mode="json")
            job.status = SUCCEEDED
        except asyncio.CancelledError:
            job.status = CANCELLED
            job.error = {"message": "Job was cancelled", "status_code": 499}
        except JobError as e:
            job.status = FAILED
            job.error = {"message": str(e), "status_code": e.status_code}
        except Exception as e:
            # Exception text can carry proxy credentials: the client gets the request id only.
            logger.error(f"[Jobs] Job {job.id} failed: {type(e).__name__}: {e}", exc_info=True)
            job.status = FAILED
            job.error = {"message": f"Job failed (request_id: {get_request_id()})", "status_code": 500}
        finally:
            job.finished_at = time.time()
            job.task = None
            await asyncio.to_thread(self._persist, job)
            logger.info(f"[Jobs] Job {job.id} {job.status}")
        if job.webhook_url and job.status != CANCELLED:
            await self._deliver_webhook(job)

    async def _deliver_webhook(self, job: Job) -> None:
        body = json.dumps(job.to_dict()).encode("utf-8")
        headers = {"Content-Type": "application/json", "User-Agent": f"Solverr/{settings.VERSION}",
                   "X-Solverr-Job-Id": job.id}
        secret = settings.ASYNC_JOB_WEBHOOK_SECRET
        if secret:
            headers["X-Solverr-Signature"] = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        try:
            # Re-checked at delivery: the policy may have changed since the job was submitted.
            await check_target_url_async(job.webhook_url, label="Webhook")
            await self._post(job.webhook_url, body, headers)
            job.webhook = {"delivered": True, "at": time.time()}
        except SSRFBlockedError as e:
            job.webhook = {"delivered": False, "error": f"Blocked: {e}"}
        except Exception as e:
            logger.warning(f"[Jobs] Webhook for job {job.id} failed: {type(e).__name__}")
            job.webhook = {"delivered": False, "error": type(e).__name__}
        await asyncio.to_thread(self._persist, job)

    async def _post(self, url: str, body: bytes, headers: Dict[str, str]) -> None:
        # Through the egress proxy: it resolves and checks the address itself, so a hostname that
        # re-resolves to a private address after the check above still can't be reached.
        async with httpx.AsyncClient(
            proxy=egress_proxy.url, follow_redirects=False, trust_env=False,
            timeout=settings.ASYNC_JOB_WEBHOOK_TIMEOUT_SECONDS,
        ) as client:
            response = await client.post(url, content=body, headers=headers)
            response.raise_for_status()

    # --- queries ---

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        if not _ID_RE.match(job_id or ""):
            return None
        self._prune()
        job = self._jobs.get(job_id)
        if job:
            return job.to_dict()
        return self._load(job_id)

    def list(self, limit: int = 50) -> List[Dict[str, Any]]:
        self._prune()
        jobs = sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)[:limit]
        return [j.to_dict(include_result=False) for j in jobs]

    async def cancel(self, job_id: str) -> Optional[str]:
        """Cancel a local queued/running job. Returns its status afterwards, or None if unknown here."""
        job = self._jobs.get(job_id) if _ID_RE.match(job_id or "") else None
        if not job:
            return None
        if job.task and not job.task.done():
            job.task.cancel()
            try:
                await job.task
            except BaseException:
                pass
        return job.status

    async def close(self) -> None:
        tasks = [j.task for j in self._jobs.values() if j.task and not j.task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


job_manager = JobManager()
