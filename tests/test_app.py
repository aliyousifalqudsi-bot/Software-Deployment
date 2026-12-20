"""Automated tests for ShortLink, run by `pytest` locally and in the CI pipeline."""

import dataclasses
import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.config import load_settings
from app.logging_setup import JsonFormatter
from app.main import create_app


def make_client(**overrides) -> TestClient:
    settings = dataclasses.replace(load_settings(), base_url="http://sho.rt", **overrides)
    return TestClient(create_app(settings), follow_redirects=False)


@pytest.fixture
def client() -> TestClient:
    return make_client()


class Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@pytest.fixture
def request_logs():
    handler = Capture()
    logger = logging.getLogger("shortlink.request")
    logger.addHandler(handler)
    yield handler.records
    logger.removeHandler(handler)


# ---------------- health ----------------
def test_health_reports_ok(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["links_stored"] == 0
    assert "uptime_seconds" in body


# ---------------- create / redirect / stats ----------------
def test_create_link_returns_short_url(client):
    response = client.post("/api/links", json={"url": "https://example.com/a/long/path"})
    assert response.status_code == 201
    body = response.json()
    assert len(body["code"]) == 6
    assert body["short_url"] == f"http://sho.rt/{body['code']}"
    assert body["url"] == "https://example.com/a/long/path"


def test_redirect_and_click_count(client):
    code = client.post("/api/links", json={"url": "https://example.com/"}).json()["code"]

    first = client.get(f"/{code}")
    client.get(f"/{code}")

    assert first.status_code == 307
    assert first.headers["location"] == "https://example.com/"
    assert client.get(f"/api/links/{code}").json()["clicks"] == 2


def test_custom_code(client):
    response = client.post("/api/links", json={"url": "https://example.com", "custom_code": "esof401"})
    assert response.status_code == 201
    assert client.get("/esof401").status_code == 307


def test_duplicate_custom_code_is_409(client):
    client.post("/api/links", json={"url": "https://a.example", "custom_code": "dup"})
    response = client.post("/api/links", json={"url": "https://b.example", "custom_code": "dup"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CODE_TAKEN"


def test_reserved_code_is_409(client):
    response = client.post("/api/links", json={"url": "https://a.example", "custom_code": "health"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CODE_RESERVED"


@pytest.mark.parametrize("payload", [
    {"url": "not a url"},
    {"url": "ftp://example.com"},
    {"url": "https://example.com", "custom_code": "a b"},
    {},
])
def test_invalid_input_is_422(client, payload):
    response = client.post("/api/links", json=payload)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_unknown_code_is_404(client):
    assert client.get("/nope123").status_code == 404
    assert client.get("/api/links/nope123").status_code == 404


# ---------------- observability ----------------
def test_metrics_endpoint(client):
    client.post("/api/links", json={"url": "https://example.com"})
    client.get("/missing")
    text = client.get("/metrics").text

    assert 'shortlink_http_requests_total{method="POST",route="/api/links",status="201"}' in text
    assert 'route="/{code}"' in text          # template, not the raw path
    assert "/missing" not in text
    assert "shortlink_http_request_duration_seconds_bucket" in text
    assert "shortlink_links_created_total" in text
    assert 'shortlink_redirects_total{result="not_found"}' in text


def test_metrics_scrape_is_not_logged(client, request_logs):
    client.get("/metrics")
    assert request_logs == []


@pytest.mark.parametrize(("path", "level"), [("/health", logging.INFO), ("/missing", logging.WARNING)])
def test_log_level_follows_status(client, request_logs, path, level):
    client.get(path)
    assert request_logs[-1].levelno == level


def test_request_log_is_structured_json(client, request_logs):
    response = client.get("/health")
    settings = dataclasses.replace(load_settings(), student_name="Test Student", student_id="123")
    line = json.loads(JsonFormatter(settings).format(request_logs[-1]))

    assert line["level"] == "info"
    assert line["route"] == "/health"
    assert line["status"] == 200
    assert line["request_id"] == response.headers["x-request-id"]
    assert line["student_name"] == "Test Student"
    assert line["student_id"] == "123"


# ---------------- fault injection ----------------
def test_chaos_errors_return_503_and_log_error(request_logs):
    client = make_client(chaos_error_rate=1.0)
    response = client.post("/api/links", json={"url": "https://example.com"})

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "STORAGE_UNAVAILABLE"
    assert request_logs[-1].levelno == logging.ERROR
    assert client.get("/health").status_code == 200   # health is never affected


def test_chaos_is_off_by_default(client):
    for _ in range(20):
        assert client.post("/api/links", json={"url": "https://example.com"}).status_code == 201
