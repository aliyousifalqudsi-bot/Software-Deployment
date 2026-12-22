# ShortLink — Package, Deploy and Observe

A small URL-shortener API, packaged, deployed and observed with free industry tools.
ESOF401 Software Deployment and Maintenance, final assignment.

**Student:** Ali Alkudsi · **Student ID:** 20232022826

| Phase | Tool | Configuration |
|---|---|---|
| Packaging | Docker + Docker Compose | [`Dockerfile`](Dockerfile), [`docker-compose.yml`](docker-compose.yml) |
| Deployment (CI/CD) | GitHub Actions → GitHub Container Registry | [`.github/workflows/ci-cd.yml`](.github/workflows/ci-cd.yml) |
| Monitoring | Prometheus + Grafana | [`deploy/prometheus/`](deploy/prometheus), [`deploy/grafana/`](deploy/grafana) |
| Logging (bonus 4th tool) | Grafana Loki + Grafana Alloy | [`deploy/loki/loki-config.yml`](deploy/loki/loki-config.yml), [`deploy/alloy/config.alloy`](deploy/alloy/config.alloy) |

![Architecture](docs/architecture.png)

## The application

Python 3.13 + FastAPI, about 400 lines in [`app/`](app). Links are kept in memory.

| Method & path | What it does | Responses |
|---|---|---|
| `POST /api/links` | Create a short link. Body: `{"url": "https://…", "custom_code": "optional"}` | 201, 409 code taken/reserved, 422 invalid input |
| `GET /{code}` | Redirect to the original URL and count the click | 307, 404 |
| `GET /api/links/{code}` | Statistics for one link (URL, clicks, created time) | 200, 404 |
| `GET /health` | Health of the application: status, version, uptime, links stored | 200 |
| `GET /metrics` | Prometheus metrics (not logged) | 200 |

- **Logs:** one JSON object per line on stdout, level `info` (2xx/3xx), `warning` (4xx) or `error` (5xx), with the student name and ID on every line.
- **Metrics:** `shortlink_http_requests_total` (counter by method, route template, status), `shortlink_http_request_duration_seconds` (histogram), `shortlink_links_created_total`, `shortlink_redirects_total{result}`, `shortlink_links_stored`, `shortlink_app_info`.
- **Tests:** 18 pytest tests in [`tests/`](tests), run by the pipeline.
- **Fault injection for the demo:** `CHAOS_ERROR_RATE` (share of requests that fail with 503, simulating a storage outage) and `CHAOS_MAX_DELAY_MS` (random extra latency). Both are 0 when the app runs outside Compose; [`docker-compose.yml`](docker-compose.yml) defaults them to 5 % and 400 ms so the dashboards and alerts have something to show. `/health` is never affected.

## Run everything

Requirements: Docker Desktop (or Docker Engine with the Compose plugin), Git and Python 3.

```bash
git clone https://github.com/aliyousifalqudsi-bot/Software-Deployment.git
```

```bash
cd Software-Deployment
```

```bash
cp .env.example .env
```

Edit `.env` and choose your own `GRAFANA_ADMIN_PASSWORD` (the name and student ID are already filled in).

```bash
docker compose up -d --build
```

```bash
python scripts/generate_traffic.py --duration 120
```

```bash
python scripts/verify_stack.py
```

`verify_stack.py` runs 10 checks (API health, `/metrics`, Prometheus target and data, alert rules, Loki info and error logs, Grafana data sources and dashboard); every line should say `PASS`. No local Python? Run the traffic generator as a container instead: `docker compose --profile traffic run --rm traffic`.

| URL | What |
|---|---|
| http://localhost:8000/docs | API documentation (Swagger UI) |
| http://localhost:8000/health | Health endpoint |
| http://localhost:8000/metrics | Prometheus metrics |
| http://localhost:9090 | Prometheus (Status → Targets, Alerts) |
| http://localhost:3000 | Grafana — `admin` / your `GRAFANA_ADMIN_PASSWORD`; the ShortLink dashboard is the home page |
| http://localhost:12345 | Grafana Alloy log pipeline |

Try it by hand:

```bash
curl -X POST http://localhost:8000/api/links -H "Content-Type: application/json" -d "{\"url\":\"https://github.com\"}"
```

Stop everything and delete the data:

```bash
docker compose down -v
```

### Run the app alone (without Docker)

```bash
python -m venv .venv
```

Activate it (`source .venv/bin/activate`, or `.venv\Scripts\activate` on Windows), then:

```bash
pip install -r requirements-dev.txt
```

```bash
python -m pytest
```

```bash
uvicorn app.main:app --reload
```

## CI/CD pipeline

`build → test → package → deploy`, on every push and pull request:

1. **Build** – install dependencies, compile and import the app.
2. **Test** – `pytest`, JUnit report kept as an artifact.
3. **Package** – build the Docker image, smoke-test the container (health, create + redirect, metrics, non-root user), and on pushes publish it to `ghcr.io/aliyousifalqudsi-bot/shortlink` with the built-in `GITHUB_TOKEN` (tags: short SHA, branch, `latest` on `main`).
4. **Deploy + verify** – start the whole Compose stack on the runner with that image, send traffic, and fail unless `scripts/verify_stack.py` passes.

No secrets are stored in the repository: locally Grafana's password comes from `.env` (git-ignored); in the pipeline a random one-time password is generated for each run and masked in the log.

## Useful queries

- PromQL, request rate per route: `sum by (route) (rate(shortlink_http_requests_total[1m]))`
- PromQL, p95 latency: `histogram_quantile(0.95, sum by (le) (rate(shortlink_http_request_duration_seconds_bucket[1m])))`
- LogQL, errors only: `{service="api", level="error"} | json`
- LogQL, unknown codes: `{service="api", level="warning"} |= "Unknown short code" | json`

## Repository layout

```
app/                 FastAPI application (main, store, metrics, logging, config)
tests/               pytest tests
Dockerfile           multi-stage, non-root image with HEALTHCHECK
docker-compose.yml   api + Prometheus + Grafana + Loki + Alloy
deploy/              configuration of every tool
scripts/             traffic generator and stack verification
.github/workflows/   CI/CD pipeline
docs/                report, architecture diagram, screenshots, evidence
```
