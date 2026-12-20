"""Prometheus metrics, exposed on GET /metrics and scraped by Prometheus."""

from prometheus_client import Counter, Gauge, Histogram

HTTP_REQUESTS = Counter(
    "shortlink_http_requests_total",
    "HTTP requests handled, by method, route template and status code.",
    ["method", "route", "status"],
)
HTTP_LATENCY = Histogram(
    "shortlink_http_request_duration_seconds",
    "Time spent handling an HTTP request.",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)
HTTP_IN_PROGRESS = Gauge(
    "shortlink_http_requests_in_progress",
    "HTTP requests currently being handled.",
)
# Business metrics: what the service actually does.
LINKS_CREATED = Counter("shortlink_links_created_total", "Short links created.")
REDIRECTS = Counter(
    "shortlink_redirects_total", "Redirect attempts, by result.", ["result"]
)
LINKS_STORED = Gauge("shortlink_links_stored", "Short links currently stored.")
APP_INFO = Gauge(
    "shortlink_app_info",
    "Build information; the value is always 1.",
    ["service", "version", "environment", "student_name", "student_id"],
)
