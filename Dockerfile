# syntax=docker/dockerfile:1.29@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183
# Solverr - Ultra-fast & Lightweight FlareSolverr Alternative
# Optimized for high-efficiency container deployments (UGREEN NASync / Linux / Docker)

FROM python:3.14.11-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS base
ENV PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PYTHONDONTWRITEBYTECODE=1 \
    DEBIAN_FRONTEND=noninteractive \
    PUID= \
    PGID= \
    PORT=8191 \
    HOST=0.0.0.0 \
    LOG_LEVEL=INFO \
    MAX_BROWSER_WORKERS=auto \
    XDG_CACHE_HOME=/app/.cache
# camoucore reports per-anti-bot-provider pass/challenge/block counts and the proxy
# provider's domain to api.camoufox.com unless this is off. Set to 1 to opt in.
ENV CAMOUCAT_TELEMETRY=0

# Stage 1: Python dependencies and the Camoucat (formerly Camoufox) browser.
FROM base AS deps
WORKDIR /app

# Python 3.14: camoucore requires <3.15 (and 3.15's stricter Base85 decoding broke older Camoufox).
# New Python releases can require source builds before dependency wheels are available.
# Camoucat also requires PyYAML's CLoader, which needs the LibYAML headers.
# Keep the compiler toolchain and headers in this stage only, not in the runtime image.
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update \
    && apt-get install -y --no-install-recommends build-essential libyaml-dev

# Installed before the venv exists so uv never ships in the runtime image.
# Cache mounts live under /app/.cache because XDG_CACHE_HOME points there.
RUN --mount=type=cache,target=/app/.cache/pip \
    pip install uv==0.12.5

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt .
RUN --mount=type=cache,target=/app/.cache/uv \
    uv pip install --python /opt/venv/bin/python -r requirements.txt

# Every launch pins os="linux", so the macOS/Windows font sets (~890MB) are never used.
# Follow the browser paired with the installed Python package. Reset any explicit
# selection BEFORE fetching so a Camoucat update cannot install one browser and
# subsequently select a different, missing version. CLI failures can exit zero;
# checking the actual executable below makes an incomplete download fail the build.
RUN python -m camoucat set --release \
    && python -m camoucat fetch \
    && python -m camoucat version
RUN python <<'EOF'
from pathlib import Path
from camoucat.pkgman import launch_path
browser = Path(launch_path())
assert browser.is_file(), f"paired Camoucat executable not installed: {browser}"
print(f"Verified paired browser: {browser}")
# `camoucat fetch` downloads the GeoIP database once the geoip extra is installed; check it
# loads so CAMOUFOX_GEOIP_ON_PROXY works on the first proxied launch without a download.
from camoucore.geolocation import ALLOW_GEOIP, get_geolocation
assert ALLOW_GEOIP, "camoucat[geoip] extra (maxminddb) is not installed"
print(f"Verified GeoIP database: 8.8.8.8 -> {get_geolocation('8.8.8.8').as_config()['timezone']}")
EOF
# Newer bundles store each font once under an OS-set group (L, LM, LMW, ..., per
# fonts/groups.json); older ones ship fonts/<os>/. Keep only what Linux reads, and fail on
# an unrecognised layout so a future change can't silently ship the other OSes' fonts again.
RUN python <<'EOF'
import json, pathlib, shutil
dirs = list(pathlib.Path("/app/.cache/camoucat/browsers").glob("*/*/fonts"))
assert dirs, "no Camoucat fonts directory found"
for fonts in dirs:
    groups = fonts / "groups.json"
    if groups.exists():
        meta = json.loads(groups.read_text())
        drop = set(meta["groups"]) - set(meta["readBy"]["lin"])
    elif (fonts / "linux").is_dir():
        drop = {"macos", "windows"}
    else:
        raise SystemExit(f"unrecognised Camoucat font layout in {fonts}")
    for name in sorted(drop):
        if (fonts / name).is_dir():
            shutil.rmtree(fonts / name)
            print("pruned", fonts / name)
EOF
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update \
    && apt-get install -y --no-install-recommends binutils \
    && find /app/.cache/camoucat -type f \( -name 'camoucat' -o -name 'camoucat-bin' -o -name '*.so*' \) \
         -exec strip --strip-unneeded {} + 2>/dev/null || true

# Stage 2: runtime image.
FROM base AS runtime
WORKDIR /app
COPY build-info.json /app/build-info.json

COPY --from=deps /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Curated libs for headless Firefox; `playwright install-deps` pulls in far more (Xvfb, fonts).
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends \
      tini curl ca-certificates gosu \
      libatk1.0-0t64 libatk-bridge2.0-0t64 libatspi2.0-0t64 \
      libcairo2 libcairo-gobject2 \
      libdbus-1-3 libdbus-glib-1-2 \
      libfontconfig1 \
      libgdk-pixbuf-2.0-0 \
      libglib2.0-0t64 \
      libgtk-3-0t64 \
      libnspr4 libnss3 \
      libpango-1.0-0 libpangocairo-1.0-0 \
      libx11-6 libx11-xcb1 libxcb1 libxcb-shm0 \
      libxcomposite1 libxcursor1 libxdamage1 \
      libxext6 libxfixes3 libxi6 libxrandr2 libxrender1 libxss1 libxtst6 \
      libyaml-0-2 \
      libdrm2 libgbm1 \
      libasound2t64 \
      fonts-liberation \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/*

# camoucore pins fpgen's fingerprint model (dated 2038 so fpgen's five-week refresh never
# fires); `camoucat fetch` installs it into the root-owned venv. A PUID/PGID user can't write
# there, so verify as root that it survived the COPY rather than failing on the first launch.
RUN python -c "from camoucore.fpgen_model import ensure_fpgen_model, is_pinned; ensure_fpgen_model(); assert is_pinned(), 'fpgen model not pinned'"

COPY --from=deps /app/.cache/camoucat /app/.cache/camoucat
# GeoIP database (~120MB, refreshed weekly in place); the entrypoint hands it to PUID/PGID.
COPY --from=deps /app/.cache/camoucore /app/.cache/camoucore

COPY app ./app
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN mkdir -p data /app/home /app/.cache/camoucat/tmp /app/.cache/camoucat/fontconfig \
    && chmod 1777 /app/.cache/camoucat/tmp /app/.cache/camoucat/fontconfig \
    && chmod +x /usr/local/bin/docker-entrypoint.sh \
    && chmod -R a+rX /app/.cache/camoucat /app/.cache/camoucore \
    && rm -rf /usr/local/lib/python*/site-packages/setuptools* \
              /usr/local/lib/python*/site-packages/pip* \
              /opt/venv/lib/python*/site-packages/setuptools* \
              /opt/venv/lib/python*/site-packages/pip*

EXPOSE 8191 8192

HEALTHCHECK --interval=60s --timeout=5s --start-period=30s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8191/health || exit 1

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/docker-entrypoint.sh"]
CMD ["python", "-m", "app.main"]
