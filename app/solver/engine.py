import time
import json
import hashlib
import asyncio
import logging
import uuid
import re
from http.cookies import SimpleCookie
from urllib.parse import urlsplit
from typing import Any, Dict, List, Optional
from app.models.flaresolverr import V1Request, SolutionModel, CookieModel
from app.solver.cache import cookie_cache
from app.solver.cookie_handoff import usable_cookies, is_prowlarr_ping
from app.solver.fast_tls import fast_tls_engine
from app.solver.browser import IP_BLOCKED_REASON, ChallengeNotSolvedError, browser_pool, is_google_sorry_url
from app.solver.captcha_solver import captcha_solver
from app.config import settings
from app.events import event_broadcaster
from app.history import request_history
from app.failure_snapshots import snapshots_allowed
from app.security import check_target_url_async
from app.logging_config import sanitize_proxy_url
from app.solver.proxy_pool import fallback_proxy_pool


class RequestConfigError(ValueError):
    """A request asked for something this deployment can't do; the caller's mistake (HTTP 400)."""

logger = logging.getLogger("solverr.engine")

# Seconds. One bucket set spans Fast TLS (ms) to browser solves (tens of s) since all tiers share it.
HISTOGRAM_BUCKETS_SECONDS = (0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 30, 60)

class Histogram:
    """Minimal Prometheus-style cumulative histogram: fixed buckets + sum + count."""
    def __init__(self, buckets=HISTOGRAM_BUCKETS_SECONDS):
        self.buckets = buckets
        self.bucket_counts: Dict[float, int] = {b: 0 for b in buckets}
        self.count: int = 0
        self.sum: float = 0.0

    def observe(self, value_seconds: float):
        self.count += 1
        self.sum += value_seconds
        for b in self.buckets:
            if value_seconds <= b:
                self.bucket_counts[b] += 1

class PerformanceMetrics:
    def __init__(self):
        self.total_requests: int = 0
        self.fast_tls_hits: int = 0
        self.cache_hits: int = 0  # tier2: requests served using cached cookies
        self.cookie_cache_lookup_hits: int = 0  # raw cookie_cache.get_cookies() hit/miss, independent of tier
        self.cookie_cache_lookup_misses: int = 0
        self.browser_solves: int = 0
        self.fallback_proxy_hits: int = 0
        self.failed_requests: int = 0
        self.timeouts_total: int = 0
        self.total_fast_ms: float = 0.0
        self.total_browser_ms: float = 0.0
        self.duration_histograms: Dict[str, Histogram] = {
            "tier1_fast_tls": Histogram(),
            "tier2_cache": Histogram(),
            "tier3_stealth_browser": Histogram(),
            "tier4_fallback_proxy": Histogram(),
        }
        self.challenges_solved: Dict[str, int] = {
            "cloudflare_turnstile": 0,
            "cloudflare_5s": 0,
            "ddos_guard": 0,
            "recaptcha": 0,
            "hcaptcha": 0,
            "geetest": 0,
            "imperva": 0,
            "datadome": 0,
            "akamai": 0,
            "aws_waf": 0,
            "anubis": 0,
            "cap": 0,
        }

    def record_fast(self, duration_ms: float):
        self.total_requests += 1
        self.fast_tls_hits += 1
        self.total_fast_ms += duration_ms
        self.duration_histograms["tier1_fast_tls"].observe(duration_ms / 1000.0)

    def record_cache(self, duration_ms: float):
        self.total_requests += 1
        self.cache_hits += 1
        self.total_fast_ms += duration_ms
        self.duration_histograms["tier2_cache"].observe(duration_ms / 1000.0)

    def record_browser(self, duration_ms: float, challenge_type: Optional[str] = None):
        self.total_requests += 1
        self.browser_solves += 1
        self.total_browser_ms += duration_ms
        self.duration_histograms["tier3_stealth_browser"].observe(duration_ms / 1000.0)
        if challenge_type and challenge_type in self.challenges_solved:
            self.challenges_solved[challenge_type] += 1

    def record_fallback_proxy(self, duration_ms: float):
        self.total_requests += 1
        self.fallback_proxy_hits += 1
        self.total_browser_ms += duration_ms
        self.duration_histograms["tier4_fallback_proxy"].observe(duration_ms / 1000.0)

    def record_failure(self):
        self.total_requests += 1
        self.failed_requests += 1

    def record_timeout(self):
        self.timeouts_total += 1

    def record_cookie_cache_lookup(self, hit: bool):
        # Counts every lookup, unlike cache_hits which counts requests served by Tier 2.
        if hit:
            self.cookie_cache_lookup_hits += 1
        else:
            self.cookie_cache_lookup_misses += 1

    def to_dict(self) -> dict:
        fast_total = self.fast_tls_hits + self.cache_hits
        avg_fast = (self.total_fast_ms / fast_total) if fast_total > 0 else 0.0
        browser_total = self.browser_solves + self.fallback_proxy_hits
        avg_browser = (self.total_browser_ms / browser_total) if browser_total > 0 else 0.0
        fast_rate = (fast_total / self.total_requests * 100) if self.total_requests > 0 else 0.0
        
        return {
            "total_requests": self.total_requests,
            "tier1_fast_tls_hits": self.fast_tls_hits,
            "tier2_cache_hits": self.cache_hits,
            "tier3_stealth_browser_solves": self.browser_solves,
            "tier4_fallback_proxy_hits": self.fallback_proxy_hits,
            "fast_tls_hits": self.fast_tls_hits,
            "browser_solves": self.browser_solves,
            "failed_requests": self.failed_requests,
            "avg_fast_ms": round(avg_fast, 2),
            "avg_browser_ms": round(avg_browser, 2),
            "fast_hit_rate_pct": round(fast_rate, 1),
            "challenges_solved": self.challenges_solved,
            "cookie_cache_lookup_hits": self.cookie_cache_lookup_hits,
            "cookie_cache_lookup_misses": self.cookie_cache_lookup_misses,
            "timeouts_total": self.timeouts_total,
        }

metrics = PerformanceMetrics()

class RequestBudget:
    """Tracks remaining timeout budget across multi-tier solve stages using a monotonic clock."""
    def __init__(self, timeout_ms: int):
        self.total_timeout_s = max(0.001, timeout_ms / 1000.0)
        self.start_mono = time.monotonic()
        self.deadline = self.start_mono + self.total_timeout_s

    @property
    def remaining_s(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    @property
    def remaining_ms(self) -> int:
        return int(self.remaining_s * 1000)

    @property
    def elapsed_ms(self) -> float:
        return (time.monotonic() - self.start_mono) * 1000.0

    @property
    def is_expired(self) -> bool:
        return time.monotonic() >= self.deadline


def _cap_response_body(solution: SolutionModel) -> None:
    max_bytes = int(settings.MAX_RESPONSE_BODY_MB * 1024 * 1024)
    if max_bytes <= 0 or not solution.response:
        return
    response_bytes = solution.response.encode("utf-8", errors="ignore")
    body_bytes = len(response_bytes)
    if body_bytes > max_bytes:
        logger.warning(
            f"[HybridEngine] Response body ({body_bytes / 1024 / 1024:.1f}MB) exceeds "
            f"MAX_RESPONSE_BODY_MB={settings.MAX_RESPONSE_BODY_MB}, truncating"
        )
        marker = "\n<!-- truncated: response exceeded MAX_RESPONSE_BODY_MB -->"
        marker_bytes = marker.encode("utf-8")
        if len(marker_bytes) <= max_bytes:
            content_budget = max_bytes - len(marker_bytes)
            solution.response = response_bytes[:content_budget].decode("utf-8", errors="ignore") + marker
        else:
            # For very small limits, keep the strict byte cap even when the
            # explanatory marker itself would exceed it.
            solution.response = response_bytes[:max_bytes].decode("utf-8", errors="ignore")

class HybridSolverEngine:
    def __init__(self):
        self._inflight: Dict[str, asyncio.Future] = {}

    async def _record_history(self, url: str, budget: RequestBudget, solution: SolutionModel | None = None,
                              failure: BaseException | None = None):
        try:
            await request_history.record(
                url, solution.tier if solution else "failed",
                "success" if solution and (solution.status < 400 or solution.status == 404) else "failed",
                budget.elapsed_ms, solution.status if solution else None,
                solution.challengeType if solution else None,
                type(failure).__name__ if failure else None,
                snapshot_id=getattr(failure, "snapshot_id", None),
            )
        except Exception:
            logger.warning("Request history could not be persisted", exc_info=True)

    async def process_request(
        self, req: V1Request, bypass_cookie_cache: bool = False,
        browser_storage: Optional[Dict[str, Dict[str, Dict[str, str]]]] = None,
        require_cookies: bool = False,
    ) -> SolutionModel:
        # Includes validation, queueing, coalesced waits and all tier work. Cancellation
        # propagates to the owned browser operation so its finally blocks release slots.
        async with asyncio.timeout(max(0.001, (req.maxTimeout or settings.BROWSER_TIMEOUT_MS) / 1000)):
            return await self._process_request(req, bypass_cookie_cache, browser_storage, require_cookies)

    async def _process_request(
        self,
        req: V1Request,
        bypass_cookie_cache: bool = False,
        browser_storage: Optional[Dict[str, Dict[str, Dict[str, str]]]] = None,
        require_cookies: bool = False,
    ) -> SolutionModel:
        """`browser_storage` is the request's session web storage (from apply_session()), restored
        into the browser tiers; it is never taken from the client."""
        if req.forceFallbackProxy:
            if req.get_proxy_url():
                raise RequestConfigError("tier4_proxy uses the fallback proxy pool and can't be combined with 'proxy'")
            if not fallback_proxy_pool.enabled:
                raise RequestConfigError("tier4_proxy needs FALLBACK_PROXY_URL or FALLBACK_PROXY_URLS to be configured")
        budget = RequestBudget(req.maxTimeout or settings.BROWSER_TIMEOUT_MS)
        url = req.url
        method = req.cmd.split(".")[-1].upper() if "." in req.cmd else "GET"

        await check_target_url_async(url)
        # The proxy is the real egress point, so it gets the same SSRF check as the URL.
        proxy_for_check = req.get_proxy_url()
        if proxy_for_check:
            await check_target_url_async(proxy_for_check, label="Proxy")

        # Dedup key: every field that can change the outcome, so differing requests never coalesce.
        fingerprint = {
            "method": method,
            "unsafe_request": uuid.uuid4().hex if method not in {"GET", "HEAD"} else None,
            "url": url,
            "postData": req.postData,
            "cookies": [(c.name, c.value, c.domain, c.path) for c in (req.cookies or [])],
            "headers": req.headers,
            "proxy": req.get_proxy_url(),
            "session": req.session,
            "userAgent": req.userAgent,
            "forceBrowser": req.forceBrowser,
            "fastTlsOnly": req.fastTlsOnly,
            "wait_selector": req.wait_selector,
            "wait_delay_ms": req.wait_delay_ms,
            "screenshot": bool(req.screenshot),
            "screenshot_full_page": req.screenshot_full_page,
            "screenshot_selector": req.screenshot_selector,
            "extract_records": req.extract_records,
            "maxTimeout": req.maxTimeout,
            "bypassCookieCache": bypass_cookie_cache,
            "requireCookies": require_cookies,
            "followMetaRefresh": req.follows_meta_refresh(),
            "forceFallbackProxy": req.forceFallbackProxy,
            "capture": req.debug_capture(),
            "disableMedia": req.disableMedia,
            "solveEmbeddedCaptchas": bool(req.solveEmbeddedCaptchas),
        }
        inflight_key = hashlib.sha256(
            json.dumps(fingerprint, sort_keys=True, default=str).encode()
        ).hexdigest()

        # After a shared failure, re-check so one waiter retries and the rest join it (no thundering herd).
        # Race-free because no await sits between the check and the install below.
        while True:
            existing = self._inflight.get(inflight_key)
            if existing is None:
                break
            logger.info(f"[HybridEngine] Coalescing duplicate concurrent solve for {url}...")
            try:
                return await asyncio.shield(existing)
            except asyncio.CancelledError:
                # The owner was cancelled (its client went away or its own timeout fired), which
                # says nothing about this request: retry, unless this task itself is being cancelled.
                task = asyncio.current_task()
                if existing.cancelled() and not (task and task.cancelling()):
                    continue
                raise
            except Exception:
                continue

        loop = asyncio.get_running_loop()
        future = loop.create_future()
        self._inflight[inflight_key] = future

        try:
            res = await self._do_process_request(req, budget, url, method, bypass_cookie_cache, browser_storage, require_cookies)
            _cap_response_body(res)
            await self._record_history(url, budget, solution=res)
            if not future.done():
                future.set_result(res)
            return res
        except asyncio.CancelledError:
            await self._record_history(url, budget, failure=asyncio.CancelledError())
            # A cancelled owner task must still release any waiters shielded
            # onto this future via asyncio.shield(existing) above - otherwise
            # they block forever on a future nothing will ever resolve.
            if not future.done():
                future.cancel()
            raise
        except Exception as e:
            await self._record_history(url, budget, failure=e)
            if not future.done():
                future.set_exception(e)
                # Mark retrieved so asyncio doesn't warn when no waiter awaited it.
                future.exception()
            raise e
        finally:
            # A waiter's retry may have replaced our future; don't pop theirs.
            if self._inflight.get(inflight_key) is future:
                self._inflight.pop(inflight_key, None)

    async def _do_process_request(self, req: V1Request, *args, **kwargs) -> SolutionModel:
        # A request carrying the caller's credentials may be looking at a signed-in page, so its
        # failures are never snapshotted (app/failure_snapshots.py).
        private_request = bool(req.session or req.cookies or any(
            str(k).lower() in {"authorization", "cookie"} for k in (req.headers or {})
        ))
        with snapshots_allowed(not private_request):
            return await self._solve_tiers(req, *args, **kwargs)

    async def _solve_tiers(
        self,
        req: V1Request,
        budget: RequestBudget,
        url: str,
        method: str,
        bypass_cookie_cache: bool = False,
        browser_storage: Optional[Dict[str, Dict[str, Dict[str, str]]]] = None,
        require_cookies: bool = False,
    ) -> SolutionModel:
        proxy_url = req.get_proxy_url()
        private_request = bool(req.session or req.cookies or any(
            str(k).lower() in {"authorization", "cookie"} for k in (req.headers or {})
        ))
        authorization = any(str(k).lower() == "authorization" for k in (req.headers or {}))
        safe_method = method in {"GET", "HEAD"}
        require_cookies = require_cookies and method == "GET" and not private_request and not req.fastTlsOnly
        share_cache = not (private_request or bypass_cookie_cache or getattr(req, "skip_cache", False))

        combined_cookies: List[CookieModel] = []
        cached_cookies = []
        cached_ua: Optional[str] = None
        if share_cache:
            # Only cookies earned over this request's own route: clearance is bound to the egress IP.
            cached_cookies, cached_ua = await cookie_cache.get_cookies_with_user_agent_async(url, proxy=proxy_url)
            metrics.record_cookie_cache_lookup(hit=bool(cached_cookies))

        # Same identity as cookie_cache._cookie_key: same-name cookies on other paths are distinct.
        def _cookie_identity(c: CookieModel):
            return ((c.domain or "").lstrip(".").lower(), c.path or "/", c.name)

        input_cookie_ids = set()
        if req.cookies:
            for c in req.cookies:
                combined_cookies.append(c)
                input_cookie_ids.add(_cookie_identity(c))

        # Cookie headers supplied by proxy/API clients also need to survive browser escalation.
        raw_cookie = next((v for k, v in (req.headers or {}).items() if str(k).lower() == "cookie"), "")
        if raw_cookie:
            imported = SimpleCookie()
            try:
                imported.load(raw_cookie)
            except Exception as exc:
                raise RequestConfigError("Invalid Cookie header") from exc
            for name, morsel in imported.items():
                c = CookieModel(name=name, value=morsel.value, domain=urlsplit(url).hostname, path="/")
                if _cookie_identity(c) not in input_cookie_ids:
                    combined_cookies.append(c)
                    input_cookie_ids.add(_cookie_identity(c))

        had_cache = False
        for cc in cached_cookies:
            if _cookie_identity(cc) not in input_cookie_ids:
                combined_cookies.append(cc)
                had_cache = True

        if cached_cookies:
            logger.info(f"[HybridEngine] Merged {len(cached_cookies)} cached cookie(s) for domain '{cookie_cache._normalize_domain(url)}'")

        # Clearance cookies only validate with the UA that earned them, so Tier 2 replays with it.
        fast_tls_ua = req.userAgent
        if not fast_tls_ua and had_cache and fast_tls_engine.is_compatible_user_agent(cached_ua):
            fast_tls_ua = cached_ua

        # Set when Tier 1 already met a verdict on the egress IP, which a browser from that IP can't change.
        tier1_ip_block: Optional[str] = None

        # Tiers 1 and 2
        if settings.ENABLE_FAST_TLS and not req.forceBrowser:
            tls_timeout = max(0.001, min(10, budget.remaining_s))
            logger.info(f"[HybridEngine] Level 1/2 Fast TLS: Attempting direct HTTP request (timeout={tls_timeout}s, remaining_budget={budget.remaining_s:.1f}s)...")
            
            is_cf_challenge, solution = await fast_tls_engine.request(
                url=url,
                method=method,
                post_data=req.postData,
                cookies=combined_cookies,
                headers=req.headers,
                proxy=proxy_url,
                timeout=tls_timeout,
                user_agent=fast_tls_ua,
                session_id=req.session,
                follow_meta_refresh=req.follows_meta_refresh(),
            )

            if solution and any(str(k).lower() == "proxy-status" and re.search(r"\bSolverr\s*;\s*error=", str(v), re.I) for k, v in (solution.headers or {}).items()):
                raise RuntimeError("Upstream Solverr proxy failed; refusing to accept its error as target content")

            # A transport failure says nothing about whether the server committed a POST.
            # Only an explicit provider rejection can authorize a browser submission.
            if not safe_method:
                if solution is None:
                    raise RuntimeError(f"{method} result is ambiguous; refusing automatic replay")
                if solution.http_redirected and is_cf_challenge:
                    raise RuntimeError("POST followed a redirect before a follow-up challenge; refusing automatic replay")
                from app.solver.browser import challenge_from_headers, detect_challenge, is_challenge_wall
                title_match = re.search(r"<title[^>]*>(.*?)</title>", solution.response or "", re.I | re.S)
                title = title_match.group(1) if title_match else ""
                challenge = detect_challenge(title, solution.response or "", True, solution.headers, solution.status)
                rejected = (
                    solution.status in {403, 429, 503} or bool(challenge_from_headers(solution.headers, solution.status))
                ) and is_challenge_wall(challenge, title, solution.response or "", solution.status, solution.headers)
                if not rejected:
                    is_cf_challenge = False

            is_valid_http_response = (
                not safe_method or solution.status < 400
                or solution.status in (400, 401, 404, 405, 410, 422)
                or (solution.status == 429 and not settings.ESCALATE_HTTP_429)
            ) if solution else False
            needs_handoff = bool(
                require_cookies and solution and 200 <= solution.status < 300
                and not usable_cookies(solution.cookies or combined_cookies, url)
                and not is_prowlarr_ping(url, solution)
            )
            if not is_cf_challenge and solution and is_valid_http_response and not needs_handoff:
                elapsed_ms = budget.elapsed_ms
                tier_name = "tier2_cache" if had_cache else "tier1_fast_tls"
                if had_cache:
                    metrics.record_cache(elapsed_ms)
                else:
                    metrics.record_fast(elapsed_ms)
                logger.info(f"[HybridEngine] Level 1/2 Fast TLS SUCCESS in {elapsed_ms:.1f}ms | Status: {solution.status}")
                solution.tier = tier_name

                if not solution.cookies and combined_cookies:
                    solution.cookies = list(combined_cookies)

                if solution.cookies and share_cache:
                    await cookie_cache.set_cookies_async(url, solution.cookies, user_agent=solution.userAgent, proxy=proxy_url)
                event_broadcaster.emit("solve", {
                    "url": url,
                    "tier": tier_name,
                    "status": solution.status,
                    "duration_ms": round(elapsed_ms, 1),
                    "cookies_count": len(solution.cookies) if solution.cookies else 0
                })
                return solution

            if req.fastTlsOnly:
                elapsed_ms = budget.elapsed_ms
                if solution:
                    tier_name = "tier2_cache" if had_cache else "tier1_fast_tls"
                    if had_cache:
                        metrics.record_cache(elapsed_ms)
                    else:
                        metrics.record_fast(elapsed_ms)
                    logger.info(f"[HybridEngine] fastTlsOnly=True requested. Returning {tier_name} solution without browser escalation.")
                    solution.tier = tier_name
                    if not solution.cookies and combined_cookies:
                        solution.cookies = list(combined_cookies)
                    if solution.cookies and share_cache:
                        await cookie_cache.set_cookies_async(url, solution.cookies, user_agent=solution.userAgent, proxy=proxy_url)
                    event_broadcaster.emit("solve", {
                        "url": url,
                        "tier": tier_name,
                        "status": solution.status,
                        "duration_ms": round(elapsed_ms, 1),
                        "cookies_count": len(solution.cookies) if solution.cookies else 0
                    })
                    return solution
                else:
                    metrics.record_failure()
                    event_broadcaster.emit("solve_error", {"url": url, "error": "Fast TLS path failed"})
                    raise RuntimeError(f"Fast TLS path failed for {url}")

            # Google's /sorry/ page is a reCAPTCHA only a paid solver could clear from this IP.
            if solution and is_google_sorry_url(solution.url) and not captcha_solver.enabled:
                tier1_ip_block = "google"

            if is_cf_challenge:
                logger.info(f"[HybridEngine] Fast TLS detected WAF challenge (Status: {solution.status if solution else 'N/A'}). Escalating to Level 3 Stealth Browser...")
            else:
                status_str = str(solution.status) if solution else "No response"
                logger.info(f"[HybridEngine] Fast TLS path incomplete (Status: {status_str}). Escalating to Level 3 Stealth Browser...")
        else:
            reason = "forceBrowser=True requested" if req.forceBrowser else "ENABLE_FAST_TLS=false"
            logger.info(f"[HybridEngine] Skipping Level 1/2 Fast TLS ({reason}). Proceeding directly to Level 3 Stealth Browser...")

        # Browser headers are not a supported Authorization transport; never drop it silently.
        if authorization:
            raise RequestConfigError("Browser escalation with Authorization is unsupported; use cookies or the HTTP tier")

        # Tier 3
        if budget.is_expired:
            raise TimeoutError(f"Request timeout budget exhausted ({budget.elapsed_ms:.0f}ms elapsed)")

        def _browser_kwargs(proxy: Optional[str], timeout_ms: int) -> Dict[str, Any]:
            return dict(
                url=url,
                method=method,
                post_data=req.postData,
                cookies=combined_cookies,
                proxy={"url": proxy} if proxy else None,
                timeout_ms=timeout_ms,
                user_agent=req.userAgent,
                headers=req.headers,
                wait_selector=req.wait_selector,
                wait_delay_ms=req.wait_delay_ms,
                capture_screenshot=bool(req.screenshot or req.screenshot_selector or req.screenshot_full_page),
                screenshot_full_page=req.screenshot_full_page,
                screenshot_selector=req.screenshot_selector,
                extract_records=req.extract_records,
                follow_meta_refresh=req.follows_meta_refresh(),
                browser_storage=browser_storage,
                capture_storage=bool(req.session),
                debug_capture=req.debug_capture(),
                disable_media=bool(req.disableMedia),
                solve_embedded_captchas=bool(req.solveEmbeddedCaptchas),
            )

        if req.forceFallbackProxy:
            if private_request:
                raise RequestConfigError(
                    "forceFallbackProxy is unsupported for requests with caller cookies, sessions, or credentials"
                )
            logger.info("[HybridEngine] forceFallbackProxy=True requested. Going straight to Tier 4 Fallback Proxy...")
            return await self._solve_via_fallback_proxies(url, budget, _browser_kwargs, share_cache, TimeoutError("Request timeout budget exhausted before a Tier 4 attempt"), allow_retry=safe_method, require_cookies=require_cookies)

        can_fallback = safe_method and fallback_proxy_pool.enabled and not proxy_url and not private_request
        # Reserve a real Tier 4 window instead of handing Tier 3 the whole deadline.
        reserve_ms = min(10000, int(budget.remaining_ms * 0.30)) if can_fallback else 0
        direct_timeout_ms = max(1, budget.remaining_ms - reserve_ms)
        try:
            if tier1_ip_block:
                logger.info(f"[HybridEngine] {tier1_ip_block} refused this IP at Tier 1; skipping the same-IP browser solve.")
                raise ChallengeNotSolvedError(tier1_ip_block, IP_BLOCKED_REASON, ip_blocked=True)
            solution = await asyncio.wait_for(
                browser_pool.solve(**_browser_kwargs(proxy_url, direct_timeout_ms)), direct_timeout_ms / 1000
            )

            if require_cookies and not usable_cookies(solution.cookies, url):
                raise RequestConfigError("FlareSolverr cookie handoff failed: no usable cookies returned by the browser")
            elapsed_ms = budget.elapsed_ms
            metrics.record_browser(elapsed_ms, solution.challengeType)
            logger.info(f"[HybridEngine] Level 3 Stealth Browser SUCCESS in {elapsed_ms:.1f}ms | Status: {solution.status} | Challenge: {solution.challengeType or 'none'}")
            solution.tier = "tier3_stealth_browser"

            if solution.cookies and share_cache:
                await cookie_cache.set_cookies_async(url, solution.cookies, user_agent=solution.userAgent, proxy=proxy_url)

            event_broadcaster.emit("solve", {
                "url": url,
                "tier": "tier3_stealth_browser",
                "status": solution.status,
                "challenge": solution.challengeType or "none",
                "duration_ms": round(elapsed_ms, 1),
                "cookies_count": len(solution.cookies) if solution.cookies else 0
            })

            return solution

        except Exception as e:
            if isinstance(e, (asyncio.TimeoutError, TimeoutError)):
                metrics.record_timeout()
            # Tier 4: retry through the fallback proxy pool, unless the caller chose its own proxy.
            if can_fallback and not isinstance(e, RequestConfigError) and not budget.is_expired and budget.remaining_s >= 2.0:
                logger.warning(f"[HybridEngine] Level 3 direct solve failed ({e}). Escalating to Tier 4 Fallback Proxy (remaining budget: {budget.remaining_s:.1f}s)...")
                return await self._solve_via_fallback_proxies(url, budget, _browser_kwargs, share_cache, e, require_cookies=require_cookies)

            metrics.record_failure()
            event_broadcaster.emit("solve_error", {"url": url, "error": sanitize_proxy_url(str(e))})
            logger.error(f"[HybridEngine] Level 3 Stealth Browser solve FAILED for {url}: {type(e).__name__} - {e}")
            raise e

    async def _solve_via_fallback_proxies(self, url: str, budget: RequestBudget, browser_kwargs, share_cache: bool, last_error: BaseException,
                                          allow_retry: bool = True, require_cookies: bool = False) -> SolutionModel:
        """Tier 4: a fresh Camoufox through each pooled fallback proxy in turn while the budget lasts."""
        if not fallback_proxy_pool.enabled:
            metrics.record_failure()
            raise ValueError("No fallback proxy is configured (FALLBACK_PROXY_URL / FALLBACK_PROXY_URLS)")
        tried: List[str] = []
        attempts = min(len(fallback_proxy_pool), settings.FALLBACK_PROXY_MAX_ATTEMPTS) if allow_retry else 1
        while len(tried) < attempts and not budget.is_expired and budget.remaining_s >= 2.0:
            fallback_proxy = fallback_proxy_pool.pick(exclude=tried)
            if fallback_proxy is None:
                break
            tried.append(fallback_proxy)
            logger.info(f"[HybridEngine] Tier 4 attempt {len(tried)}/{attempts} via {sanitize_proxy_url(fallback_proxy)} (remaining budget: {budget.remaining_s:.1f}s)")
            try:
                # Inside the try: one misconfigured or unresolvable proxy must not end the whole Tier 4 rotation.
                await check_target_url_async(fallback_proxy, label="Fallback proxy")
                attempt_ms = max(1, budget.remaining_ms)
                solution = await asyncio.wait_for(browser_pool.solve(**browser_kwargs(fallback_proxy, attempt_ms)), attempt_ms / 1000)
            except Exception as fallback_err:
                fallback_proxy_pool.report(fallback_proxy, ok=False)
                logger.warning(f"[HybridEngine] Tier 4 Fallback Proxy attempt via {sanitize_proxy_url(fallback_proxy)} failed for {url}: {type(fallback_err).__name__} - {fallback_err}")
                last_error = fallback_err
                continue
            if require_cookies and not usable_cookies(solution.cookies, url):
                raise RequestConfigError("FlareSolverr cookie handoff failed: no usable cookies returned by the fallback browser")
            fallback_proxy_pool.report(fallback_proxy, ok=True)
            elapsed_ms = budget.elapsed_ms
            metrics.record_fallback_proxy(elapsed_ms)
            logger.info(f"[HybridEngine] Tier 4 Fallback Proxy SUCCESS in {elapsed_ms:.1f}ms | Status: {solution.status}")
            solution.tier = "tier4_fallback_proxy"
            if solution.cookies and share_cache:
                # Earned through the fallback proxy, so replaying them direct would never validate.
                await cookie_cache.set_cookies_async(url, solution.cookies, user_agent=solution.userAgent, proxy=fallback_proxy)
            event_broadcaster.emit("solve", {
                "url": url,
                "tier": "tier4_fallback_proxy",
                "status": solution.status,
                "duration_ms": round(elapsed_ms, 1),
                "cookies_count": len(solution.cookies) if solution.cookies else 0
            })
            return solution

        logger.error(f"[HybridEngine] Tier 4 Fallback Proxy solve also FAILED for {url}: {last_error}")
        metrics.record_failure()
        event_broadcaster.emit("solve_error", {"url": url, "error": sanitize_proxy_url(str(last_error))})
        raise last_error

solver_engine = HybridSolverEngine()
