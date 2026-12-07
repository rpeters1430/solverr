import time
import asyncio
import re
import logging
from typing import Dict, Any, Optional
from urllib.parse import unquote
from fastapi import APIRouter, HTTPException, Request as FastAPIRequest, Response
from fastapi.responses import JSONResponse
from app.models.flaresolverr import (
    AsyncBatchScrapeRequest,
    AsyncJobAccepted,
    AsyncScrapeRequest,
    BatchScrapeItemResult,
    BatchScrapeRequest,
    BatchScrapeResponse,
    ScrapeRequest,
    ScrapeResponse,
    V1Request,
    V1Response,
)
from app.solver.engine import RequestConfigError, solver_engine
from app.content_format import convert_content
from app.solver.sessions import apply_session, persist_session, session_manager
from app.config import settings
from app.logging_config import sanitize_proxy_url, get_request_id
from app.security import check_target_url_async, SSRFBlockedError
from app.solver.browser import ChallengeNotSolvedError
from app.jobs import JobError, TooManyJobsError, job_manager

try:
    from bs4 import BeautifulSoup
    BS4_AVAILABLE = True
except ImportError:
    BS4_AVAILABLE = False

logger = logging.getLogger("solverr.api.flaresolverr")
router = APIRouter()

async def _solve_with_session(req: V1Request, require_cookies: bool = False):
    # Session IO, solving and persistence share the client's original maxTimeout.
    async with asyncio.timeout(max(0.001, (req.maxTimeout or settings.BROWSER_TIMEOUT_MS) / 1000)):
        storage = await apply_session(req)
        options = {"require_cookies": True} if require_cookies else {}
        solution = await solver_engine.process_request(req, browser_storage=storage, **options)
        await persist_session(req, solution)
        return solution


def _extract_data(html: str, rules: Dict[str, str]) -> Dict[str, Any]:
    """Helper to extract data from HTML via CSS selectors or regex patterns."""
    extracted = {}
    if not html or not rules:
        return extracted

    soup = BeautifulSoup(html, "html.parser") if BS4_AVAILABLE else None

    for key, rule in rules.items():
        try:
            if rule.startswith("regex:"):
                pattern = rule[6:]
                match = re.search(pattern, html, re.DOTALL)
                extracted[key] = match.group(1) if match and match.groups() else (match.group(0) if match else None)
            elif soup:
                if "@" in rule:
                    sel, attr = rule.split("@", 1)
                    elem = soup.select_one(sel.strip())
                    extracted[key] = elem.get(attr.strip()) if elem else None
                elif rule.endswith("[]"):
                    sel = rule[:-2].strip()
                    elems = soup.select(sel)
                    extracted[key] = [e.get_text(strip=True) for e in elems]
                else:
                    elem = soup.select_one(rule.strip())
                    extracted[key] = elem.get_text(strip=True) if elem else None
        except Exception as e:
            logger.debug(f"[Extractor] Error extracting key '{key}': {e}")
            extracted[key] = None

    return extracted

@router.post("/v1", response_model=V1Response)
@router.post("/v2", response_model=V1Response)
async def flaresolverr_api(req: V1Request):
    start_ts = int(time.time() * 1000)
    cmd = req.cmd.lower() if req.cmd else ""

    raw_proxy = req.get_proxy_url()
    proxy_str = sanitize_proxy_url(raw_proxy) if raw_proxy else None

    extra_opts = []
    if req.session:
        extra_opts.append(f"session='{req.session}'")
    if proxy_str:
        extra_opts.append(f"proxy='{proxy_str}'")
    if req.forceBrowser:
        extra_opts.append("forceBrowser=True")
    if req.maxTimeout:
        extra_opts.append(f"maxTimeout={req.maxTimeout}ms")
    
    opts_desc = f" ({', '.join(extra_opts)})" if extra_opts else ""
    logger.info(f"FlareSolverr Command -> '{cmd}' | Target: '{req.url}'{opts_desc}")

    if cmd in ["request.get", "request.post"]:
        if not req.url:
            logger.warning("Rejecting request: Parameter 'url' is required")
            return V1Response(
                status="error",
                message="Error: Parameter 'url' is required for request commands",
                startTimestamp=start_ts,
                endTimestamp=int(time.time() * 1000),
                version=settings.VERSION,
            )
        
        try:
            solution = await _solve_with_session(req, require_cookies=settings.FLARESOLVERR_COOKIE_FALLBACK and cmd == "request.get")

            if req.returnOnlyCookies:
                solution.response = ""
                solution.headers = {}

            elapsed_ms = int(time.time() * 1000) - start_ts
            cookie_count = len(solution.cookies) if solution.cookies else 0
            logger.info(f"Solve completed in {elapsed_ms}ms -> Status: {solution.status}, Cookies: {cookie_count}")

            return V1Response(
                status="ok",
                message="Challenge solved!",
                startTimestamp=start_ts,
                endTimestamp=int(time.time() * 1000),
                version=settings.VERSION,
                solution=solution
            )

        except Exception as e:
            elapsed_ms = int(time.time() * 1000) - start_ts
            logger.error(f"Solve request failed after {elapsed_ms}ms for {req.url}: {type(e).__name__} - {str(e)}", exc_info=True)
            # Exception text can carry proxy credentials; clients get only the request_id,
            # plus the reason when it's an unsolved challenge (whose text we compose ourselves).
            if isinstance(e, ChallengeNotSolvedError):
                detail = f"Error solving the challenge: {e}"
            elif isinstance(e, SSRFBlockedError):
                detail = f"SSRF validation failed: {e}"
            elif isinstance(e, TimeoutError):
                detail = "Error: request maxTimeout exhausted (including session setup and browser queue)"
            elif isinstance(e, RequestConfigError):
                detail = f"Error: {e}"
            else:
                detail = "Error solving request"
            return V1Response(
                status="error",
                message=f"{detail} (request_id: {get_request_id()})",
                startTimestamp=start_ts,
                endTimestamp=int(time.time() * 1000),
                version=settings.VERSION
            )

    elif cmd == "sessions.create":
        proxy_url = req.get_proxy_url()
        if proxy_url:
            try:
                await check_target_url_async(proxy_url, label="Proxy")
            except SSRFBlockedError as exc:
                return V1Response(
                    status="error",
                    message=f"SSRF validation failed: {exc}",
                    startTimestamp=start_ts,
                    endTimestamp=int(time.time() * 1000),
                    version=settings.VERSION,
                )
        sid = await session_manager.create_session_async(session_id=req.session, proxy=proxy_url, ttl=req.session_ttl or (req.session_ttl_minutes or 0) * 60 or 7200)
        return V1Response(
            status="ok",
            message=f"Session created with ID: {sid}",
            startTimestamp=start_ts,
            endTimestamp=int(time.time() * 1000),
            version=settings.VERSION,
            session=sid
        )

    elif cmd == "sessions.destroy":
        if not req.session:
            return V1Response(
                status="error",
                message="Error: Parameter 'session' is required for sessions.destroy",
                startTimestamp=start_ts,
                endTimestamp=int(time.time() * 1000),
                version=settings.VERSION,
            )
        
        success = await session_manager.destroy_session_async(req.session)
        msg = f"Session '{req.session}' destroyed" if success else f"Session '{req.session}' not found"
        return V1Response(
            status="ok" if success else "error",
            message=msg,
            startTimestamp=start_ts,
            endTimestamp=int(time.time() * 1000),
            version=settings.VERSION
        )

    elif cmd == "sessions.list":
        active_sessions = await session_manager.list_sessions_async()
        return V1Response(
            status="ok",
            message="Active sessions retrieved",
            startTimestamp=start_ts,
            endTimestamp=int(time.time() * 1000),
            version=settings.VERSION,
            sessions=active_sessions
        )

    else:
        return V1Response(
            status="error",
            message=f"Unknown command '{req.cmd}'",
            startTimestamp=start_ts,
            endTimestamp=int(time.time() * 1000),
            version=settings.VERSION
        )

async def _execute_scrape(req: ScrapeRequest) -> ScrapeResponse:
    """Shared scrape execution used by both /scrape and /scrape/batch."""
    start_ts = time.time()
    v1_req = req.to_v1_request()
    solution = await _solve_with_session(v1_req)
    duration_ms = round((time.time() - start_ts) * 1000, 2)
    tier_used = solution.tier or "tier1_fast_tls"

    extracted = None
    if solution.extracted is not None:
        extracted = solution.extracted
    elif req.extract_rules and solution.response:
        extracted = _extract_data(solution.response, req.extract_rules)

    return ScrapeResponse(
        status="ok",
        url=solution.url,
        http_status=solution.status,
        tier_used=tier_used,
        duration_ms=duration_ms,
        cookies=solution.cookies,
        headers=solution.headers,
        content=convert_content(solution.response, solution.headers.get("content-type", ""), req.format),
        extracted=extracted,
        screenshot=solution.screenshot,
        debug=solution.debug,
    )


@router.post("/scrape", response_model=ScrapeResponse)
async def native_scrape_api(req: ScrapeRequest):
    """Native scrape API with tier overrides, selector waiting, extraction rules, and screenshots."""
    try:
        return await _execute_scrape(req)
    except SSRFBlockedError as e:
        logger.warning(f"[ScrapeAPI] SSRF validation blocked for {req.url}: {e}")
        raise HTTPException(status_code=400, detail=f"SSRF validation failed: {e}")
    except RequestConfigError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except TimeoutError:
        logger.warning(f"[ScrapeAPI] Scrape timed out for {req.url}")
        raise HTTPException(status_code=504, detail=f"Request maxTimeout exhausted (request_id: {get_request_id()})")
    except Exception as e:
        logger.error(f"[ScrapeAPI] Scrape failed for {req.url}: {e}", exc_info=True)
        detail = f"Scrape failed: {e}" if isinstance(e, ChallengeNotSolvedError) else "Scrape failed"
        raise HTTPException(status_code=500, detail=f"{detail} (request_id: {get_request_id()})")


@router.post("/scrape/batch", response_model=BatchScrapeResponse)
async def batch_scrape_api(req: BatchScrapeRequest):
    """Scrape multiple URLs with bounded concurrency and per-item error isolation."""
    return await _execute_batch(req)


async def _execute_batch(req: BatchScrapeRequest) -> BatchScrapeResponse:
    start_ts = time.time()
    semaphore = asyncio.Semaphore(req.concurrency)

    async def _run_one(target_url: str) -> BatchScrapeItemResult:
        async with semaphore:
            try:
                res = await _execute_scrape(req.to_scrape_request(target_url))
                return BatchScrapeItemResult(url=target_url, status="ok", result=res)
            except SSRFBlockedError as e:
                logger.warning(f"[BatchScrapeAPI] SSRF validation blocked for {target_url}: {e}")
                return BatchScrapeItemResult(url=target_url, status="error", error=f"SSRF validation failed: {e}")
            except RequestConfigError as e:
                return BatchScrapeItemResult(url=target_url, status="error", error=str(e))
            except ChallengeNotSolvedError as e:
                return BatchScrapeItemResult(url=target_url, status="error", error=f"Scrape failed: {e}")
            except TimeoutError:
                return BatchScrapeItemResult(url=target_url, status="error", error="Request maxTimeout exhausted")
            except Exception as e:
                logger.error(f"[BatchScrapeAPI] Scrape failed for {target_url}: {e}", exc_info=True)
                return BatchScrapeItemResult(
                    url=target_url,
                    status="error",
                    error=f"Scrape failed (request_id: {get_request_id()})",
                )

    results = await asyncio.gather(*(_run_one(u) for u in req.urls))
    succeeded = sum(1 for r in results if r.status == "ok")
    failed = len(results) - succeeded
    duration_ms = round((time.time() - start_ts) * 1000, 2)
    return BatchScrapeResponse(
        status="ok",
        total=len(results),
        succeeded=succeeded,
        failed=failed,
        duration_ms=duration_ms,
        results=list(results),
    )


async def _scrape_for_job(req: ScrapeRequest) -> ScrapeResponse:
    """/scrape's error mapping, as JobErrors carrying the status code /scrape would have answered."""
    try:
        return await _execute_scrape(req)
    except SSRFBlockedError as e:
        raise JobError(f"SSRF validation failed: {e}", 400) from e
    except RequestConfigError as e:
        raise JobError(str(e), 400) from e
    except ChallengeNotSolvedError as e:
        raise JobError(f"Scrape failed: {e}", 500) from e
    except TimeoutError as e:
        raise JobError("Request maxTimeout exhausted", 504) from e


def _job_accepted(job) -> JSONResponse:
    body = AsyncJobAccepted(job_id=job.id, status=job.status, status_url=f"/jobs/{job.id}")
    return JSONResponse(status_code=202, content=body.model_dump(), headers={"Location": body.status_url})


async def _submit_job(kind: str, url: Optional[str], run, webhook_url: Optional[str]) -> JSONResponse:
    try:
        job = await job_manager.submit(kind, url, run, webhook_url=webhook_url)
    except SSRFBlockedError as e:
        raise HTTPException(status_code=400, detail=f"webhook_url rejected: {e}")
    except TooManyJobsError as e:
        raise HTTPException(status_code=429, detail=str(e))
    return _job_accepted(job)


@router.post("/scrape/async", status_code=202, response_model=AsyncJobAccepted)
async def async_scrape_api(req: AsyncScrapeRequest):
    """Run a /scrape request in the background; poll GET /jobs/{job_id} or wait for webhook_url."""
    return await _submit_job("scrape", req.url, lambda: _scrape_for_job(req), req.webhook_url)


@router.post("/scrape/batch/async", status_code=202, response_model=AsyncJobAccepted)
async def async_batch_scrape_api(req: AsyncBatchScrapeRequest):
    """Run a /scrape/batch request in the background; poll GET /jobs/{job_id} or wait for webhook_url."""
    return await _submit_job("batch", None, lambda: _execute_batch(req), req.webhook_url)


@router.get("/jobs")
async def list_jobs(limit: int = 50):
    """This process's recent jobs, without their results."""
    return {"jobs": job_manager.list(max(1, min(limit, 500)))}


@router.get("/jobs/{job_id}")
async def get_job(job_id: str):
    job = await asyncio.to_thread(job_manager.get, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found (unknown, or expired after ASYNC_JOB_TTL_SECONDS)")
    return job


@router.delete("/jobs/{job_id}")
async def cancel_job(job_id: str):
    status = await job_manager.cancel(job_id)
    if status is None:
        if await asyncio.to_thread(job_manager.get, job_id):
            raise HTTPException(status_code=409, detail="Job is not running in this replica; it can only be cancelled where it runs")
        raise HTTPException(status_code=404, detail="Job not found")
    return {"job_id": job_id, "status": status}


def _extract_proxy_target_url(raw_query: str, fallback_url: Optional[str]) -> str:
    """Extract `url=` from the raw query string without truncating unescaped '&' in the target,
    while stripping trailing `/proxy` control parameters (`session`, `proxy`)."""
    match = re.search(r"(?:^|&)url=", raw_query)
    if not match:
        return fallback_url or ""
    target = raw_query[match.end():]
    while True:
        stripped = re.sub(r"&(?:session|proxy)=[^&]*$", "", target)
        if stripped == target:
            break
        target = stripped
    if "%" in target:
        target = unquote(target)
    return target


@router.get("/proxy")
@router.post("/proxy")
async def transparent_proxy(
    request: FastAPIRequest,
    url: Optional[str] = None,
    session: Optional[str] = None,
    proxy: Optional[str] = None,
):
    """Transparent proxy: solves the target through the tiered engine and returns its response."""
    cmd = f"request.{request.method.lower()}"
    # The target often has its own unescaped "&" query, which query_params would truncate.
    target_url = _extract_proxy_target_url(str(request.url.query), url)

    if not target_url:
        raise HTTPException(status_code=400, detail="Missing target 'url' parameter")

    body = await request.body()
    try:
        post_data = body.decode("utf-8") if body else None
    except UnicodeDecodeError:
        # postData is text end to end (Tier 1 body, the browser's form submit); say so instead of a 500.
        raise HTTPException(status_code=400, detail="Request body must be UTF-8 text; binary bodies are not supported")

    # Forward session and proxy if specified via query or custom headers
    resolved_session = session or request.headers.get("x-solverr-session") or request.query_params.get("session")
    resolved_proxy = proxy or request.headers.get("x-solverr-proxy") or request.query_params.get("proxy")

    # These describe the caller-to-Solverr hop, not the outbound request.
    _HOP_BY_HOP_HEADERS = {
        "host", "connection", "content-length", "transfer-encoding",
        "keep-alive", "proxy-authenticate", "proxy-authorization",
        "te", "trailer", "upgrade", "accept-encoding", "x-api-key",
        "x-solverr-session", "x-solverr-proxy",
    }
    forward_headers = {
        k: v for k, v in request.headers.items()
        if k.lower() not in _HOP_BY_HOP_HEADERS
    }

    v1_req = V1Request(
        cmd=cmd,
        url=target_url,
        postData=post_data,
        headers=forward_headers,
        session=resolved_session,
        proxy=resolved_proxy
    )

    try:
        solution = await _solve_with_session(v1_req)
        media_type = solution.headers.get("content-type", "text/html")
        if ";" in media_type:
            media_type = media_type.split(";")[0].strip()
        status_code = solution.status if (isinstance(solution.status, int) and 100 <= solution.status <= 599) else 502
        response = Response(
            content=solution.response,
            status_code=status_code,
            media_type=media_type
        )
        # Lets the caller (Prowlarr, Jackett...) honour the site's own back-off.
        retry_after = next((v for k, v in solution.headers.items() if k.lower() == "retry-after"), None)
        if retry_after and status_code in (429, 503):
            response.headers["Retry-After"] = retry_after
        if solution.cookies:
            for c in solution.cookies:
                clean_dom = c.domain.lstrip(".") if c.domain else None
                try:
                    response.set_cookie(
                        key=c.name,
                        value=c.value,
                        domain=clean_dom,
                        path=c.path or "/",
                        httponly=bool(c.httpOnly),
                        secure=bool(c.secure)
                    )
                except Exception:
                    pass
        return response
    except SSRFBlockedError as e:
        logger.warning(f"[ProxyAPI] SSRF validation blocked for '{target_url}': {e}")
        raise HTTPException(status_code=400, detail=f"SSRF validation failed: {e}")
    except Exception as e:
        logger.error(f"[ProxyAPI] Proxy error solving '{target_url}': {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Proxy error solving target url (request_id: {get_request_id()})")
