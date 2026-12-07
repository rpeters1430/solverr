import unittest
from unittest.mock import AsyncMock, patch
from app.models.flaresolverr import V1Request, SolutionModel, CookieModel
from app.solver.engine import HybridSolverEngine, RequestConfigError
from app.config import settings


def _sol(status=200, cookies=None, challenge_type=None):
    return SolutionModel(url="https://example.com", status=status, response="<html></html>", cookies=cookies or [], challengeType=challenge_type)


def _cookie(name, value, domain, path="/"):
    return CookieModel(name=name, value=value, domain=domain, path=path, expires=-1, size=len(name) + len(value), httpOnly=False, secure=False, session=False, sameSite="Lax")


class TestHybridSolverEngine(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = HybridSolverEngine()
        self.target_check = patch("app.solver.engine.check_target_url_async", new=AsyncMock())
        self.target_check.start()
        self.cache_lookup = patch("app.solver.engine.cookie_cache.get_cookies_with_user_agent_async", new=AsyncMock(return_value=([], None)))
        self.cache_lookup.start()

    def tearDown(self):
        self.cache_lookup.stop()
        self.target_check.stop()

    async def test_fast_tls_success_skips_browser(self):
        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(False, _sol(200)))) as fast_mock, \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock()) as browser_mock:
            req = V1Request(cmd="request.get", url="https://example.com")
            sol = await self.engine.process_request(req)
            self.assertEqual(sol.status, 200)
            fast_mock.assert_called_once()
            browser_mock.assert_not_called()

    async def test_fast_tls_client_errors_accepted_without_browser_escalation(self):
        for status_code in (400, 401, 404, 405, 410, 422):
            with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(False, _sol(status_code)))) as fast_mock, \
                 patch("app.solver.engine.browser_pool.solve", new=AsyncMock()) as browser_mock:
                req = V1Request(cmd="request.get", url="https://example.com")
                sol = await self.engine.process_request(req)
                self.assertEqual(sol.status, status_code)
                fast_mock.assert_called_once()
                browser_mock.assert_not_called()

    async def test_fast_tls_challenge_escalates_to_browser(self):
        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, _sol(503)))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(return_value=_sol(200, challenge_type="cloudflare_turnstile"))) as browser_mock:
            req = V1Request(cmd="request.get", url="https://example.com")
            sol = await self.engine.process_request(req)
            self.assertEqual(sol.status, 200)
            self.assertEqual(sol.challengeType, "cloudflare_turnstile")
            browser_mock.assert_called_once()

    async def test_force_browser_skips_fast_tls(self):
        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock()) as fast_mock, \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(return_value=_sol(200))) as browser_mock:
            req = V1Request(cmd="request.get", url="https://example.com", forceBrowser=True)
            sol = await self.engine.process_request(req)
            self.assertEqual(sol.status, 200)
            fast_mock.assert_not_called()
            browser_mock.assert_called_once()

    async def test_fast_tls_only_returns_without_escalating_even_on_challenge(self):
        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, _sol(503)))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock()) as browser_mock:
            req = V1Request(cmd="request.get", url="https://example.com", fastTlsOnly=True)
            sol = await self.engine.process_request(req)
            self.assertEqual(sol.status, 503)
            self.assertEqual(sol.tier, "tier1_fast_tls")
            browser_mock.assert_not_called()

    async def test_fast_tls_only_with_cached_cookies_reports_tier2_cache(self):
        from app.models.flaresolverr import CookieModel
        from app.solver.engine import metrics
        cached = ([CookieModel(name="cf_clearance", value="tok", domain="example.com")], None)
        cache_hits_before = metrics.cache_hits
        fast_hits_before = metrics.fast_tls_hits
        with patch("app.solver.engine.cookie_cache.get_cookies_with_user_agent_async", new=AsyncMock(return_value=cached)), \
             patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, _sol(403)))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock()) as browser_mock:
            req = V1Request(cmd="request.get", url="https://example.com", fastTlsOnly=True)
            sol = await self.engine.process_request(req)
            self.assertEqual(sol.status, 403)
            self.assertEqual(sol.tier, "tier2_cache")
            self.assertEqual(metrics.cache_hits, cache_hits_before + 1)
            self.assertEqual(metrics.fast_tls_hits, fast_hits_before)
            browser_mock.assert_not_called()

    async def test_tier4_moves_to_the_next_pooled_proxy_after_a_failure(self):
        from app.solver.proxy_pool import FallbackProxyPool
        pool = FallbackProxyPool(["http://p1.test:8080", "http://p2.test:8080"])
        with patch("app.solver.engine.fallback_proxy_pool", pool), \
             patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, None))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(side_effect=[RuntimeError("direct"), RuntimeError("p1"), _sol(200)])) as browser_mock:
            sol = await self.engine.process_request(V1Request(cmd="request.get", url="https://example.com"))
        self.assertEqual(sol.tier, "tier4_fallback_proxy")
        proxies = [call.kwargs["proxy"] for call in browser_mock.call_args_list]
        self.assertEqual(proxies, [None, {"url": "http://p1.test:8080"}, {"url": "http://p2.test:8080"}])
        health = {p["proxy"]: p for p in pool.stats()}
        self.assertFalse(health["http://p1.test:8080"]["healthy"])
        self.assertEqual(health["http://p2.test:8080"]["successes"], 1)

    async def test_force_fallback_proxy_skips_tiers_1_to_3(self):
        from app.solver.proxy_pool import FallbackProxyPool
        with patch("app.solver.engine.fallback_proxy_pool", FallbackProxyPool(["http://p1.test:8080"])), \
             patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock()) as fast_mock, \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(return_value=_sol(200))) as browser_mock:
            sol = await self.engine.process_request(V1Request(cmd="request.get", url="https://example.com", forceFallbackProxy=True))
        fast_mock.assert_not_called()
        browser_mock.assert_called_once()
        self.assertEqual(browser_mock.call_args.kwargs["proxy"], {"url": "http://p1.test:8080"})
        self.assertEqual(sol.tier, "tier4_fallback_proxy")

    async def test_force_fallback_proxy_is_a_config_error_without_a_pool_or_with_a_proxy(self):
        from app.solver.proxy_pool import FallbackProxyPool
        with patch("app.solver.engine.fallback_proxy_pool", FallbackProxyPool([])):
            with self.assertRaises(RequestConfigError):
                await self.engine.process_request(V1Request(cmd="request.get", url="https://example.com", forceFallbackProxy=True))
        with patch("app.solver.engine.fallback_proxy_pool", FallbackProxyPool(["http://p1.test:8080"])):
            with self.assertRaises(RequestConfigError):
                await self.engine.process_request(V1Request(
                    cmd="request.get", url="https://example.com", forceFallbackProxy=True, proxy="http://mine.test:8080"
                ))

    async def test_debug_capture_and_disable_media_reach_the_browser(self):
        with patch("app.solver.engine.browser_pool.solve", new=AsyncMock(return_value=_sol(200))) as browser_mock:
            await self.engine.process_request(V1Request(
                cmd="request.get", url="https://example.com", capture=["console"], disableMedia=True
            ))
        self.assertEqual(browser_mock.call_args.kwargs["debug_capture"], ("console",))
        self.assertTrue(browser_mock.call_args.kwargs["disable_media"])

    async def test_browser_failure_escalates_to_fallback_proxy(self):
        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, None))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(side_effect=[RuntimeError("boom"), _sol(200)])) as browser_mock, \
             patch.object(settings, "FALLBACK_PROXY_URL", "http://example.com:8080"):
            req = V1Request(cmd="request.get", url="https://example.com")
            sol = await self.engine.process_request(req)
            self.assertEqual(sol.status, 200)
            self.assertEqual(browser_mock.call_count, 2)

    async def test_google_sorry_at_tier1_skips_same_ip_browser_and_goes_to_fallback(self):
        sorry = SolutionModel(url="https://www.google.com/sorry/index?continue=x", status=429, response="<html></html>")
        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, sorry))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(return_value=_sol(200))) as browser_mock, \
             patch("app.solver.engine.captcha_solver.api_key", None), \
             patch.object(settings, "FALLBACK_PROXY_URL", "http://example.com:8080"):
            sol = await self.engine.process_request(V1Request(cmd="request.get", url="https://www.google.com/search?q=x"))
            self.assertEqual(sol.tier, "tier4_fallback_proxy")
            browser_mock.assert_called_once()
            self.assertEqual(browser_mock.call_args.kwargs["proxy"], {"url": "http://example.com:8080"})

    async def test_google_sorry_without_fallback_fails_fast_as_ip_block(self):
        from app.solver.browser import ChallengeNotSolvedError
        sorry = SolutionModel(url="https://www.google.com/sorry/index", status=429, response="<html></html>")
        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, sorry))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock()) as browser_mock, \
             patch("app.solver.engine.captcha_solver.api_key", None), \
             patch.object(settings, "FALLBACK_PROXY_URL", None):
            with self.assertRaises(ChallengeNotSolvedError) as ctx:
                await self.engine.process_request(V1Request(cmd="request.get", url="https://www.google.com/search?q=x"))
            self.assertTrue(ctx.exception.ip_blocked)
            browser_mock.assert_not_called()

    async def test_google_sorry_goes_to_browser_when_paid_solver_is_configured(self):
        sorry = SolutionModel(url="https://www.google.com/sorry/index", status=429, response="<html></html>")
        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, sorry))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(return_value=_sol(200))) as browser_mock, \
             patch("app.solver.engine.captcha_solver.api_key", "key"), \
             patch.object(settings, "FALLBACK_PROXY_URL", None):
            sol = await self.engine.process_request(V1Request(cmd="request.get", url="https://www.google.com/search?q=x"))
            self.assertEqual(sol.tier, "tier3_stealth_browser")
            browser_mock.assert_called_once()

    async def test_tier_calls_match_the_real_signatures(self):
        from app.solver.engine import browser_pool, fast_tls_engine
        with patch.object(fast_tls_engine, "request", autospec=True, return_value=(True, _sol(503))) as fast_mock, \
             patch.object(browser_pool, "solve", autospec=True, return_value=_sol(200)) as browser_mock:
            req = V1Request(cmd="request.get", url="https://example.com", session="s1", followMetaRefresh=True)
            await self.engine.process_request(req, browser_storage={"local": {"https://example.com": {"k": "v"}}})
        self.assertTrue(fast_mock.call_args.kwargs["follow_meta_refresh"])
        kwargs = browser_mock.call_args.kwargs
        self.assertTrue(kwargs["follow_meta_refresh"])
        self.assertTrue(kwargs["capture_storage"])
        self.assertEqual(kwargs["browser_storage"], {"local": {"https://example.com": {"k": "v"}}})

    async def test_plain_429_from_tier1_is_returned_when_escalation_is_off(self):
        limited = SolutionModel(url="https://example.com", status=429, response="slow down", headers={"Retry-After": "30"})
        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(False, limited))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock()) as browser_mock, \
             patch.object(settings, "ESCALATE_HTTP_429", False):
            sol = await self.engine.process_request(V1Request(cmd="request.get", url="https://example.com"))
        self.assertEqual(sol.status, 429)
        self.assertEqual(sol.tier, "tier1_fast_tls")
        browser_mock.assert_not_called()

    async def test_browser_failure_without_fallback_proxy_raises(self):
        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, None))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(side_effect=RuntimeError("boom"))), \
             patch.object(settings, "FALLBACK_PROXY_URL", None):
            req = V1Request(cmd="request.get", url="https://example.com")
            with self.assertRaises(RuntimeError):
                await self.engine.process_request(req)

    async def test_concurrent_identical_requests_are_coalesced(self):
        import asyncio

        async def slow_browser_solve(*args, **kwargs):
            await asyncio.sleep(0.05)
            return _sol(200)

        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, None))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(side_effect=slow_browser_solve)) as browser_mock:
            req = V1Request(cmd="request.get", url="https://example.com/dedup")
            results = await asyncio.gather(
                self.engine.process_request(req),
                self.engine.process_request(req),
                self.engine.process_request(req),
            )
            self.assertTrue(all(r.status == 200 for r in results))
            browser_mock.assert_called_once()

    async def test_concurrent_requests_differing_only_by_screenshot_are_not_coalesced(self):
        import asyncio

        async def slow_browser_solve(*args, **kwargs):
            await asyncio.sleep(0.05)
            return _sol(200)

        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, None))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(side_effect=slow_browser_solve)) as browser_mock:
            req_plain = V1Request(cmd="request.get", url="https://example.com/dedup-screenshot", forceBrowser=True, screenshot=False)
            req_screenshot = V1Request(cmd="request.get", url="https://example.com/dedup-screenshot", forceBrowser=True, screenshot=True)
            await asyncio.gather(
                self.engine.process_request(req_plain),
                self.engine.process_request(req_screenshot),
            )
            # Screenshot and plain requests for one URL must not coalesce.
            self.assertEqual(browser_mock.call_count, 2)

    async def test_concurrent_requests_differing_only_by_max_timeout_are_not_coalesced(self):
        import asyncio

        async def slow_browser_solve(*args, **kwargs):
            await asyncio.sleep(0.05)
            return _sol(200)

        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, None))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(side_effect=slow_browser_solve)) as browser_mock:
            req_short = V1Request(cmd="request.get", url="https://example.com/dedup-timeout", forceBrowser=True, maxTimeout=5000)
            req_long = V1Request(cmd="request.get", url="https://example.com/dedup-timeout", forceBrowser=True, maxTimeout=60000)
            await asyncio.gather(
                self.engine.process_request(req_short),
                self.engine.process_request(req_long),
            )
            # A caller's requested timeout budget must not be silently
            # inherited from a concurrent request for the same URL.
            self.assertEqual(browser_mock.call_count, 2)

    async def test_concurrent_requests_collapse_retry_after_shared_failure(self):
        import asyncio
        call_count = {"n": 0}

        async def flaky_solve(*args, **kwargs):
            call_count["n"] += 1
            await asyncio.sleep(0.02)
            if call_count["n"] == 1:
                raise RuntimeError("boom")
            return _sol(200)

        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, None))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(side_effect=flaky_solve)), \
             patch.object(settings, "FALLBACK_PROXY_URL", None):
            req = V1Request(cmd="request.get", url="https://example.com/thundering-herd")
            results = await asyncio.gather(
                *[self.engine.process_request(req) for _ in range(5)],
                return_exceptions=True,
            )
            # The shared failure must trigger exactly one retry, not one
            # independent retry per coalesced waiter (thundering herd).
            self.assertEqual(call_count["n"], 2)
            # The request that failed sees its failure; every joiner shares a single retry.
            errors = [r for r in results if isinstance(r, Exception)]
            successes = [r for r in results if not isinstance(r, Exception)]
            self.assertEqual(len(errors), 1)
            self.assertEqual(len(successes), 4)
            self.assertTrue(all(r.status == 200 for r in successes))

    async def test_cancelling_owner_releases_coalesced_waiters(self):
        import asyncio

        calls = {"n": 0}

        async def slow_browser_solve(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                await asyncio.sleep(5)
            return _sol(200)

        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, None))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(side_effect=slow_browser_solve)):
            req = V1Request(cmd="request.get", url="https://example.com/cancel-releases-waiters")
            owner_task = asyncio.create_task(self.engine.process_request(req))
            await asyncio.sleep(0.01)  # let the owner install its in-flight future
            joiner_task = asyncio.create_task(self.engine.process_request(req))
            await asyncio.sleep(0.01)  # let the joiner coalesce onto it

            owner_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await owner_task

            # A coalesced waiter must be released (not hang forever) once the owner it's shielded
            # onto is cancelled, and the owner's cancellation (its client went away) is not the
            # waiter's: it retries the solve itself instead of failing with CancelledError.
            result = await asyncio.wait_for(asyncio.shield(joiner_task), timeout=1)
            self.assertEqual(result.status, 200)
            self.assertEqual(calls["n"], 2)

    async def test_cancelling_coalesced_waiter_does_not_cancel_owner(self):
        import asyncio

        started = asyncio.Event()
        finish = asyncio.Event()

        async def slow_browser_solve(*args, **kwargs):
            started.set()
            await finish.wait()
            return _sol(200)

        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, None))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(side_effect=slow_browser_solve)) as browser_mock:
            req = V1Request(cmd="request.get", url="https://example.com/cancel-joiner")
            owner = asyncio.create_task(self.engine.process_request(req))
            await asyncio.wait_for(started.wait(), timeout=1)
            joiner = asyncio.create_task(self.engine.process_request(req))
            await asyncio.sleep(0.01)
            joiner.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await joiner

            self.assertFalse(owner.done())
            finish.set()
            result = await asyncio.wait_for(owner, timeout=1)

        self.assertEqual(result.status, 200)
        browser_mock.assert_awaited_once()

    async def test_imported_cookies_are_isolated_from_shared_cache(self):
        input_cookie = _cookie("session", "input-value", domain="other.example.com")
        cached_cookie = _cookie("session", "cached-value", domain="example.com")
        with patch("app.solver.engine.cookie_cache.get_cookies_with_user_agent_async", new=AsyncMock(return_value=([cached_cookie], None))), \
             patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(False, _sol(200)))) as fast_mock, \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock()):
            req = V1Request(cmd="request.get", url="https://example.com", cookies=[input_cookie])
            await self.engine.process_request(req)
            called_cookies = fast_mock.call_args.kwargs["cookies"]
            seen = {(c.domain, c.name, c.value) for c in called_cookies}
            # Imported cookies mark a private request; never merge another client's cached state.
            self.assertEqual(seen, {("other.example.com", "session", "input-value")})

    async def test_skip_cache_bypasses_cookie_cache(self):
        with patch("app.solver.engine.cookie_cache.get_cookies_with_user_agent_async", new=AsyncMock()) as cache_mock, \
             patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(False, _sol(200)))) as fast_mock, \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock()):
            req = V1Request(cmd="request.get", url="https://example.com", skip_cache=True)
            await self.engine.process_request(req)
            cache_mock.assert_not_awaited()
            called_cookies = fast_mock.call_args.kwargs["cookies"]
            self.assertEqual(called_cookies, [])

    async def test_bypass_cookie_cache_skips_lookup_but_keeps_request_cookies(self):
        supplied_cookie = _cookie("session", "request-value", domain="example.com")
        with patch("app.solver.engine.cookie_cache.get_cookies_with_user_agent_async", new=AsyncMock()) as cache_mock, \
             patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(False, _sol(200)))) as fast_mock, \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock()):
            req = V1Request(cmd="request.get", url="https://example.com", cookies=[supplied_cookie])
            await self.engine.process_request(req, bypass_cookie_cache=True)

            cache_mock.assert_not_awaited()
            self.assertEqual(fast_mock.call_args.kwargs["cookies"], [supplied_cookie])

    async def test_cached_clearance_replays_with_the_ua_that_earned_it(self):
        clearance = _cookie("cf_clearance", "token", domain="example.com")
        solving_ua = "Mozilla/5.0 (X11; Linux x86_64; rv:152.0) Gecko/20100101 Firefox/152.0"
        with patch("app.solver.engine.cookie_cache.get_cookies_with_user_agent_async", new=AsyncMock(return_value=([clearance], solving_ua))), \
             patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(False, _sol(200)))) as fast_mock, \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock()):
            await self.engine.process_request(V1Request(cmd="request.get", url="https://example.com"))
            self.assertEqual(fast_mock.call_args.kwargs["user_agent"], solving_ua)

    async def test_cached_cookies_retained_in_fast_tls_solution(self):
        clearance = _cookie("cf_clearance", "token", domain="example.com")
        with patch("app.solver.engine.cookie_cache.get_cookies_with_user_agent_async", new=AsyncMock(return_value=([clearance], None))), \
             patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(False, _sol(200, cookies=[])))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock()):
            sol = await self.engine.process_request(V1Request(cmd="request.get", url="https://example.com"))
            self.assertEqual(sol.status, 200)
            self.assertEqual(len(sol.cookies), 1)
            self.assertEqual(sol.cookies[0].name, "cf_clearance")
            self.assertEqual(sol.cookies[0].value, "token")

    async def test_caller_user_agent_beats_cached_one(self):
        clearance = _cookie("cf_clearance", "token", domain="example.com")
        with patch("app.solver.engine.cookie_cache.get_cookies_with_user_agent_async", new=AsyncMock(return_value=([clearance], "Mozilla/5.0 Firefox/152.0"))), \
             patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(False, _sol(200)))) as fast_mock, \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock()):
            await self.engine.process_request(V1Request(cmd="request.get", url="https://example.com", userAgent="caller-ua Firefox/1"))
            self.assertEqual(fast_mock.call_args.kwargs["user_agent"], "caller-ua Firefox/1")

    async def test_incompatible_cached_ua_is_not_replayed(self):
        clearance = _cookie("cf_clearance", "token", domain="example.com")
        chrome_ua = "Mozilla/5.0 AppleWebKit/537.36 Chrome/146.0.0.0 Safari/537.36"
        with patch("app.solver.engine.cookie_cache.get_cookies_with_user_agent_async", new=AsyncMock(return_value=([clearance], chrome_ua))), \
             patch("app.solver.engine.fast_tls_engine.impersonate_target", "firefox147"), \
             patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(False, _sol(200)))) as fast_mock, \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock()):
            await self.engine.process_request(V1Request(cmd="request.get", url="https://example.com"))
            self.assertIsNone(fast_mock.call_args.kwargs["user_agent"])

    async def test_browser_solution_ua_is_stored_with_cookies(self):
        solved = _sol(200)
        solved.cookies = [_cookie("cf_clearance", "token", domain="example.com")]
        solved.userAgent = "Mozilla/5.0 (X11; Linux x86_64; rv:152.0) Gecko/20100101 Firefox/152.0"
        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, None))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(return_value=solved)), \
             patch("app.solver.engine.cookie_cache.set_cookies_async", new=AsyncMock()) as store_mock:
            await self.engine.process_request(V1Request(cmd="request.get", url="https://example.com"))
            self.assertEqual(store_mock.call_args.kwargs["user_agent"], solved.userAgent)

    async def test_embedded_captchas_are_skipped_on_v1_and_solved_on_scrape(self):
        from app.models.flaresolverr import ScrapeRequest
        with patch("app.solver.engine.browser_pool.solve", new=AsyncMock(return_value=_sol(200))) as browser_mock:
            await self.engine.process_request(V1Request(cmd="request.get", url="https://example.com", forceBrowser=True))
            self.assertFalse(browser_mock.call_args.kwargs["solve_embedded_captchas"])
            await self.engine.process_request(
                ScrapeRequest(url="https://example.com", tier="tier3_browser").to_v1_request()
            )
            self.assertTrue(browser_mock.call_args.kwargs["solve_embedded_captchas"])
            await self.engine.process_request(V1Request(
                cmd="request.get", url="https://example.com", forceBrowser=True, solveEmbeddedCaptchas=True
            ))
            self.assertTrue(browser_mock.call_args.kwargs["solve_embedded_captchas"])

    async def test_tier4_cookies_are_cached_under_the_fallback_proxy(self):
        from app.solver.proxy_pool import FallbackProxyPool
        solved = _sol(200)
        solved.cookies = [_cookie("cf_clearance", "token", domain="example.com")]
        with patch("app.solver.engine.fallback_proxy_pool", FallbackProxyPool(["http://p1.test:8080"])), \
             patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, None))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(side_effect=[RuntimeError("direct"), solved])), \
             patch("app.solver.engine.cookie_cache.set_cookies_async", new=AsyncMock()) as store_mock:
            await self.engine.process_request(V1Request(cmd="request.get", url="https://example.com"))
        self.assertEqual(store_mock.call_args.kwargs["proxy"], "http://p1.test:8080")

    async def test_cached_cookies_are_looked_up_for_the_request_proxy(self):
        with patch("app.solver.engine.cookie_cache.get_cookies_with_user_agent_async", new=AsyncMock(return_value=([], None))) as lookup_mock, \
             patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(False, _sol(200)))):
            await self.engine.process_request(V1Request(cmd="request.get", url="https://example.com", proxy="http://mine.test:8080"))
        self.assertEqual(lookup_mock.call_args.kwargs["proxy"], "http://mine.test:8080")

    async def test_request_budget_propagates_remaining_timeout_to_browser(self):
        with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, None))), \
             patch("app.solver.engine.browser_pool.solve", new=AsyncMock(return_value=_sol(200))) as browser_mock:
            req = V1Request(cmd="request.get", url="https://example.com", maxTimeout=20000)
            await self.engine.process_request(req)
            browser_mock.assert_called_once()
            called_kwargs = browser_mock.call_args.kwargs
            # Timeout passed to browser should be positive and <= 20000
            self.assertGreater(called_kwargs["timeout_ms"], 0)
            self.assertLessEqual(called_kwargs["timeout_ms"], 20000)

    def test_cap_response_body_utf8_multibyte(self):
        from app.solver.engine import _cap_response_body
        with patch.object(settings, "MAX_RESPONSE_BODY_MB", 1):
            # 1MB = 1048576 bytes. Create a string of 4-byte unicode emojis that exceeds 1MB.
            # 300,000 emojis * 4 bytes = 1.2MB.
            big_text = "🎉" * 300000
            sol = SolutionModel(url="https://example.com", status=200, response=big_text, cookies=[])
            _cap_response_body(sol)
            self.assertIn("<!-- truncated: response exceeded MAX_RESPONSE_BODY_MB -->", sol.response)
            # UTF-8 encoded size should be <= 1MB + truncation notice
            encoded = sol.response.encode("utf-8")
            self.assertLessEqual(len(encoded), 1048576 + 100)
            # And it must decode cleanly without error
            sol.response.encode("utf-8").decode("utf-8")



class TestRequestBudget(unittest.TestCase):
    def test_budget_properties(self):
        from app.solver.engine import RequestBudget
        budget = RequestBudget(5000)
        self.assertAlmostEqual(budget.total_timeout_s, 5.0, places=1)
        self.assertGreater(budget.remaining_s, 4.0)
        self.assertGreater(budget.remaining_ms, 4000)
        self.assertFalse(budget.is_expired)
        self.assertGreaterEqual(budget.elapsed_ms, 0.0)


class TestResponseBodyCap(unittest.TestCase):
    def test_multibyte_response_stays_within_byte_limit_including_marker(self):
        from app.solver.engine import _cap_response_body

        solution = _sol()
        solution.response = "🙂" * 100
        with patch.object(settings, "MAX_RESPONSE_BODY_MB", 128 / (1024 * 1024)):
            _cap_response_body(solution)
            self.assertLessEqual(len(solution.response.encode("utf-8")), 128)
            self.assertTrue(solution.response.endswith("<!-- truncated: response exceeded MAX_RESPONSE_BODY_MB -->"))

    def test_tiny_response_limit_takes_priority_over_truncation_marker(self):
        from app.solver.engine import _cap_response_body

        solution = _sol()
        solution.response = "🙂" * 10
        with patch.object(settings, "MAX_RESPONSE_BODY_MB", 10 / (1024 * 1024)):
            _cap_response_body(solution)
            self.assertLessEqual(len(solution.response.encode("utf-8")), 10)



class TestPrivateRequestFallbackSafety(unittest.IsolatedAsyncioTestCase):
    async def test_requests_with_caller_cookies_never_use_fallback_proxies(self):
        from unittest.mock import AsyncMock, patch
        from app.config import settings
        from app.models.flaresolverr import CookieModel, V1Request
        from app.solver.engine import HybridSolverEngine

        engine = HybridSolverEngine()
        cookie = CookieModel(name="SID", value="login", domain="example.com")
        for req in (
            V1Request(cmd="request.get", url="https://example.com", cookies=[cookie]),
            V1Request(cmd="request.get", url="https://example.com", headers={"Cookie": "SID=login"}),
        ):
            with patch("app.solver.engine.fast_tls_engine.request", new=AsyncMock(return_value=(True, None))), \
                 patch("app.solver.engine.browser_pool.solve", new=AsyncMock(side_effect=RuntimeError("boom"))) as browser_mock, \
                 patch.object(settings, "FALLBACK_PROXY_URL", "http://example.com:8080"):
                with self.assertRaises(Exception):
                    await engine.process_request(req)
                self.assertEqual(browser_mock.call_count, 1)
                self.assertIsNone(browser_mock.call_args.kwargs["proxy"])


if __name__ == "__main__":
    unittest.main()
