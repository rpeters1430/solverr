# ⚡ Solverr

[![CodSpeed](https://img.shields.io/endpoint?url=https://codspeed.io/badge.json)](https://app.codspeed.io/rpeters1430/solverr?utm_source=badge)

**Solverr** is an ultra-fast, lightweight, next-generation replacement for **FlareSolverr**, **TRAWL**, and **Byparr**. Designed specifically for high-efficiency deployments on home servers, NAS hardware (**UGREEN NASync DXP4800 Pro / UGOS Pro**, Synology, TrueNAS, Unraid), and unthrottled desktop/Docker environments.

---

## 🔥 Key Features

- **⚡ 4.5-Tier Adaptive Solver Pipeline**:
  - **Tier 1 (Fast TLS)**: Level 1 & 2 JA3 / TLS Impersonation (`curl_cffi`) with **Adaptive Domain Scoring** solves requests in **30ms – 120ms** without browser overhead.
  - **Tier 2 (Clearance Cache)**: Instant `cf_clearance` & domain cookie jar reuse (**< 50ms**) with granular per-cookie TTL expiration and Netscape export.
  - **Tier 3 (Stealth Browser)**: Warm Camoufox (Stealth Firefox) pool with per-page isolated Bézier human mouse curves and **Deep Shadow DOM traversal**, escalating to a fresh Camoufox instance (new fingerprint) if the pooled attempt fails.
  - **Tier 3.5 (Paid Captcha Escalation)**: Optional 2Captcha-protocol escalation for interactive image puzzles (`CAPTCHA_SOLVER_API_KEY`): reCAPTCHA v2 (incl. Enterprise and invisible), hCaptcha, Turnstile (with the widget's action/cData), Cloudflare's own challenge page (its Turnstile parameters are captured from the page, then the token is handed back to it), and DataDome's slider when the request goes through a proxy.
  - **Tier 4 (Fallback Proxy)**: Automatic residential / fallback proxy escalation for rate-limited indexers.
- **🛡️ Multi-WAF & CAPTCHA Solver Suite**: Automated solving for **Cloudflare Turnstile**, **Cloudflare 5s Interstitial**, **Google reCAPTCHA v2 / Enterprise**, **hCaptcha**, **GeeTest**, **Imperva / Incapsula**, **DataDome**, **Akamai**, **AWS WAF**, and the **Anubis** and **Cap** proof-of-work challenges. Google's `/sorry/` rate-limit page is treated as an IP block and sent straight to Tier 4.
- **🌐 Deep Shadow DOM & Web Component Traversal**: In-page recursive DOM walker locates Turnstile and CAPTCHA checkboxes nested inside `#shadow-root` nodes across custom web components.
- **📈 Adaptive TLS Profile Learning**: Fast TLS automatically learns which browser TLS fingerprints (`firefox147`, `firefox144`, `firefox133`, `chrome150`, etc.) succeed per domain, penalizing failing fingerprints and picking optimal JA3 profiles.
- **🖱️ Isolated Humanized Bézier Curve Movement**: Emulates organic human mouse trajectories with micro-jitters, variable velocities, and natural pauses — fully isolated per page using weakref cursor tracking for multi-worker concurrency.
- **🍪 Netscape & JSON Cookie Export (`/api/cookies/export`)**: Single-click export of cached cookies in Netscape format (`curl -b cookies.txt`, `yt-dlp`, `wget`) or standard JSON.
- **📡 Real-time Live Event Streaming (SSE)**: Server-Sent Events stream (`/api/events`) broadcasts real-time solve feeds, tier transitions, and telemetry directly to the interactive dashboard.
- **🔌 100% FlareSolverr v1 & v2 Compatibility**: Standard `POST /v1` and `POST /v2` endpoints compatible out-of-the-box with **Prowlarr**, **Jackett**, **Sonarr**, **Radarr**, and **FlexGet**.
- **🚀 Native High-Performance `POST /scrape` API**: Full programmatic control with tier overrides, DOM selector waiting (`wait_selector`), data extraction (`extract_rules`), and debug screenshots.
- **🤖 MCP Server for AI Agents (`/mcp`)**: First-class [Model Context Protocol](https://modelcontextprotocol.io) tools (`solverr_scrape`, `solverr_screenshot`, `solverr_inspect`, `solverr_get_cookies`, `solverr_get_stats`) so an agent can drive Solverr directly, gated by the same `X-Api-Key` as the rest of the API. On by default; disable with `ENABLE_MCP=false`.
- **📊 Native Prometheus Metrics (`GET /metrics`)**: Standard Prometheus exposition format for 1-click scraping in Grafana, Prometheus, or VictoriaMetrics.
- **🗂️ Persistent Request History**: A bounded SQLite history at `GET /api/history` records domains, tier, result, duration, and sanitized failure type across restarts. The dashboard shows recent requests and a short activity trend.
- **📸 Failure Snapshots**: When a challenge isn't solved, Solverr keeps a screenshot, the page HTML and the challenge type, viewable from the dashboard's history table (`GET /api/snapshots`). Requests carrying a session, cookies or an `Authorization` header are never snapshotted.
- **⏳ Async Job API**: `POST /scrape/async` and `POST /scrape/batch/async` return a job id at once; poll `GET /jobs/{id}` or have the finished job POSTed to a `webhook_url`.
- **🧠 Dual-Mode Caching**: Zero-dependency local JSON file persistence by default, with automatic **Redis** cluster backend support via `REDIS_URL`.
- **📊 Real-time Web Control Center**: Live interactive challenge test bench with HTML viewer, screenshot preview, live SSE event feed, cookie explorer, and hardware monitors.

---

## 🚀 Comparison: FlareSolverr vs. TRAWL vs. Solverr

| Feature / Metric | Traditional FlareSolverr | TRAWL (`germondai/trawl`) | **Solverr** |
| :--- | :--- | :--- | :--- |
| **Engine** | Full Selenium Chrome | Camoufox | **Hybrid (Fast TLS + Camoufox)** |
| **Response Latency** | 10s – 18s | ~500ms (cached) / 4–12s (solve) | **30ms – 100ms** (Fast) / **~1.8s** (Browser) |
| **RAM Usage** | ~600MB – 1.2GB | ~150MB – 300MB | **~75MB – 140MB** |
| **Challenge Solvers** | Basic Cloudflare | Turnstile, reCAPTCHA, hCaptcha, GeeTest | **Turnstile, reCAPTCHA v2, hCaptcha, GeeTest, Imperva, DataDome, Akamai, AWS WAF** |
| **Caching Backend** | Memory only | Redis required (2 containers) | **Dual-Engine (Zero-dep Local + Optional Redis)** |
| **Prometheus Telemetry** | ❌ None | ⚠️ External exporter | **✅ Built-in Native `/metrics` endpoint** |
| **Cursor Emulation** | Direct click | Linear cursor | **Realistic Cubic Bézier Curves + Jitter** |
| **Web Dashboard** | Plain text | Local metrics dashboard with persistent history | **Live test bench and bounded persistent request history** |
| **AI Agent Support (MCP)** | ❌ None | ✅ Read, scrape, structured extraction, screenshots, inspect | **✅ `/mcp` Streamable HTTP server** (`solverr_scrape`/`solverr_screenshot`/`solverr_inspect`/`solverr_get_cookies`/`solverr_get_stats`), Markdown output |

---

## 🟢 Quick Deployment: UGREEN NASync DXP4800 Pro (UGOS Pro)

The image uses the Debian 13 (Trixie) Python 3.14 slim base. CI checks the
distribution and launches Camoufox under the NAS runtime identity
(`PUID=1000`, `PGID=10`) before publishing. The image runs on the NAS host's
kernel; changing the container base does not change UGOS or its kernel.

The included `compose.ugreen.yml` is tuned for the DXP4800 Pro (and other UGREEN / Synology / Unraid NAS systems) while running alongside Jellyfin/Plex and the `*arr` stack. It is configured for ultra-low idle impact:
- **Idle Resource Reclamation**: Automatic shutdown of warm Camoufox browser instances after 120s of inactivity (`CAMOUFOX_POOL_IDLE_TIMEOUT_SECONDS=120`). Idle memory usage drops to **~60MB–80MB** with **0.0% CPU**.
- **Lightweight Native Healthcheck**: Uses `curl` instead of Python, preventing periodic 50%–100% CPU spikes every healthcheck cycle.
- **Resource Limits**: 1 browser worker (`MAX_BROWSER_WORKERS=1`), 2.0 CPU cores, 2GB memory limit, 1GB shared memory, RAM-backed tmpfs (512MB), and 512 PIDs limit.
- **SSD/HDD Wear Protection**: Browser temporary files are held in RAM (`tmpfs`), and request history operates in SQLite WAL mode.
- **UGOS Ownership**: Runs securely under your standard UGOS non-root ownership values (`PUID=1000`, `PGID=10`).

Do not map `/dev/dri` into Solverr. Media requests are blocked during solves,
so the Intel GPU provides little benefit here and is better left available to
Jellyfin transcoding.

### Using UGOS Pro Docker Compose

1. Open **Docker** in UGOS Pro and create a project named `solverr`.
2. Paste the following configuration (from `compose.ugreen.yml`) into the UGOS Compose editor:

```yaml
services:
  solverr:
    image: ghcr.io/rpeters1430/solverr:latest
    container_name: solverr
    restart: unless-stopped
    ports:
      - "8191:8191"
    cpus: "2.0"
    mem_limit: 2g
    pids_limit: 512
    stop_grace_period: 15s
    shm_size: "1gb"
    security_opt:
      - no-new-privileges:true
    tmpfs:
      - /tmp:size=512M,mode=1777
      - /app/.cache/camoucat/tmp:size=512M,mode=1777
    environment:
      PORT: "8191"
      HOST: "0.0.0.0"
      TZ: "America/Los_Angeles"
      LOG_LEVEL: "INFO"
      NAS_MODE: "true"
      MAX_BROWSER_WORKERS: "1"
      ENABLE_FAST_TLS: "true"
      FLARESOLVERR_COOKIE_FALLBACK: "${FLARESOLVERR_COOKIE_FALLBACK:-false}"
      FAST_TLS_POOL_ENABLED: "true"
      FAST_TLS_POOL_SIZE: "16"
      CAMOUFOX_POOL_ENABLED: "true"
      CAMOUFOX_POOL_IDLE_TIMEOUT_SECONDS: "120"
      CAMOUFOX_POOL_RECYCLE_USES: "30"
      CAMOUFOX_POOL_RECYCLE_SECONDS: "1800"
      COOKIE_CACHE_TTL: "7200"
      MAX_CACHE_DOMAINS: "250"
      MAX_COOKIES_PER_DOMAIN: "50"
      MAX_SESSIONS: "100"
      MAX_REQUEST_BODY_MB: "2"
      MAX_RESPONSE_BODY_MB: "20"
      MAX_SCREENSHOT_MB: "4"
      HISTORY_MAX_RECORDS: "500"
      ENABLE_MCP: "false"
      PUID: "1000"
      PGID: "10"
    volumes:
      - /volume1/docker/solverr/data:/app/data
    healthcheck:
      test: ["CMD", "curl", "-fsS", "http://127.0.0.1:8191/health"]
      interval: 60s
      timeout: 5s
      retries: 3
      start_period: 30s
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
```

3. Create `/volume1/docker/solverr/data` if it does not already exist.
4. Deploy the project and open `http://YOUR-NAS-IP:8191`.

### Command-line equivalent

```bash
docker run -d \
  --name solverr \
  --restart unless-stopped \
  --cpus=2.0 \
  --memory=2g \
  --pids-limit=512 \
  --shm-size=1g \
  -p 8191:8191 \
  --tmpfs /tmp:size=512M,mode=1777 \
  --tmpfs /app/.cache/camoucat/tmp:size=512M,mode=1777 \
  -v /volume1/docker/solverr/data:/app/data \
  -e NAS_MODE=true \
  -e MAX_BROWSER_WORKERS=1 \
  -e CAMOUFOX_POOL_IDLE_TIMEOUT_SECONDS=120 \
  -e HISTORY_MAX_RECORDS=500 \
  -e ENABLE_MCP=false \
  -e PUID=1000 \
  -e PGID=10 \
  ghcr.io/rpeters1430/solverr:latest
```

---

## 🐳 Generic Docker Deployment

```yaml
services:
  solverr:
    image: ghcr.io/rpeters1430/solverr:latest
    container_name: solverr
    restart: unless-stopped
    ports:
      - "8191:8191"
    shm_size: '2gb'
    environment:
      - PORT=8191
      - HOST=0.0.0.0
      - LOG_LEVEL=INFO
      - MAX_BROWSER_WORKERS=auto
      - ENABLE_FAST_TLS=true
      - COOKIE_CACHE_TTL=7200
      # - PUID=1000 # Optional: run container process as this UID (must be set with PGID)
      # - PGID=1000 # Optional: run container process as this GID (must be set with PUID)
    volumes:
      - ./data:/app/data
    healthcheck:
      test: ["CMD", "curl", "-fsS", "http://127.0.0.1:8191/health"]
      interval: 60s
      timeout: 5s
      retries: 3
    logging:
      driver: "json-file"
      options:
        max-size: "10m"
        max-file: "3"
```

---

## 💻 Native Host Execution (Windows / Linux / macOS)

Running Solverr natively directly on your host computer gives **100% native CPU performance**, zero Docker virtualization overhead, and unconstrained access to system RAM.

### Quick Start:

```powershell
# Windows PowerShell launcher:
.\run_native.ps1
```
Or double-click **`run_native.bat`** in Windows Explorer.

---

## 📈 Horizontal Scaling

Every request Solverr handles is a self-contained request/response - there's no job queue or shared in-process state that needs coordinating, so scaling out is just running more replicas behind a load balancer:

1. **Share the cookie cache & sessions.** Point every replica at the same Redis instance (`REDIS_URL=redis://redis:6379/0`) so a `cf_clearance` cookie earned by one replica is immediately reusable by the others, and FlareSolverr `session`s work no matter which replica handles a given request. Without Redis, each replica's cache/sessions are local to that process. The bundled `docker-compose.yml` has a `redis` service behind the `distributed` profile: `docker compose --profile distributed up --scale solverr=3`.
   Session proxy URLs, credentials included, are stored in Redis as plain text alongside the session's cookies (the same trust level as the cookie cache file on disk). Keep Redis on a private network, require a password (`redis://:password@redis:6379/0`), and don't share it with untrusted services.
2. **Put a load balancer in front.** Any round-robin proxy works (nginx, Traefik, an internal DNS record, or your orchestrator's own Service object) - requests are stateless from the balancer's point of view once Redis is shared.
3. **Each replica keeps its own local browser pool.** `MAX_BROWSER_WORKERS` and the Camoufox pool are per-process by design (a warm Firefox process can't be shared across containers), so total capacity is `replicas × MAX_BROWSER_WORKERS`. Scale by adding replicas rather than raising one replica's worker count past what its CPU/RAM can actually support.
4. **`/metrics` is per-replica.** Prometheus scrapes each container as its own target and tags it with an `instance` label automatically - aggregate across replicas with a `sum by (...)` query in Grafana rather than expecting one `/metrics` endpoint to report a cluster-wide total.

---

## ⚙️ Prowlarr / Jackett Configuration

1. In **Prowlarr** / **Jackett**, navigate to **Settings** &rarr; **Indexers** (or FlareSolverr setting).
2. Add FlareSolverr proxy:
   - **Tags**: `flaresolverr`
   - **FlareSolverr Host**: `http://localhost:8191` (or `http://YOUR-NAS-IP:8191`)
   - **Max Timeout**: `60000`
3. Click **Test** and **Save**.

### Optional Prowlarr / Jackett cookie handoff

If Solverr successfully returns a page but Prowlarr still reports missing cookies, add
`FLARESOLVERR_COOKIE_FALLBACK: "true"` to Solverr's Compose environment and recreate the container.
The bundled Compose files also accept `FLARESOLVERR_COOKIE_FALLBACK=true` in `.env`.
The default is `false` to avoid launching a browser for sites that do not need cookie handoff.

For stateless `/v1` and `/v2` GET requests, this option tries browser solving when a successful
HTTP response has no non-empty, unexpired cookies matching the requested domain, path and HTTPS
requirements. Browser work uses the original `maxTimeout`, including session setup and queueing.
If no usable cookies are returned, Solverr reports an explicit error instead of inventing one.
Prowlarr's exact public `https://prowlarr.servarr.com/v1/ping` check remains on the HTTP path when
it returns `Pong` at the same final URL. Indexer URLs do not receive this exemption.

Named sessions, imported cookies, authenticated requests and the native `/scrape` API keep their
existing cookie-handoff behavior. Private requests bypass the shared clearance cache; forward-proxy
`Cookie` headers are imported into the browser context for logged-in forum requests. Browser
escalation with an `Authorization` header returns an explicit unsupported-transport error; use
cookies for browser requests. Cookies tied to Solverr's IP or User-Agent may still be unsuitable
for another client's direct connection; the forward proxy keeps those follow-up requests on Solverr.

Automatic retries never resubmit a POST after an ambiguous transport failure. A POST explicitly
rejected by a provider challenge may enter one browser attempt; browser fingerprint retries,
clearance reloads and fallback-proxy retries cannot resubmit it. Ordinary origin error responses
are returned as received. Safe GET/HEAD requests reserve up to 30% (at most 10 seconds) of the
remaining browser budget for a configured fallback proxy.

## 🔀 Optional HTTP/HTTPS Forward Proxy (Docker, NAS, and LAN)

Solverr can also listen as an authenticated HTTP forward proxy. This is useful when a client needs
to make its own follow-up requests to a forum after the initial challenge solve. The listener is
off by default. When enabled, HTTPS connections are decrypted inside Solverr so requests can use
the same tiered solver; clients must trust Solverr's generated CA certificate.

Set these values in the Solverr Compose service (keep the credentials private):

```yaml
environment:
  MITM_ENABLED: "true"
  MITM_PROXY_USERNAME: "solverr-proxy"
  MITM_PROXY_PASSWORD: "change-this-to-a-long-random-secret"
```

The proxy listens on port `8192`. Containers on the same Docker network connect to
`http://solverr:8192`; no host port publishing is needed for that. The bundled Compose file maps
the port to host loopback by default. To allow a separate LAN client, set `MITM_BIND_IP` to the NAS
LAN address and restrict access with the NAS firewall. Do not expose the listener to the public
Internet. The proxy connection uses plain HTTP; Basic credentials are not encrypted on the network,
so use a trusted Docker network or trusted LAN segment.

Solverr persists `ca.crt` and the signing key under `data/proxy-ca`. Back up this directory and do
not share `ca.key`. On startup Solverr logs a SHA-256 fingerprint for the public CA. The public
certificate is available at `http://<solverr-host>:8191/proxy-ca.crt`; compare its fingerprint
with the startup log before installing it. The private key is never served.

### Install the CA in a Linux client container

Mount `scripts/install_proxy_ca.sh` into the client container's init hook and set:

```yaml
SOLVERR_PROXY_CA_URL: http://solverr:8191/proxy-ca.crt
SOLVERR_PROXY_CA_SHA256: "<fingerprint from Solverr startup log>"
```

The helper refuses installation if the downloaded CA fingerprint does not match. It installs the
CA into Debian/Ubuntu/Alpine-style system trust stores with `update-ca-certificates`. For a
LinuxServer Prowlarr container, mount it under `/custom-cont-init.d/` so the CA is added on startup.
For other images, use the image's init hook or bake the script and CA trust into a derived image.
To remove the CA, run the helper with `SOLVERR_PROXY_CA_ACTION=remove` and restart the client.

Example LinuxServer Prowlarr service additions:

```yaml
environment:
  SOLVERR_PROXY_CA_URL: http://solverr:8191/proxy-ca.crt
  SOLVERR_PROXY_CA_SHA256: "<fingerprint from Solverr startup log>"
volumes:
  - ./scripts/install_proxy_ca.sh:/custom-cont-init.d/10-solverr-proxy-ca:ro
```

### Prowlarr

In **Settings → Indexer Proxies**, add an **HTTP** proxy with host `solverr` (or the NAS LAN address
if Prowlarr is on a different Docker network), port `8192`, and the configured username/password.
Add a tag and assign it only to forum indexers that need it. Ensure the Prowlarr container trusts
the Solverr CA before testing the indexer.

### yt-dlp

Mount both helper scripts into the yt-dlp container, provide the proxy and CA settings, and use
the wrapper as the entrypoint. It verifies and installs the CA at container start, then launches
yt-dlp with the proxy and system certificate store enabled:

```yaml
services:
  yt-dlp:
    image: your-yt-dlp-image
    entrypoint: ["/usr/local/bin/yt-dlp-with-solverr-proxy.sh"]
    environment:
      SOLVERR_PROXY_URL: "http://USER:PASSWORD@solverr:8192"
      SOLVERR_PROXY_CA_URL: "http://solverr:8191/proxy-ca.crt"
      SOLVERR_PROXY_CA_SHA256: "<fingerprint from Solverr startup log>"
    volumes:
      - ./scripts/install_proxy_ca.sh:/usr/local/bin/install_proxy_ca.sh:ro
      - ./scripts/yt-dlp-with-solverr-proxy.sh:/usr/local/bin/yt-dlp-with-solverr-proxy.sh:ro
    command: ["https://forum.example/topic/123"]
```

The image needs `yt-dlp`, `curl` or `wget`, and `update-ca-certificates`; the wrapper must run as
root to add the CA. URL-encode special characters in the proxy username or password. The command
and arguments after the entrypoint are passed directly to yt-dlp. Never use
`--no-check-certificates` to work around a missing CA.

### Current protocol boundaries

The proxy streams download-shaped GET/HEAD responses as raw bytes, including `Range` requests, and
sends page requests and HTML responses through Solverr's tiered challenge solver. It handles
authenticated HTTP/1.1; it does not yet support WebSockets, HTTP/2, or chunked request uploads.
Prowlarr should use its normal FlareSolverr `/v1` integration when that meets an indexer's needs;
use the forward proxy for follow-up forum requests or yt-dlp media downloads. DNS rebinding
protection remains subject to the existing SSRF time-of-check/time-of-use gap documented in the
improvement plan.

---

## 🛠️ API Reference

### 1. FlareSolverr Compatible Endpoint (`POST /v1` & `POST /v2`)
```json
{
  "cmd": "request.get",
  "url": "https://nowsecure.nl",
  "maxTimeout": 60000
}
```

If a challenge wall is still up when the request's `maxTimeout` runs out, the response is `"status": "error"` with the reason in `message` (for example `Error solving the challenge: cloudflare_turnstile challenge not solved: still present after 38s`), never the challenge page returned as a solution. A captcha widget embedded in an otherwise real page (a login form's reCAPTCHA, say) is not a wall: `/v1` returns the page as soon as it has loaded without touching the widget, unless the request sets `solveEmbeddedCaptchas: true`, in which case Solverr tries it for up to 15 seconds first.

JSON, XML/RSS and plain-text documents come back as the server's own body with its real `content-type`, also when the browser tier had to fetch them (not wrapped in Firefox's viewer markup).

FlareSolverr 3.x request options are accepted too:
- `returnScreenshot` (bool): solve in the browser and return a JPEG screenshot as base64 in `solution.screenshot`.
- `waitInSeconds` (int): wait this long after the challenge clears before reading the page.
- `disableMedia` (bool): also block images, stylesheets and fonts in the browser (video/audio is always blocked). Faster, but a few challenge widgets need their CSS, so leave it off for sites that fail with it.
- `session_ttl_minutes` (int): on a request command, a session older than this is recreated (same id and proxy, empty cookies). On `sessions.create` it sets the session's TTL when `session_ttl` isn't given.
- `tabs_till_verify` (int): accepted and ignored; Solverr finds the Turnstile checkbox itself.

Solverr extensions accepted on `request.get`/`request.post` (and `/scrape`):
- `followMetaRefresh` (bool): follow short-delay `<meta http-equiv="refresh">` redirects (delay up to 10s, at most 3 hops, each hop SSRF-checked). Defaults to `FOLLOW_META_REFRESH`.
- `capture` (list): any of `"console"`, `"network"`, `"redirects"`. Forces the browser tier and returns what it saw in `solution.debug`: console messages and page errors, every network request with its status (failed ones with the reason), and the main-frame redirect chain including challenge hops. Bounded to 200 console, 500 network and 50 redirect entries; `debug.truncated` counts anything dropped.

Sessions (`sessions.create`, then `session` on later requests, including `/scrape`, `/proxy` and MCP) keep cookies **and** the site's `localStorage`/`sessionStorage` from browser-tier solves, so a site that keeps its state in web storage behaves like a returning browser. With `REDIS_URL` set, both survive restarts and are shared across replicas.

### 2. Native Scrape API (`POST /scrape`)
```json
{
  "url": "https://nowsecure.nl",
  "method": "GET",
  "tier": "auto",
  "format": "markdown",
  "wait_selector": "body",
  "screenshot": true,
  "extract_rules": {
    "title": "title",
    "links": "a@href"
  },
  "extract_records": {
    "container": ".result",
    "fields": {"title": ".title", "link": "a@href"}
  }
}
```
`extract_records` forces a rendered browser page and returns up to 50 records with
12 fields of 500 characters each. Omit it to retain the fast HTML extraction path.
For screenshots, set `screenshot: true` and optionally `screenshot_full_page: true`
or `screenshot_selector: ".result"`. Full-page and element captures are height
limited by `MAX_SCREENSHOT_HEIGHT_PX` and byte limited by `MAX_SCREENSHOT_MB`.

`tier` picks where the solve starts; an unknown value is a 422:

| `tier` | Behaviour |
| :--- | :--- |
| `auto` (default) | Escalate Tier 1 → 2 → 3 → 4 only as needed |
| `tier1_tls` / `fast_tls` | Fast TLS only; a challenge comes back as-is instead of escalating |
| `tier2_cache` | Fast TLS replaying cached clearance cookies, never a browser |
| `tier3_browser` / `browser` | Straight to the stealth browser (Tier 4 still follows if it fails) |
| `tier4_proxy` | Straight to the stealth browser through the fallback proxy pool. A 400 if no fallback proxy is configured or the request has its own `proxy` |

`format` is `html` (default), `markdown` or `text`. Markdown keeps headings, links, lists, tables and code and drops scripts and styles, which makes a page far smaller for an LLM to read. It applies to HTML pages only (JSON and other documents are returned unchanged), and `extract_rules` always run on the original HTML.

`capture` and `disable_media` work as on `/v1` (see above); the capture comes back in the response's `debug` field.

`solve_embedded_captchas` (default `true` here, `false` on `/v1`) tries a captcha embedded in the real page for up to 15 seconds before returning it, so a form's response token is filled in. Set it to `false` to get the page straight away. Challenge walls are solved either way.

### 3. Prometheus Metrics (`GET /metrics`)
Scrape endpoint for Grafana, Prometheus, or VictoriaMetrics:
```
http://localhost:8191/metrics
```

### 4. Netscape Cookie Export (`GET /api/cookies/export`)
Export cached cookies in Netscape format (`curl -b cookies.txt`, `yt-dlp`) or JSON:
```bash
# Export all cached cookies in Netscape format
curl http://localhost:8191/api/cookies/export?format=netscape -o cookies.txt

# Export cookies for a specific domain
curl http://localhost:8191/api/cookies/export?domain=example.com -o cookies_example.txt
```

### 5. Real-Time Event Stream (`GET /api/events`)
Server-Sent Events (SSE) stream for live solve monitoring:
```bash
curl -N http://localhost:8191/api/events
```

### 6. MCP Server (`POST /mcp`)
Streamable HTTP [MCP](https://modelcontextprotocol.io) endpoint for AI agents - point an MCP-compatible client at `http://localhost:8191/mcp` (an `X-Api-Key` header is required if `API_KEY` is set, exactly like every other endpoint). Exposes:
- `solverr_scrape` - fetch a URL through the tiered solver, with optional `extract_rules`, a `tier`, and `format` (`html`, `markdown` or `text`; markdown is the most compact for an agent to read)
- `solverr_screenshot` - solve and return a JPEG screenshot of the resulting page, with optional `full_page` or `selector` capture modes
- `solverr_inspect` - debug a page: solve it in the browser and return its console messages, network requests and redirect chain (and, with `include_content`, the page as markdown)
- `solverr_get_cookies` - read cached clearance cookies for a domain without a new request
- `solverr_get_stats` - engine/browser-pool health

On by default; set `ENABLE_MCP=false` to disable.

**Security note:** if `API_KEY` is set, that shared secret gates `/mcp` (like every other endpoint) and no further configuration is needed. If `API_KEY` is **not** set, `/mcp` still enforces a Host/Origin allowlist restricted to `localhost`/`127.0.0.1` by default - this stops a malicious webpage from reaching an unauthenticated MCP server via DNS rebinding. To use MCP from a real (non-localhost) client without an `API_KEY`, set `MCP_ALLOWED_HOSTS` (comma-separated `host:port` or `host:*`, e.g. `my-nas.local:8191`) and `MCP_ALLOWED_ORIGINS` (full origins, e.g. `http://my-nas.local:8191`) - though setting `API_KEY` instead is the safer option.

### 7. Async Jobs (`POST /scrape/async`, `GET /jobs/{id}`)
`POST /scrape/async` takes the same body as `POST /scrape` (and `POST /scrape/batch/async` the same as `POST /scrape/batch`), plus an optional `webhook_url`. It answers `202 Accepted` right away with a job id and a `Location` header:
```bash
curl -X POST http://localhost:8191/scrape/async -H 'Content-Type: application/json' \
  -d '{"url": "https://nowsecure.nl", "webhook_url": "https://hooks.example.com/solverr"}'
# {"job_id": "3f2c...", "status": "queued", "status_url": "/jobs/3f2c..."}
curl http://localhost:8191/jobs/3f2c...
```
A job is `queued`, `running`, `succeeded`, `failed` or `cancelled`. A finished job carries the same `result` `/scrape` would have returned, or an `error` with the HTTP `status_code` `/scrape` would have used. `GET /jobs` lists jobs, `DELETE /jobs/{id}` cancels one. Finished jobs are kept for `ASYNC_JOB_TTL_SECONDS`; with `REDIS_URL` set, any replica can answer a poll, but only the replica running a job can cancel it (others answer 409). More than `MAX_ASYNC_JOBS` active jobs gets a 429.

The webhook receives the finished job as JSON. It goes through the same SSRF policy as targets, checked at submission and again at delivery, and redirects are not followed; HTTPS webhooks must use port 443. With `ASYNC_JOB_WEBHOOK_SECRET` set, each delivery carries `X-Solverr-Signature: sha256=<HMAC-SHA256 of the body>`.

### 8. Failure Snapshots (`GET /api/snapshots`)
When the browser tier gives up on a challenge, Solverr saves a JPEG screenshot, the page HTML (capped at `FAILURE_SNAPSHOT_MAX_HTML_KB`), the challenge type and the reason, and links the snapshot from that request's history entry. The newest `FAILURE_SNAPSHOT_MAX` are kept under `FAILURE_SNAPSHOT_DIR`. Requests that carry a session, cookies or an `Authorization`/`Cookie` header are never snapshotted, and stored URLs lose their credentials, query string and fragment. Endpoints: `GET /api/snapshots`, `GET /api/snapshots/{id}`, `/html`, `/screenshot`, `DELETE /api/snapshots/{id}`, `POST /api/snapshots/clear`. Disable with `FAILURE_SNAPSHOTS_ENABLED=false`.

---

## 📊 Environment Configuration

| Variable | Default | Description |
| :--- | :--- | :--- |
| `PORT` | `8191` | Server HTTP port |
| `HOST` | `0.0.0.0` | Server binding IP |
| `PUID` | `None` | Optional runtime UID override for the main process (must be paired with `PGID`) |
| `PGID` | `None` | Optional runtime GID override for the main process (must be paired with `PUID`) |
| `MAX_BROWSER_WORKERS` | `auto` | Max concurrent browser workers and Camoufox pool size. Auto mode respects cgroup CPU/RAM limits and caps NAS mode at two workers; an explicit value is clamped to 1–16. |
| `RAM_PER_WORKER_GB` | `1.0` | RAM budgeted per browser worker when auto-tuning `MAX_BROWSER_WORKERS` |
| `RAM_RESERVED_GB` | `2.0` | RAM reserved for the OS/other containers and excluded from auto-tuning's worker budget |
| `ENABLE_FAST_TLS` | `true` | Enables 50ms TLS impersonation fast path |
| `EGRESS_PROXY_PORT` | `8193` | Internal loopback-only port used to enforce outbound DNS/IP policy for Solverr HTTP clients and browser traffic. Keep this port private and unpublished. |
| `FAST_TLS_ROTATE` | `true` | Rotate the TLS/UA fingerprint per-domain across a matched profile pool instead of one fixed fingerprint |
| `CAMOUFOX_POOL_ENABLED` | `true` | Reuse warm Camoufox processes across no-proxy solves instead of spawning one per request |
| `CAMOUFOX_POOL_RECYCLE_USES` | `40` | Recycle a pooled browser instance after this many solves |
| `CAMOUFOX_POOL_RECYCLE_SECONDS` | `1800` | Recycle a pooled browser instance after this many seconds, whichever comes first |
| `CAMOUFOX_POOL_IDLE_TIMEOUT_SECONDS` | `0` | Close warm browsers left unused this long (`0` keeps them until recycled); the pool relaunches on the next solve. Frees RAM on a NAS between bursts |
| `CAMOUFOX_MEMORY_RECYCLE_PERCENT` | `85` | Under a container memory limit, retire a pooled browser on release once the cgroup working set passes this share of the limit (`0` disables) |
| `CAMOUFOX_MIN_REPLACE_HEADROOM_MB` | `512` | Below this much free container memory, a retired browser is not replaced warm; the next solve launches one instead |
| `CAMOUCAT_TELEMETRY` | `0` | Camoucat (formerly Camoufox) can report per-anti-bot-provider success/challenge/block counts and your proxy provider's domain (no URLs, cookies or IPs) to api.camoufox.com. Solverr turns this off by default; set `1` to opt in |
| `USER_PREFS` | (empty) | Extra Firefox prefs for every Camoufox launch as a JSON object, e.g. `{"network.dns.blockDotOnion": false}`. Values must be strings, booleans or 32-bit integers; invalid JSON fails startup. `network.proxy.failover_direct=false` and `network.proxy.socks_remote_dns=true` are always enforced |
| `CAMOUFOX_GEOIP_ON_PROXY` | `true` | When a request carries its own proxy (or Tier 4 fallback-proxy escalation fires), derive Camoufox's timezone/locale/geolocation/WebRTC-visible IP from that proxy's actual exit IP instead of the container's real location - avoids the classic "proxy IP in one country, browser fingerprint in another" mismatch. Costs one extra request through the proxy at launch time |
| `REDIS_URL` | `None` | Optional Redis URL for distributed cookie cache & sessions - required when running multiple replicas, see [Horizontal Scaling](#-horizontal-scaling) |
| `COOKIE_CACHE_TTL` | `7200` | Clearance cookie cache TTL in seconds |
| `HISTORY_DB_PATH` | `data/request_history.sqlite` | SQLite request history path (persist `/app/data` in Docker) |
| `HISTORY_MAX_RECORDS` | `5000` | Maximum retained request records; oldest are removed |
| `FAILURE_SNAPSHOTS_ENABLED` | `true` | Save a screenshot and the HTML of pages whose challenge wasn't solved |
| `FAILURE_SNAPSHOT_DIR` | `data/failure_snapshots` | Where failure snapshots are stored (persist `/app/data` in Docker) |
| `FAILURE_SNAPSHOT_MAX` | `50` | Failure snapshots kept; the oldest are removed |
| `FAILURE_SNAPSHOT_MAX_HTML_KB` | `1024` | Cap on the HTML kept per snapshot |
| `ASYNC_JOB_TTL_SECONDS` | `3600` | How long a finished async job stays pollable |
| `MAX_ASYNC_JOBS` | `100` | Active async jobs allowed at once; more get a 429 |
| `ASYNC_JOB_WEBHOOK_TIMEOUT_SECONDS` | `10` | Timeout for one webhook delivery |
| `ASYNC_JOB_WEBHOOK_SECRET` | `None` | Sign webhook bodies with HMAC-SHA256 in `X-Solverr-Signature` |
| `MAX_SCREENSHOT_HEIGHT_PX` | `8000` | Maximum height of a full-page or selected-element screenshot |
| `MAX_CACHE_DOMAINS` | `1000` | Local (non-Redis) cookie cache: max distinct domains before the oldest is evicted |
| `MAX_COOKIES_PER_DOMAIN` | `100` | Local (non-Redis) cookie cache: max cookies per domain before the oldest are evicted |
| `MAX_SESSIONS` | `500` | Max in-memory sessions before the oldest (by last access) is evicted |
| `SESSION_STORAGE_MAX_KB` | `512` | Cap on one session's saved `localStorage`/`sessionStorage`; a larger snapshot is not saved (`0` disables the cap) |
| `FOLLOW_META_REFRESH` | `false` | Default for requests that don't set `followMetaRefresh` |
| `ESCALATE_HTTP_429` | `true` | Send a 429 with no challenge markers to the browser tier. `false` returns plain rate limiting to the caller as-is, with `Retry-After` passed through on `/proxy`, so Prowlarr/Jackett can back off |
| `FALLBACK_PROXY_URL` | `None` | Optional Tier 4 fallback proxy URL |
| `FALLBACK_PROXY_URLS` | (empty) | More Tier 4 fallback proxies, comma-separated. Merged with `FALLBACK_PROXY_URL` and rotated round-robin; a proxy that fails cools down before it is picked again. Health is in `/api/stats` (`fallback_proxies`) and `/metrics` (`solverr_fallback_proxies`) |
| `MITM_ENABLED` | `false` | Start the optional authenticated HTTP/HTTPS forward proxy on its separate listener |
| `MITM_HOST` / `MITM_PORT` | `127.0.0.1` / `8192` | Proxy listener address and TCP port; bundled Docker Compose overrides the container address to `0.0.0.0` for same-network clients |
| `MITM_CA_DIR` | `data/proxy-ca` | Persistent CA certificate and private signing key directory; keep `ca.key` private |
| `MITM_PROXY_USERNAME` / `MITM_PROXY_PASSWORD` | unset | Both are required when the forward proxy is enabled; clients authenticate with HTTP Basic proxy auth |
| `MITM_PASSTHROUGH_HOSTS` | Google/YouTube domains | Comma-separated domains (subdomains included) whose HTTPS CONNECTs are tunnelled untouched instead of intercepted, so signed-in Google sessions keep the client's own TLS and IP. Empty string intercepts everything |
| `FALLBACK_PROXY_COOLDOWN_SECONDS` | `60` | How long a failed fallback proxy sits out, doubling per consecutive failure up to 8x. When every proxy is cooling down, the one that recovers first is used |
| `FALLBACK_PROXY_MAX_ATTEMPTS` | `2` | Fallback proxies tried per request while its timeout budget lasts, each through a fresh browser |
| `API_KEY` | `None` | When set, requires a matching `X-Api-Key` header (header only - never a query param) on every endpoint except `/health`, and `/metrics` unless `METRICS_REQUIRE_AUTH=true` |
| `METRICS_REQUIRE_AUTH` | `false` | Require `X-Api-Key` on `/metrics` too, instead of leaving it open for Prometheus scrapers |
| `ALLOW_PRIVATE_NETWORKS` | `false` | Allow initial targets, redirects, and browser subresources that resolve to loopback/RFC1918/link-local/cloud-metadata addresses. |
| `ALLOWED_HOSTS` | (empty) | Comma-separated hostnames exempted from the private-network block above |
| `DENIED_HOSTS` | (empty) | Comma-separated hostnames always rejected, regardless of `ALLOW_PRIVATE_NETWORKS` |
| `MAX_REQUEST_BODY_MB` | `10` | Reject incoming requests whose `Content-Length` exceeds this (`0` disables) |
| `MAX_RESPONSE_BODY_MB` | `50` | Truncate an oversized solved response body before returning it |
| `MAX_SCREENSHOT_MB` | `8` | Drop a captured screenshot instead of returning it if it exceeds this size |
| `CAPTCHA_SOLVER_API_KEY` | `None` | Optional 2Captcha-compatible API key for the Tier 3.5 paid-solver escalation on interactive image challenges |
| `CAPTCHA_SOLVER_BASE_URL` | `https://2captcha.com` | API base URL - point at another provider's 2captcha-compatible endpoint (e.g. CapSolver) here |
| `CAPTCHA_SOLVER_API_V2_URL` | `https://api.2captcha.com` | 2Captcha API v2 (`createTask`) base URL, used for the DataDome slider. That task only runs when the request has a proxy (its own or Tier 4's), since DataDome binds the cookie to the solving IP |
| `ENABLE_MCP` | `true` | Mount the MCP (Model Context Protocol) server at `/mcp` for AI agents - see [MCP Server](#6-mcp-server-post-mcp) |
| `MCP_ALLOWED_HOSTS` | (empty) | Comma-separated Host header values (`host:port` or `host:*`) `/mcp` accepts beyond `localhost`/`127.0.0.1`. Only consulted when `API_KEY` is unset |
| `MCP_ALLOWED_ORIGINS` | (empty) | Comma-separated Origin header values `/mcp` accepts beyond `localhost`/`127.0.0.1`. Only consulted when `API_KEY` is unset |
| `HEADLESS` | `true` | Run browser in headless mode |
| `LOG_LEVEL` | `INFO` | Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |

Caller-supplied or fallback external proxies are treated as trusted: Solverr cannot verify which address a remote proxy reaches after it resolves a target hostname. Fast TLS, Camoufox browser requests, and raw media downloads use the internal `EGRESS_PROXY_PORT` listener; keep this port unpublished.

---

## 🕵️ Verifying Stealth Effectiveness

Automated bot-detection sites aren't part of CI (they're third-party live services - hitting them on every push would be flaky and could look like abuse), but they're the fastest manual check after upgrading Camoufox, changing a launch option (`humanize`, `geoip`, `os`, fingerprint pinning), or editing `app/solver/human_cursor.py`. Point a solved session (`POST /scrape` with `screenshot: true`, or the dashboard's live test bench) at a few of these and confirm nothing regresses:

| Target | Checks |
| :--- | :--- |
| [CreepJS](https://abrahamjuliot.github.io/creepjs/) | Deep fingerprint consistency (canvas/WebGL/fonts/audio) and an overall "trust score" - the most sensitive single check |
| [Sannysoft](https://bot.sannysoft.com/) | Quick automation-flag checklist (`navigator.webdriver`, headless UA, plugin/permission mismatches) |
| [BrowserLeaks](https://browserleaks.com/) | Per-surface fingerprint breakdown (canvas, WebGL, fonts, WebRTC, TCP/IP) |
| [Pixelscan](https://pixelscan.net/) & [Pixelscan Bot Check](https://pixelscan.net/bot-check) | Consistency between IP geolocation and browser-reported timezone/locale - the check `CAMOUFOX_GEOIP_ON_PROXY` is meant to pass |
| [Brotector](https://kaliiiiiiiiii.github.io/brotector/) | Interaction-pattern automation detection (mouse/keyboard event synthesis) - exercises the Bézier cursor path in `human_cursor.py` |
| [Rebrowser bot-detector](https://bot-detector.rebrowser.net/) | Task-driven automation detection |
| [browserscan.net](https://www.browserscan.net/en) | General bot-detection score, alternative to CreepJS |
| [IPRoyal WebRTC leak test](https://iproyal.com/webrtc-leak-test/) | Confirms WebRTC reports the proxy's IP, not the container's real one, when a proxy is set |

A regression on any of these after a Camoufox bump usually means a fingerprint field it randomizes changed shape upstream - check the diff of `python -m camoucat version` and the [Camoucat changelog](https://github.com/daijro/camoucat/releases) first.

---

## 🏎️ Performance Benchmarks

Solverr's CPU-bound hot paths are continuously benchmarked with [CodSpeed](https://app.codspeed.io/rpeters1430/solverr) on every push and pull request, so a change that makes challenge detection, the cookie cache, or request/response handling slower shows up as a regression in the PR instead of as latency on your NAS.

```bash
pip install -r requirements.txt -r requirements-bench.txt
python -m pytest benchmarks/ --codspeed
```

The suite lives in `benchmarks/` and covers multi-WAF challenge detection, the Tier 2 cookie cache and session store, Pydantic request/response handling, `/scrape` HTML extraction, Tier 1 TLS-profile selection, the SSRF guard, Prometheus metrics rendering, and Bézier cursor generation. It runs separately from the unit tests (`python -m unittest discover -s tests`).

---

## 📜 License

MIT License
