"""Regression tests for the bug-fix release: each test pins one fixed defect."""
import asyncio
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import ValidationError

from app.logging_config import sanitize_proxy_url
from app.models.flaresolverr import CookieModel, ScrapeRequest, V1Request
from app.solver.browser.browser import playwright_proxy
from app.solver.cache import CookieCache
from app.solver.fast_tls import FastTLSEngine
from app.solver.sessions import SessionManager


class ProxyCredentialTests(unittest.TestCase):
    def test_credentials_with_url_special_characters_are_percent_encoded(self):
        req = V1Request(cmd="request.get", url="https://example.com",
                        proxy={"url": "http://proxy.test:8080", "username": "user", "password": "p@ss:w/rd#1"})
        self.assertEqual(req.get_proxy_url(), "http://user:p%40ss%3Aw%2Frd%231@proxy.test:8080")

    def test_username_only_proxy_keeps_its_username(self):
        req = V1Request(cmd="request.get", url="https://example.com",
                        proxy={"host": "proxy.test", "port": 8080, "username": "token"})
        self.assertEqual(req.get_proxy_url(), "http://token@proxy.test:8080")

    def test_playwright_proxy_moves_credentials_out_of_server(self):
        # Playwright keeps only scheme://host:port of `server`, so embedded credentials were lost.
        self.assertEqual(
            playwright_proxy("http://user:p%40ss@proxy.test:8080"),
            {"server": "http://proxy.test:8080", "username": "user", "password": "p@ss"},
        )
        self.assertEqual(playwright_proxy("http://proxy.test:8080"), {"server": "http://proxy.test:8080"})

    def test_sanitize_masks_password_with_empty_username(self):
        self.assertEqual(sanitize_proxy_url("redis://:secret@redis:6379/0"), "redis://:***@redis:6379/0")


class ScrapeMethodTests(unittest.TestCase):
    def test_unsupported_methods_are_rejected_instead_of_sent_as_get(self):
        with self.assertRaises(ValidationError):
            ScrapeRequest(url="https://example.com", method="DELETE")
        self.assertEqual(ScrapeRequest(url="https://example.com", method="post").method, "POST")


class FastTLSRedirectCookieTests(unittest.IsolatedAsyncioTestCase):
    async def test_cookies_follow_same_site_redirect_hops_only(self):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, self.headers.get("Cookie")))
                if self.path == "/a":
                    self.send_response(302)
                    self.send_header("Location", "/b")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain")
                    self.end_headers()
                    self.wfile.write(b"ok")

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            engine = FastTLSEngine()
            with patch("app.solver.fast_tls.check_target_url_async", new=AsyncMock()), \
                 patch("app.solver.fast_tls.egress_proxy", MagicMock(url=None)):
                await engine.request(
                    f"http://127.0.0.1:{server.server_port}/a",
                    cookies=[CookieModel(name="cf_clearance", value="x", domain="127.0.0.1")],
                )
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(seen, [("/a", "cf_clearance=x"), ("/b", "cf_clearance=x")])

    def test_redirect_hop_cookies_are_scoped_to_the_hop_url(self):
        engine = FastTLSEngine()
        cookies = [CookieModel(name="cf_clearance", value="x", domain="example.com")]
        self.assertEqual(engine._select_cookies_for_url(cookies, "https://www.example.com/x"), {"cf_clearance": "x"})
        self.assertEqual(engine._select_cookies_for_url(cookies, "https://other.test/"), {})


class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_unknown_session_is_created_so_cookies_persist(self):
        from app.models.flaresolverr import SolutionModel
        from app.solver import sessions

        manager = SessionManager(redis_url="")
        with patch.object(sessions, "session_manager", manager):
            req = V1Request(cmd="request.get", url="https://example.com", session="fresh")
            await sessions.apply_session(req)
            await sessions.persist_session(req, SolutionModel(
                url="https://example.com", status=200,
                cookies=[CookieModel(name="a", value="1", domain="example.com")],
            ))
        self.assertEqual([c.name for c in manager.get_session("fresh").cookies], ["a"])

    def test_session_destroyed_in_redis_is_not_served_from_a_stale_local_copy(self):
        manager = SessionManager(redis_url="")
        manager.create_session("s1")
        fake_redis = MagicMock()
        fake_redis.get.return_value = None  # another replica destroyed it
        manager.redis_client = fake_redis
        self.assertIsNone(manager.get_session("s1"))
        self.assertNotIn("s1", manager._sessions)


class CookieCacheRedisParentDomainTests(unittest.TestCase):
    def test_lookup_scans_every_parent_domain(self):
        cache = CookieCache(cache_file="/nonexistent/solverr-test.json", redis_url="")
        fake_redis = MagicMock()
        fake_redis.scan_iter.return_value = []
        cache.redis_client = fake_redis
        cache.get_cookies("https://a.b.example.com/")
        patterns = [c.kwargs["match"] for c in fake_redis.scan_iter.call_args_list]
        self.assertEqual(patterns, [
            "solverr:cookie:a.b.example.com:*",
            "solverr:cookie:b.example.com:*",
            "solverr:cookie:example.com:*",
        ])


if __name__ == "__main__":
    unittest.main()
