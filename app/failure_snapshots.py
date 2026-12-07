"""Failure snapshots: what the browser was looking at when a challenge went unsolved.

When Tier 3/4 gives up on a challenge (ChallengeNotSolvedError), the page's HTML, a JPEG
screenshot and what the solve loop concluded are kept on disk, so a failure can be inspected
from the dashboard instead of re-run blind.

Privacy, in line with app/history.py:
- Only for requests carrying no caller credentials: a request with a session, cookies or an
  Authorization header may be looking at a signed-in page, so it is never snapshotted.
- URLs are stored without userinfo, query string or fragment (indexer URLs carry API keys
  in the query).
- Bounded: FAILURE_SNAPSHOT_MAX newest are kept, the HTML is capped at
  FAILURE_SNAPSHOT_MAX_HTML_KB, and FAILURE_SNAPSHOTS_ENABLED=false turns it all off.

Which requests may be snapshotted travels as a ContextVar the engine sets around the browser
call, so the browser tier needs no new parameter on each of its entry points.
"""

import json
import logging
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit, urlunsplit

from app.config import settings

logger = logging.getLogger("solverr.failure_snapshots")

# Set by the engine for requests that may be snapshotted (see snapshots_allowed()).
_allowed: ContextVar[bool] = ContextVar("failure_snapshots_allowed", default=False)

_ID_RE = re.compile(r"^[0-9a-f]{32}$")


def strip_url(url: Optional[str]) -> str:
    """scheme://host[:port]/path: no credentials, query or fragment."""
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        netloc = f"{host}:{parts.port}" if parts.port else host
    except ValueError:
        return ""
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


@contextmanager
def snapshots_allowed(allowed: bool):
    token = _allowed.set(bool(allowed) and settings.FAILURE_SNAPSHOTS_ENABLED)
    try:
        yield
    finally:
        _allowed.reset(token)


def snapshot_wanted() -> bool:
    return settings.FAILURE_SNAPSHOTS_ENABLED and _allowed.get()


class FailureSnapshotStore:
    """One `<id>.json` (metadata + HTML) and optional `<id>.jpg` per snapshot, newest kept."""

    def __init__(self, directory: Optional[str] = None, max_snapshots: Optional[int] = None):
        self._directory = directory
        self._max = max_snapshots
        self._lock = threading.Lock()

    @property
    def directory(self) -> str:
        return self._directory or settings.FAILURE_SNAPSHOT_DIR

    @property
    def max_snapshots(self) -> int:
        return max(0, self._max if self._max is not None else settings.FAILURE_SNAPSHOT_MAX)

    def _path(self, snapshot_id: str, ext: str) -> Optional[str]:
        # Ids are only ever our own uuid4 hex; anything else could walk out of the directory.
        if not _ID_RE.match(snapshot_id or ""):
            return None
        return os.path.join(self.directory, f"{snapshot_id}.{ext}")

    def save(self, *, url: str, final_url: str, challenge: Optional[str], reason: str,
             title: str, http_status: Optional[int], html: str, screenshot: Optional[bytes],
             attempt: str) -> Optional[str]:
        if self.max_snapshots <= 0:
            return None
        snapshot_id = uuid.uuid4().hex
        max_html = max(0, settings.FAILURE_SNAPSHOT_MAX_HTML_KB) * 1024
        html_bytes = (html or "").encode("utf-8", errors="ignore")
        truncated = len(html_bytes) > max_html
        meta = {
            "id": snapshot_id,
            "timestamp": time.time(),
            "url": strip_url(url),
            "final_url": strip_url(final_url),
            "domain": (urlsplit(url).hostname or "unknown").lower(),
            "challenge": challenge,
            "reason": reason,
            "title": (title or "")[:300],
            "http_status": http_status,
            "attempt": attempt,
            "has_screenshot": bool(screenshot),
            "html_truncated": truncated,
            "html": html_bytes[:max_html].decode("utf-8", errors="ignore"),
        }
        with self._lock:
            os.makedirs(self.directory, exist_ok=True)
            if screenshot:
                self._write(self._path(snapshot_id, "jpg"), screenshot)
            self._write(self._path(snapshot_id, "json"), json.dumps(meta).encode("utf-8"))
            self._prune()
        logger.info(f"[FailureSnapshots] Saved snapshot {snapshot_id} for {meta['domain']} ({challenge or 'unknown'}: {reason})")
        return snapshot_id

    @staticmethod
    def _write(path: str, data: bytes) -> None:
        tmp = f"{path}.tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        try:
            # Page content can be sensitive: group-writable for PUID/PGID mounts, never world-readable.
            os.chmod(tmp, 0o660)  # nosec B103
        except OSError:
            pass
        os.replace(tmp, path)

    def _ids_oldest_first(self) -> List[str]:
        try:
            names = os.listdir(self.directory)
        except FileNotFoundError:
            return []
        entries = []
        for name in names:
            stem, _, ext = name.partition(".")
            if ext == "json" and _ID_RE.match(stem):
                try:
                    entries.append((os.path.getmtime(os.path.join(self.directory, name)), stem))
                except OSError:
                    continue
        return [sid for _, sid in sorted(entries)]

    def _prune(self) -> None:
        ids = self._ids_oldest_first()
        for snapshot_id in ids[:max(0, len(ids) - self.max_snapshots)]:
            self._remove(snapshot_id)

    def _remove(self, snapshot_id: str) -> bool:
        removed = False
        for ext in ("json", "jpg"):
            path = self._path(snapshot_id, ext)
            if path and os.path.exists(path):
                try:
                    os.remove(path)
                    removed = True
                except OSError:
                    pass
        return removed

    def _read_meta(self, snapshot_id: str) -> Optional[Dict[str, Any]]:
        path = self._path(snapshot_id, "json")
        if not path or not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def list(self, limit: int = 50) -> List[Dict[str, Any]]:
        out = []
        for snapshot_id in reversed(self._ids_oldest_first()):
            meta = self._read_meta(snapshot_id)
            if meta:
                meta.pop("html", None)
                out.append(meta)
            if len(out) >= limit:
                break
        return out

    def get(self, snapshot_id: str) -> Optional[Dict[str, Any]]:
        meta = self._read_meta(snapshot_id)
        if meta:
            meta.pop("html", None)
        return meta

    def html(self, snapshot_id: str) -> Optional[str]:
        meta = self._read_meta(snapshot_id)
        return meta.get("html", "") if meta else None

    def screenshot(self, snapshot_id: str) -> Optional[bytes]:
        path = self._path(snapshot_id, "jpg")
        if not path or not os.path.exists(path):
            return None
        with open(path, "rb") as f:
            return f.read()

    def delete(self, snapshot_id: str) -> bool:
        with self._lock:
            return self._remove(snapshot_id)

    def clear(self) -> int:
        with self._lock:
            ids = self._ids_oldest_first()
            for snapshot_id in ids:
                self._remove(snapshot_id)
            return len(ids)


failure_snapshots = FailureSnapshotStore()
