#!/usr/bin/env python3
"""Check that the running docker compose stack is wired together correctly.

Run after `docker compose up -d` and `generate_traffic.py`:

    python scripts/verify_stack.py

It asks each tool for evidence instead of trusting that containers started:
  * API      - /health answers and /metrics has request counters
  * Prometheus - the shortlink target is UP and has request data
  * Prometheus - the alert rules are loaded
  * Loki     - error-level log lines from the API are searchable
  * Grafana  - both data sources and the dashboard were provisioned
Exits with status 1 if any check fails (used by the CI deploy stage).
"""

import argparse
import base64
import json
import os
import sys
import time
import urllib.parse
import urllib.request


def get(url: str, auth: tuple[str, str] | None = None) -> tuple[int, str]:
    request = urllib.request.Request(url)
    if auth:
        token = base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
        request.add_header("Authorization", f"Basic {token}")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read().decode()
    except Exception as error:  # noqa: BLE001 - report any failure as a failed check
        return 0, str(error)


def prom_value(base: str, query: str) -> float:
    status, body = get(f"{base}/api/v1/query?" + urllib.parse.urlencode({"query": query}))
    if status != 200:
        return float("nan")
    result = json.loads(body)["data"]["result"]
    return float(result[0]["value"][1]) if result else 0.0


def loki_count(base: str, query: str) -> int:
    params = urllib.parse.urlencode({"query": query, "limit": 1000, "since": "1h"})
    status, body = get(f"{base}/loki/api/v1/query_range?{params}")
    if status != 200:
        return 0
    return sum(len(stream["values"]) for stream in json.loads(body)["data"]["result"])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--prometheus", default="http://localhost:9090")
    parser.add_argument("--loki", default="http://localhost:3100")
    parser.add_argument("--grafana", default="http://localhost:3000")
    parser.add_argument("--retries", type=int, default=12, help="attempts, 5 s apart")
    args = parser.parse_args()
    grafana_auth = ("admin", os.getenv("GRAFANA_ADMIN_PASSWORD", "admin"))

    checks = {
        "API health endpoint returns 200": lambda: get(f"{args.api}/health")[0] == 200,
        "API /metrics exposes request counter": lambda: "shortlink_http_requests_total{"
        in get(f"{args.api}/metrics")[1],
        "Prometheus target shortlink is UP": lambda: prom_value(
            args.prometheus, 'up{job="shortlink"}') == 1,
        "Prometheus has stored API requests": lambda: prom_value(
            args.prometheus, 'sum(shortlink_http_requests_total{job="shortlink"})') > 0,
        "Prometheus has stored 5xx errors": lambda: prom_value(
            args.prometheus, 'sum(shortlink_http_requests_total{status=~"5.."})') > 0,
        "Prometheus loaded 3 alert rules": lambda: get(f"{args.prometheus}/api/v1/rules")[1].count(
            '"type":"alerting"') == 3,
        "Loki has info logs from the API": lambda: loki_count(
            args.loki, '{service="api", level="info"}') > 0,
        "Loki has error logs from the API": lambda: loki_count(
            args.loki, '{service="api", level="error"}') > 0,
        "Grafana has Prometheus + Loki data sources": lambda: all(
            name in get(f"{args.grafana}/api/datasources", grafana_auth)[1]
            for name in ('"uid":"prometheus"', '"uid":"loki"')),
        "Grafana dashboard is provisioned": lambda: get(
            f"{args.grafana}/api/dashboards/uid/shortlink", grafana_auth)[0] == 200,
    }

    failed = []
    for name, check in checks.items():
        for attempt in range(args.retries):
            if check():
                print(f"PASS  {name}")
                break
            time.sleep(5)
        else:
            print(f"FAIL  {name}")
            failed.append(name)

    print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
