#!/usr/bin/env python3
"""Send a realistic mix of requests to the ShortLink API.

Standard library only, so it runs anywhere:

    python scripts/generate_traffic.py                      # 60 s against localhost:8000
    python scripts/generate_traffic.py --duration 300 --rps 10

Most requests succeed (create links, follow them, read stats). Some are
client errors (404 unknown code, 409 duplicate code, 422 invalid URL), and
when CHAOS_ERROR_RATE > 0 the API also answers some requests with 503, so
the dashboard and the log search show info, warning and error entries.
"""

import argparse
import http.client
import json
import random
import string
import time
import urllib.error
import urllib.request
from collections import Counter

SITES = ["https://www.python.org/doc/", "https://grafana.com/docs/loki/latest/",
         "https://prometheus.io/docs/introduction/overview/", "https://docs.docker.com/compose/",
         "https://docs.github.com/actions", "https://example.com/some/very/long/path?with=query"]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # report the 307 itself instead of following it


OPENER = urllib.request.build_opener(NoRedirect)


def call(base: str, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json",
                                              "User-Agent": "shortlink-traffic/1.0"})
    try:
        with OPENER.open(request, timeout=10) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as error:
        return error.code, {}
    except (urllib.error.URLError, http.client.HTTPException, OSError):
        # Connection refused/reset (e.g. the API is still starting) or a
        # timeout: report status 0 and carry on instead of crashing.
        return 0, {}


def random_code(n: int = 7) -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=n))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--duration", type=float, default=60, help="seconds to run (default 60)")
    parser.add_argument("--rps", type=float, default=5, help="requests per second (default 5)")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")

    deadline = time.time() + 60
    while call(base, "GET", "/health")[0] != 200:
        if time.time() > deadline:
            raise SystemExit(f"{base} did not become healthy within 60 s")
        time.sleep(1)

    codes: list[str] = []
    statuses: Counter = Counter()
    actions: Counter = Counter()
    scenarios = [
        (15, "create link"), (40, "follow link"), (15, "read stats"), (10, "health"),
        (8, "unknown code (404)"), (4, "duplicate custom code (409)"), (4, "invalid url (422)"),
        (4, "custom code"),
    ]
    weights = [w for w, _ in scenarios]
    end = time.time() + args.duration
    print(f"Sending ~{args.rps:g} req/s to {base} for {args.duration:g}s ...")
    while time.time() < end:
        action = random.choices(scenarios, weights=weights)[0][1]
        if action in ("follow link", "read stats") and not codes:
            action = "create link"
        if action == "create link":
            status, body = call(base, "POST", "/api/links", {"url": random.choice(SITES)})
            if status == 201:
                codes.append(body["code"])
        elif action == "custom code":
            status, body = call(base, "POST", "/api/links", {"url": random.choice(SITES), "custom_code": random_code()})
            if status == 201:
                codes.append(body["code"])
        elif action == "follow link":
            status, _ = call(base, "GET", "/" + random.choice(codes))
        elif action == "read stats":
            status, _ = call(base, "GET", "/api/links/" + random.choice(codes))
        elif action == "health":
            status, _ = call(base, "GET", "/health")
        elif action == "unknown code (404)":
            status, _ = call(base, "GET", "/" + random_code(5))
        elif action == "duplicate custom code (409)":
            status, _ = call(base, "POST", "/api/links", {"url": random.choice(SITES), "custom_code": "esof401"})
        else:  # invalid url (422)
            status, _ = call(base, "POST", "/api/links", {"url": "not-a-url"})
        statuses[status] += 1
        actions[action] += 1
        time.sleep(1 / args.rps)

    print(f"\nSent {sum(statuses.values())} requests, {len(codes)} links created")
    print("By status: " + ", ".join(f"{code}={count}" for code, count in sorted(statuses.items())))
    for name, count in actions.most_common():
        print(f"  {count:5d}  {name}")


if __name__ == "__main__":
    main()
