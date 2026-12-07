import asyncio
import hashlib
import hmac
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.config import settings
from app.jobs import CANCELLED, FAILED, SUCCEEDED, JobError, JobManager, TooManyJobsError
from app.security import SSRFBlockedError


class _Result(BaseModel):
    value: int


async def _wait_done(manager, job_id, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = manager.get(job_id)
        if job and job["status"] in (SUCCEEDED, FAILED, CANCELLED) and (job["webhook"] or not manager._jobs[job_id].webhook_url):
            return job
        await asyncio.sleep(0.01)
    raise AssertionError(f"job {job_id} did not finish: {manager.get(job_id)}")


class JobManagerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = JobManager(redis_url="")

    async def test_successful_job_keeps_its_result(self):
        async def run():
            return _Result(value=42)

        job = await self.manager.submit("scrape", "https://example.com", run)
        done = await _wait_done(self.manager, job.id)
        self.assertEqual(done["status"], SUCCEEDED)
        self.assertEqual(done["result"], {"value": 42})
        self.assertIsNotNone(done["duration_ms"])

    async def test_job_error_keeps_its_message_and_status(self):
        async def run():
            raise JobError("Request maxTimeout exhausted", 504)

        job = await self.manager.submit("scrape", "https://example.com", run)
        done = await _wait_done(self.manager, job.id)
        self.assertEqual(done["status"], FAILED)
        self.assertEqual(done["error"], {"message": "Request maxTimeout exhausted", "status_code": 504})

    async def test_unexpected_error_text_is_not_exposed(self):
        async def run():
            raise RuntimeError("proxy http://user:secret@proxy.test failed")

        job = await self.manager.submit("scrape", "https://example.com", run)
        done = await _wait_done(self.manager, job.id)
        self.assertEqual(done["status"], FAILED)
        self.assertNotIn("secret", done["error"]["message"])
        self.assertIn("request_id", done["error"]["message"])

    async def test_cancel(self):
        async def run():
            await asyncio.sleep(10)
            return _Result(value=1)

        job = await self.manager.submit("scrape", "https://example.com", run)
        await asyncio.sleep(0.01)
        self.assertEqual(await self.manager.cancel(job.id), CANCELLED)
        self.assertEqual(self.manager.get(job.id)["status"], CANCELLED)
        self.assertIsNone(await self.manager.cancel("f" * 32))

    async def test_too_many_active_jobs_are_refused(self):
        async def run():
            await asyncio.sleep(10)
            return _Result(value=1)

        with patch.object(settings, "MAX_ASYNC_JOBS", 1):
            await self.manager.submit("scrape", "https://example.com", run)
            with self.assertRaises(TooManyJobsError):
                await self.manager.submit("scrape", "https://example.com", run)
        await self.manager.close()

    async def test_finished_jobs_expire(self):
        async def run():
            return _Result(value=1)

        job = await self.manager.submit("scrape", "https://example.com", run)
        await _wait_done(self.manager, job.id)
        self.manager._jobs[job.id].finished_at = time.time() - settings.ASYNC_JOB_TTL_SECONDS - 1
        self.assertIsNone(self.manager.get(job.id))

    async def test_inward_webhook_is_refused_at_submission(self):
        async def run():
            return _Result(value=1)

        with patch("app.jobs.check_target_url_async", new=AsyncMock(side_effect=SSRFBlockedError("private"))):
            with self.assertRaises(SSRFBlockedError):
                await self.manager.submit("scrape", "https://example.com", run, webhook_url="http://10.0.0.1/hook")
        self.assertEqual(self.manager.list(), [])

    async def test_webhook_gets_the_signed_finished_job(self):
        async def run():
            return _Result(value=7)

        post = AsyncMock()
        with patch("app.jobs.check_target_url_async", new=AsyncMock()), \
             patch.object(self.manager, "_post", new=post), \
             patch.object(settings, "ASYNC_JOB_WEBHOOK_SECRET", "s3"):
            job = await self.manager.submit("scrape", "https://example.com", run, webhook_url="https://hooks.example.com/x")
            done = await _wait_done(self.manager, job.id)
        url, body, headers = post.call_args.args
        self.assertEqual(url, "https://hooks.example.com/x")
        payload = json.loads(body)
        self.assertEqual(payload["status"], SUCCEEDED)
        self.assertEqual(payload["result"], {"value": 7})
        self.assertEqual(headers["X-Solverr-Signature"], "sha256=" + hmac.new(b"s3", body, hashlib.sha256).hexdigest())
        self.assertTrue(done["webhook"]["delivered"])

    async def test_failed_webhook_is_recorded_not_raised(self):
        async def run():
            return _Result(value=7)

        with patch("app.jobs.check_target_url_async", new=AsyncMock()), \
             patch.object(self.manager, "_post", new=AsyncMock(side_effect=ConnectionError("down"))):
            job = await self.manager.submit("scrape", "https://example.com", run, webhook_url="https://hooks.example.com/x")
            done = await _wait_done(self.manager, job.id)
        self.assertEqual(done["status"], SUCCEEDED)
        self.assertEqual(done["webhook"], {"delivered": False, "error": "ConnectionError"})

    async def test_job_state_is_shared_through_redis(self):
        fake = MagicMock()
        store = {}
        fake.set.side_effect = lambda key, value, ex: store.__setitem__(key, value)
        fake.get.side_effect = lambda key: store.get(key)
        self.manager.redis_client = fake

        async def run():
            return _Result(value=3)

        job = await self.manager.submit("scrape", "https://example.com", run)
        await _wait_done(self.manager, job.id)
        other_replica = JobManager(redis_url="")
        other_replica.redis_client = fake
        self.assertEqual(other_replica.get(job.id)["result"], {"value": 3})

    def test_ids_are_validated(self):
        self.assertIsNone(self.manager.get("../x"))


class JobAPITests(unittest.TestCase):
    def test_async_scrape_returns_202_and_the_result_is_pollable(self):
        from app.main import app
        from app.models.flaresolverr import ScrapeResponse

        response = ScrapeResponse(url="https://example.com/", http_status=200, tier_used="tier1_fast_tls",
                                  duration_ms=1.0, content="ok")
        with patch("app.api.flaresolverr._execute_scrape", new=AsyncMock(return_value=response)):
            client = TestClient(app)
            accepted = client.post("/scrape/async", json={"url": "https://example.com/"})
            self.assertEqual(accepted.status_code, 202)
            body = accepted.json()
            self.assertEqual(accepted.headers["location"], f"/jobs/{body['job_id']}")
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                job = client.get(body["status_url"]).json()
                if job["status"] == SUCCEEDED:
                    break
                time.sleep(0.02)
            self.assertEqual(job["status"], SUCCEEDED)
            self.assertEqual(job["result"]["content"], "ok")
            self.assertIn(body["job_id"], [j["job_id"] for j in client.get("/jobs").json()["jobs"]])
            self.assertEqual(client.get("/jobs/" + "0" * 32).status_code, 404)

    def test_async_scrape_maps_failures_like_scrape(self):
        from app.main import app
        from app.solver.engine import RequestConfigError

        with patch("app.api.flaresolverr._execute_scrape", new=AsyncMock(side_effect=RequestConfigError("bad tier combo"))):
            client = TestClient(app)
            job_id = client.post("/scrape/async", json={"url": "https://example.com/"}).json()["job_id"]
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                job = client.get(f"/jobs/{job_id}").json()
                if job["status"] == FAILED:
                    break
                time.sleep(0.02)
        self.assertEqual(job["error"], {"message": "bad tier combo", "status_code": 400})

    def test_inward_webhook_is_a_400(self):
        from app.main import app
        res = TestClient(app).post("/scrape/async", json={"url": "https://example.com/", "webhook_url": "http://127.0.0.1/hook"})
        self.assertEqual(res.status_code, 400)


if __name__ == "__main__":
    unittest.main()
