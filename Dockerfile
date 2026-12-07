# syntax=docker/dockerfile:1.29@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183
# Solverr - Ultra-fast & Lightweight FlareSolverr Alternative
# Optimized for high-efficiency container deployments (UGREEN NASync / Linux / Docker)

FROM python:3.14.8-slim-trixie@sha256:fbecd461fc72d21b2143c6eaba25143738079154a6d0ea3da3aec724f50eed4a AS base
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

# Stage 1: Python dependencies and the Camoufox browser.
FROM base AS deps
WORKDIR /app

# Python 3.14 avoids Python 3.15's stricter Base85 decoding, which Camoufox 0.5.9b3 still triggers during browser startup.
# New Python releases can require source builds before dependency wheels are available.
# Camoufox also requires PyYAML's CLoader, which needs the LibYAML headers.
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

# CI resolves one exact version per run and passes it in as a build arg so both
# candidate-build attempts use the same release. Plain local builds also resolve
# the newest PyPI prerelease instead of silently keeping the requirements pin.
ARG CAMOUFOX_VERSION
RUN --mount=type=cache,target=/app/.cache/uv \
    if [ -n "$CAMOUFOX_VERSION" ]; then \
      uv pip install --python /opt/venv/bin/python --prerelease allow --reinstall-package camoufox "camoufox==${CAMOUFOX_VERSION}"; \
    else \
      uv pip install --python /opt/venv/bin/python --prerelease allow --reinstall-package camoufox camoufox; \
    fi

# Every launch pins os="linux", so the macOS/Windows font sets (~890MB) are never used.
# Follow the browser paired with the installed Python package. Reset any explicit
# selection BEFORE fetching so a Camoufox update cannot install one browser and
# subsequently select a different, missing version. CLI failures can exit zero;
# checking the actual executable below makes an incomplete download fail the build.
RUN python -m camoufox set --release \
    && python -m camoufox fetch \
    && python -m camoufox version
RUN python <<'EOF'
from pathlib import Path
from camoufox.pkgman import launch_path
browser = Path(launch_path())
assert browser.is_file(), f"paired Camoufox executable not installed: {browser}"
print(f"Verified paired browser: {browser}")
EOF
# Newer bundles store each font once under an OS-set group (L, LM, LMW, ..., per
# fonts/groups.json); older ones ship fonts/<os>/. Keep only what Linux reads, and fail on
# an unrecognised layout so a future change can't silently ship the other OSes' fonts again.
RUN python <<'EOF'
import json, pathlib, shutil
dirs = list(pathlib.Path("/app/.cache/camoufox/browsers").glob("*/*/fonts"))
assert dirs, "no Camoufox fonts directory found"
for fonts in dirs:
    groups = fonts / "groups.json"
    if groups.exists():
        meta = json.loads(groups.read_text())
        drop = set(meta["groups"]) - set(meta["readBy"]["lin"])
    elif (fonts / "linux").is_dir():
        drop = {"macos", "windows"}
    else:
        raise SystemExit(f"unrecognised Camoufox font layout in {fonts}")
    for name in sorted(drop):
        if (fonts / name).is_dir():
            shutil.rmtree(fonts / name)
            print("pruned", fonts / name)
EOF
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update \
    && apt-get install -y --no-install-recommends binutils \
    && find /app/.cache/camoufox -type f \( -name 'camoufox' -o -name 'camoufox-bin' -o -name '*.so*' \) \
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

# fpgen's model lives in the root-owned venv and is refetched once its mtime is five weeks
# old, which a PUID/PGID user can't do. Re-stamp it as root; a no-op when COPY kept mtimes.
# Camoufox 0.5.10+ draws fingerprints in its camoucore driver and has no fpgen_model module,
# so the step is skipped there (the build resolves the newest release, prereleases included).
RUN python -c "import importlib, importlib.util; importlib.util.find_spec('camoufox.fpgen_model') and importlib.import_module('camoufox.fpgen_model').ensure_fpgen_model()"

COPY --from=deps /app/.cache/camoufox /app/.cache/camoufox

COPY app ./app
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN mkdir -p data /app/home /app/.cache/camoufox/tmp /app/.cache/camoufox/fontconfig \
    && chmod 1777 /app/.cache/camoufox/tmp /app/.cache/camoufox/fontconfig \
    && chmod +x /usr/local/bin/docker-entrypoint.sh \
    && chmod -R a+rX /app/.cache/camoufox \
    && rm -rf /usr/local/lib/python*/site-packages/setuptools* \
              /usr/local/lib/python*/site-packages/pip* \
              /opt/venv/lib/python*/site-packages/setuptools* \
              /opt/venv/lib/python*/site-packages/pip*

EXPOSE 8191 8192

HEALTHCHECK --interval=60s --timeout=5s --start-period=30s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8191/health || exit 1

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/docker-entrypoint.sh"]
CMD ["python", "-m", "app.main"]
