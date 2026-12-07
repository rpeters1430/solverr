import asyncio
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from app.config import settings
from app.failure_snapshots import FailureSnapshotStore, snapshot_wanted, snapshots_allowed, strip_url
from app.models.flaresolverr import CookieModel, V1Request
from app.solver.browser import ChallengeNotSolvedError


def _save(store, **overrides):
    fields = dict(url="https://user:pw@example.com/api?apikey=SECRET#x", final_url="https://example.com/cdn-cgi/x?t=1",
                  challenge="cloudflare_turnstile", reason="wall outlived the attempt", title="Just a moment...",
                  http_status=403, html="<html>wall</html>", screenshot=b"\xff\xd8jpeg", attempt="direct")
    fields.update(overrides)
    return store.save(**fields)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = FailureSnapshotStore(directory=self.tmp.name, max_snapshots=3)

    def tearDown(self):
        self.tmp.cleanup()

    def test_save_strips_credentials_query_and_fragment(self):
        snap = self.store.get(_save(self.store))
        self.assertEqual(snap["url"], "https://example.com/api")
        self.assertEqual(snap["final_url"], "https://example.com/cdn-cgi/x")
        self.assertEqual(snap["domain"], "example.com")
        self.assertNotIn("html", snap)
        self.assertTrue(snap["has_screenshot"])

    def test_html_and_screenshot_round_trip(self):
        sid = _save(self.store)
        self.assertEqual(self.store.html(sid), "<html>wall</html>")
        self.assertEqual(self.store.screenshot(sid), b"\xff\xd8jpeg")

    def test_html_is_capped(self):
        with patch.object(settings, "FAILURE_SNAPSHOT_MAX_HTML_KB", 1):
            sid = _save(self.store, html="x" * 5000)
        self.assertEqual(len(self.store.html(sid)), 1024)
        self.assertTrue(self.store.get(sid)["html_truncated"])

    def test_only_the_newest_are_kept(self):
        ids = []
        for i in range(5):
            ids.append(_save(self.store))
            # mtime resolution: make the order unambiguous
            os.utime(os.path.join(self.tmp.name, f"{ids[-1]}.json"), (1000 + i, 1000 + i))
        self.store._prune()
        self.assertEqual([s["id"] for s in self.store.list()], list(reversed(ids[2:])))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, f"{ids[0]}.jpg")))

    def test_ids_that_are_not_ours_are_refused(self):
        self.assertIsNone(self.store.get("../../etc/passwd"))
        self.assertIsNone(self.store.screenshot("../x"))
        self.assertFalse(self.store.delete("not-an-id"))

    def test_delete_and_clear(self):
        a, b = _save(self.store), _save(self.store)
        self.assertTrue(self.store.delete(a))
        self.assertIsNone(self.store.get(a))
        self.assertEqual(self.store.clear(), 1)
        self.assertEqual(self.store.list(), [])

    def test_strip_url(self):
        self.assertEqual(strip_url("http://[::1]:8080/p?q=1"), "http://[::1]:8080/p")
        self.assertEqual(strip_url(""), "")


class PolicyTests(unittest.TestCase):
    def test_snapshots_need_the_engine_to_allow_them(self):
        self.assertFalse(snapshot_wanted())
        with snapshots_allowed(True):
            self.assertTrue(snapshot_wanted())
            with patch.object(settings, "FAILURE_SNAPSHOTS_ENABLED", False):
                self.assertFalse(snapshot_wanted())
        with snapshots_allowed(False):
            self.assertFalse(snapshot_wanted())


class EngineIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def _run(self, req):
        from app.solver.engine import HybridSolverEngine
        seen = {}

        async def failing_solve(**kwargs):
            seen["wanted"] = snapshot_wanted()
            exc = ChallengeNotSolvedError("cloudflare_turnstile", "wall outlived the attempt")
            exc.snapshot_id = "a" * 32
            raise exc

        record = AsyncMock()
        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, None))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(side_effect=failing_solve)), \
             patch("app.solver.engine.check_target_url_async", new=AsyncMock()), \
             patch("app.solver.engine.request_history.record", new=record), \
             patch("app.solver.engine.cookie_cache.get_cookies_with_user_agent_async", new=AsyncMock(return_value=([], None))):
            with self.assertRaises(ChallengeNotSolvedError):
                await HybridSolverEngine().process_request(req)
        return seen["wanted"], record.call_args.kwargs.get("snapshot_id")

    async def test_public_request_failure_is_snapshotted_and_linked_in_history(self):
        wanted, snapshot_id = await self._run(V1Request(cmd="request.get", url="https://example.com/"))
        self.assertTrue(wanted)
        self.assertEqual(snapshot_id, "a" * 32)

    async def test_request_with_caller_cookies_is_never_snapshotted(self):
        req = V1Request(cmd="request.get", url="https://example.com/",
                        cookies=[CookieModel(name="SID", value="x", domain="example.com")])
        wanted, _ = await self._run(req)
        self.assertFalse(wanted)


class BrowserCaptureTests(unittest.IsolatedAsyncioTestCase):
    async def test_capture_saves_page_state_and_never_raises(self):
        from app.solver.browser import browser as browser_module

        page = MagicMock()
        page.content = AsyncMock(return_value="<html>wall</html>")
        page.screenshot = AsyncMock(side_effect=RuntimeError("page crashed"))
        page.title = AsyncMock(return_value="Just a moment...")
        page.url = "https://example.com/wall"
        store = MagicMock()
        store.save.return_value = "b" * 32
        with patch.object(browser_module, "failure_snapshots", store):
            sid = await browser_module._capture_failure_snapshot(
                page, "https://example.com/", ChallengeNotSolvedError("cloudflare_5s", "timeout"), 503, "direct"
            )
        self.assertEqual(sid, "b" * 32)
        kwargs = store.save.call_args.kwargs
        self.assertEqual(kwargs["html"], "<html>wall</html>")
        self.assertIsNone(kwargs["screenshot"])
        self.assertEqual(kwargs["challenge"], "cloudflare_5s")


class APITests(unittest.TestCase):
    def setUp(self):
        from app.main import app
        self.tmp = tempfile.TemporaryDirectory()
        self.store = FailureSnapshotStore(directory=self.tmp.name, max_snapshots=10)
        self.patch = patch("app.api.dashboard.failure_snapshots", self.store)
        self.patch.start()
        self.client = TestClient(app)

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_snapshot_endpoints(self):
        sid = _save(self.store)
        listing = self.client.get("/api/snapshots").json()
        self.assertEqual([s["id"] for s in listing["snapshots"]], [sid])
        self.assertEqual(self.client.get(f"/api/snapshots/{sid}").json()["challenge"], "cloudflare_turnstile")

        html = self.client.get(f"/api/snapshots/{sid}/html")
        # Third-party markup must never render on the dashboard's origin.
        self.assertTrue(html.headers["content-type"].startswith("text/plain"))
        self.assertIn("sandbox", html.headers["content-security-policy"])
        self.assertEqual(html.headers["x-content-type-options"], "nosniff")

        shot = self.client.get(f"/api/snapshots/{sid}/screenshot")
        self.assertEqual(shot.headers["content-type"], "image/jpeg")

        self.assertEqual(self.client.delete(f"/api/snapshots/{sid}").status_code, 200)
        self.assertEqual(self.client.get(f"/api/snapshots/{sid}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
