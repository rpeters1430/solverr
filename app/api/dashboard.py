import asyncio
import os
import re
import psutil
import logging
from typing import Optional
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import PlainTextResponse, JSONResponse, Response
from app.models.flaresolverr import TestRequestModel, V1Request
from app.solver.engine import RequestConfigError, metrics, solver_engine
from app.solver.cache import cookie_cache
from app.solver.sessions import session_manager
from app.solver.fast_tls import fast_tls_engine
from app.solver.proxy_pool import fallback_proxy_pool
from app.config import settings
from app.logging_config import get_request_id
from app.security import SSRFBlockedError
from app.history import request_history
from app.failure_snapshots import failure_snapshots

logger = logging.getLogger("solverr.api.dashboard")
router = APIRouter()

@router.get("/history")
async def get_history(limit: int = Query(100, ge=1, le=500), domain: Optional[str] = None,
                      outcome: Optional[str] = None, tier: Optional[str] = None,
                      hours: int = Query(24, ge=1, le=168)):
    return {"requests": await request_history.recent(limit, domain, outcome, tier, hours)}

@router.get("/history/summary")
async def get_history_summary(domain: Optional[str] = None, outcome: Optional[str] = None,
                              tier: Optional[str] = None, hours: int = Query(24, ge=1, le=168)):
    return await request_history.summary(domain, outcome, tier, hours)

# Snapshot HTML is a third-party page: served as inert text, never rendered on the dashboard's origin.
_INERT_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox; default-src 'none'",
    "Cache-Control": "no-store",
}


@router.get("/snapshots")
async def list_snapshots(limit: int = Query(50, ge=1, le=500)):
    return {
        "enabled": settings.FAILURE_SNAPSHOTS_ENABLED,
        "snapshots": await asyncio.to_thread(failure_snapshots.list, limit),
    }


@router.get("/snapshots/{snapshot_id}")
async def get_snapshot(snapshot_id: str):
    meta = await asyncio.to_thread(failure_snapshots.get, snapshot_id)
    if not meta:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return meta


@router.get("/snapshots/{snapshot_id}/html")
async def get_snapshot_html(snapshot_id: str):
    html = await asyncio.to_thread(failure_snapshots.html, snapshot_id)
    if html is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return PlainTextResponse(html, headers=_INERT_HEADERS)


@router.get("/snapshots/{snapshot_id}/screenshot")
async def get_snapshot_screenshot(snapshot_id: str):
    image = await asyncio.to_thread(failure_snapshots.screenshot, snapshot_id)
    if image is None:
        raise HTTPException(status_code=404, detail="Snapshot has no screenshot")
    return Response(content=image, media_type="image/jpeg", headers=_INERT_HEADERS)


@router.delete("/snapshots/{snapshot_id}")
async def delete_snapshot(snapshot_id: str):
    if not await asyncio.to_thread(failure_snapshots.delete, snapshot_id):
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return {"status": "ok"}


@router.post("/snapshots/clear")
async def clear_snapshots():
    return {"status": "ok", "removed": await asyncio.to_thread(failure_snapshots.clear)}


@router.get("/stats")
async def get_stats():
    proc = psutil.Process(os.getpid())
    mem_info = proc.memory_info()
    ram_mb = round(mem_info.rss / 1024 / 1024, 1)
    cpu_percent = psutil.cpu_percent(interval=None)

    from app.solver.browser import CAMOUFOX_AVAILABLE, browser_pool
    stealth_engine_name = "Camoufox Stealth Firefox" if CAMOUFOX_AVAILABLE else "Unavailable"

    cache_lookups = metrics.cookie_cache_lookup_hits + metrics.cookie_cache_lookup_misses
    cache_hit_ratio_pct = round(metrics.cookie_cache_lookup_hits / cache_lookups * 100, 1) if cache_lookups else 0.0

    active_sessions, cached_domains_count = await asyncio.gather(
        session_manager.list_sessions_async(),
        cookie_cache.count_domains_async(),
    )

    data = metrics.to_dict()
    data.update({
        "ram_usage_mb": ram_mb,
        "cpu_usage_pct": cpu_percent,
        "active_sessions": len(active_sessions),
        "cached_domains_count": cached_domains_count,
        "cache_backend": "Redis (Distributed)" if cookie_cache.redis_client else "Local JSON Disk Cache",
        "session_backend": "Redis (Distributed)" if session_manager.redis_client else "In-Memory (Per-Process)",
        "max_workers": settings.MAX_BROWSER_WORKERS,
        "total_cpu_cores": settings.TOTAL_CPU_CORES,
        "total_ram_gb": settings.TOTAL_RAM_GB,
        "worker_auto_tuned": getattr(settings, "WORKER_AUTO_TUNED", False),
        "version": settings.DISPLAY_VERSION,
        "stealth_engine": stealth_engine_name,
        "tls_impersonation": fast_tls_engine.impersonate_target,
        "cache_hit_ratio_pct": cache_hit_ratio_pct,
        "browser_pool": browser_pool.pool_stats(),
        "fallback_proxies": fallback_proxy_pool.stats(),
    })
    return data

@router.get("/cookies")
async def get_cookies():
    return {"domains": await cookie_cache.get_all_entries_async()}

@router.get("/cookies/export")
async def export_cookies(format: str = "netscape", domain: Optional[str] = None):
    """Export cached cookies in Netscape format or JSON."""
    if format.lower() in ["netscape", "txt"]:
        content = await cookie_cache.export_netscape_async(domain_filter=domain)
        # The domain is caller input going into a header: keep it to filename-safe characters.
        safe_domain = re.sub(r"[^A-Za-z0-9._-]", "_", domain) if domain else "all"
        filename = f"cookies_{safe_domain}.txt"
        return PlainTextResponse(
            content,
            media_type="text/plain",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'}
        )
    return {"domains": await cookie_cache.get_all_entries_async()}

@router.post("/cookies/clear")
async def clear_cookies():
    await cookie_cache.clear_async()
    return {"status": "ok", "message": "Cookie cache cleared"}

@router.delete("/cookies/{domain}")
async def delete_domain_cookies(domain: str):
    removed = await cookie_cache.clear_domain_async(domain)
    if not removed:
        raise HTTPException(status_code=404, detail=f"No cached cookies found for domain '{domain}'")
    return {"status": "ok", "domain": domain, "removed": removed}

@router.get("/sessions")
async def list_sessions():
    return {"sessions": await session_manager.list_sessions_async()}

@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str):
    success = await session_manager.destroy_session_async(session_id)
    if not success:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"status": "ok", "message": f"Session '{session_id}' deleted"}

@router.get("/diagnostics/browser")
async def diagnostics_browser():
    """Launch a real Camoufox end to end, unlike /health which only checks the import."""
    from app.solver.browser import browser_pool
    result = await browser_pool.self_test()
    status_code = 200 if result.get("ok") else 503
    return JSONResponse(status_code=status_code, content=result)

@router.post("/test")
async def test_solver(req: TestRequestModel):
    v1_req = V1Request(
        cmd=f"request.{req.method.lower()}",
        url=req.url,
        postData=req.postData,
        forceBrowser=req.forceBrowser,
        screenshot=req.screenshot
    )
    
    if not req.useCache:
        v1_req.cookies = []
        v1_req.skip_cache = True
    try:
        sol = await solver_engine.process_request(v1_req, bypass_cookie_cache=not req.useCache)
        return {
            "status": "ok",
            "url": sol.url,
            "http_status": sol.status,
            "cookies_count": len(sol.cookies),
            "cookies": [c.model_dump() for c in sol.cookies],
            "html_snippet": sol.response[:1500] if sol.response else "",
            "headers": sol.headers,
            "screenshot": sol.screenshot
        }
    except SSRFBlockedError as e:
        logger.warning(f"[DashboardTest] SSRF validation blocked for {req.url}: {e}")
        raise HTTPException(status_code=400, detail=f"SSRF validation failed: {e}")
    except RequestConfigError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[DashboardTest] Test solve failed for {req.url}: {e}", exc_info=True)
        # Exception text can carry proxy credentials; clients get only the request_id.
        raise HTTPException(status_code=500, detail=f"Test solve failed (request_id: {get_request_id()})")

@router.get("/events")
async def sse_event_stream():
    """Server-Sent Events stream for real-time dashboard updates."""
    import asyncio
    from fastapi.responses import StreamingResponse
    import json
    import time
    from app.events import event_broadcaster

    async def event_generator():
        q = event_broadcaster.subscribe()
        try:
            init_payload = json.dumps({"type": "connected", "timestamp": round(time.time(), 3), "data": {"status": "ok"}})
            yield f"data: {init_payload}\n\n"
            while True:
                data = await q.get()
                yield f"data: {data}\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            event_broadcaster.unsubscribe(q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )
