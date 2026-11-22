from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lincy.web.api import create_router, mount_static
from lincy.web.cache import DashboardSummary
from lincy.web.settings import WebSettings
from lincy.web.state import WebState

_LIVE = {
    "active": True,
    "session_id": "s1",
    "prompt_tokens": 1234,
    "soft_limit": 128_000,
    "hard_limit": 200_000,
}


class _FakeCache:
    def __init__(self) -> None:
        self.live_soft_limit: int | None = None
        self.dashboard_range: tuple[date, date] | None = None

    def get_live_status(self, soft_limit: int) -> dict:
        self.live_soft_limit = soft_limit
        return _LIVE

    def get_dashboard(self, date_from: date, date_to: date) -> DashboardSummary:
        self.dashboard_range = (date_from, date_to)
        return DashboardSummary(
            total_cost=1.5,
            total_turns=3,
            total_sessions=1,
            read_cache_rate=0.5,
            total_cache_write=100,
            write_cache_measurable=True,
            brain_read_cache_rate=0.95,
            daily_costs=[],
            pricing_sources=[],
        )


def _settings(tmp_path: Path) -> WebSettings:
    static_dir = tmp_path / "dist"
    (static_dir / "assets").mkdir(parents=True)
    (static_dir / "index.html").write_text("<html>spa</html>")
    (static_dir / "favicon.svg").write_text("<svg/>")
    (static_dir / "assets" / "app.js").write_text("console.log(1)")
    return WebSettings(
        sessions_dir=tmp_path / "sessions",
        static_dir=static_dir,
        ui_events_path=tmp_path / "ui_events" / "events.jsonl",
        soft_limit_tokens=128_000,
        pricing_url="http://pricing.invalid/prices.json",
        pricing_cache_path=tmp_path / "pricing.json",
        pricing_cache_ttl_hours=24,
    )


@pytest.fixture
def settings(tmp_path) -> WebSettings:
    return _settings(tmp_path)


def _client(settings: WebSettings, state: WebState) -> TestClient:
    app = FastAPI()
    app.include_router(create_router(settings, state))
    mount_static(app, settings)
    return TestClient(app)


def test_live_passes_soft_limit_and_returns_cache_status(settings):
    cache = _FakeCache()
    client = _client(settings, WebState(cache=cache))

    resp = client.get("/api/live")

    assert resp.status_code == 200
    assert resp.json() == _LIVE
    assert cache.live_soft_limit == 128_000


def test_dashboard_passes_range_and_returns_summary(settings):
    cache = _FakeCache()
    client = _client(settings, WebState(cache=cache))

    resp = client.get("/api/dashboard?from=2026-10-01&to=2026-10-06")

    assert resp.status_code == 200
    assert cache.dashboard_range == (date(2026, 10, 1), date(2026, 10, 6))
    payload = resp.json()
    assert payload["total_cost"] == 1.5
    assert payload["brain_read_cache_rate"] == 0.95


def test_cache_routes_return_503_until_cache_is_loaded(settings):
    client = _client(settings, WebState())

    assert client.get("/api/live").status_code == 503
    assert client.get("/api/dashboard").status_code == 503


def test_spa_fallback_serves_index_html_for_unknown_paths(settings):
    client = _client(settings, WebState(cache=_FakeCache()))

    resp = client.get("/monitor/sessions/abc")

    assert resp.status_code == 200
    assert resp.text == "<html>spa</html>"


def test_spa_serves_public_files_and_assets(settings):
    client = _client(settings, WebState(cache=_FakeCache()))

    assert client.get("/favicon.svg").text == "<svg/>"
    assert client.get("/assets/app.js").text == "console.log(1)"


def test_spa_fallback_does_not_serve_files_outside_static_dir(settings, tmp_path):
    (tmp_path / "secret.txt").write_text("secret")
    client = _client(settings, WebState(cache=_FakeCache()))

    resp = client.get("/%2e%2e/secret.txt")

    assert resp.status_code == 200
    assert resp.text == "<html>spa</html>"



def test_dashboard_shape(settings):
    # The dashboard SPA reads exactly these keys (SummaryCards, DailyCacheChart).
    client = _client(settings, WebState(cache=_FakeCache()))

    resp = client.get("/api/dashboard?from=2026-10-01&to=2026-10-06")

    assert resp.status_code == 200
    assert set(resp.json()) == set([
        "total_cost",
        "total_turns",
        "total_sessions",
        "read_cache_rate",
        "brain_read_cache_rate",
        "total_cache_write",
        "write_cache_measurable",
        "daily_costs",
        "pricing_sources",
    ])
