"""The HTTP layer: start a run, resume both pauses, download the brief."""

from __future__ import annotations

from fastapi.testclient import TestClient

from talent_scout.service import ScoutService
from talent_scout.store import JsonFileStore

import web.app as webapp


def _client(settings, monkeypatch) -> TestClient:
    service = ScoutService(settings, store=JsonFileStore(settings.store_path))
    monkeypatch.setattr(webapp, "service", service)
    return TestClient(webapp.app)


def test_health_and_meta(settings, monkeypatch):
    client = _client(settings, monkeypatch)
    assert client.get("/api/health").json()["status"] == "ok"
    meta = client.get("/api/meta").json()
    assert meta["jobs_source"]  # multi / adzuna / fixture depending on the environment
    assert meta["llm_mode"]


def test_page_is_served(settings, monkeypatch):
    client = _client(settings, monkeypatch)
    response = client.get("/")
    assert response.status_code == 200
    assert "Talent market scout" in response.text


def test_clarification_pause_and_resume_over_http(settings, monkeypatch):
    client = _client(settings, monkeypatch)
    started = client.post("/api/runs", json={"request": "Engineer, Texas", "review_plan": False}).json()
    assert started["status"] == "awaiting_input"
    assert started["interrupt"]["type"] == "clarification"

    thread = started["thread_id"]
    resumed = client.post(
        f"/api/runs/{thread}/resume",
        json={"answers": {"role_discipline": "Software engineer", "location_scope": "Austin"}},
    ).json()
    assert resumed["brief"]["role_title"] == "Software Engineer"
    assert resumed["brief_markdown"].startswith("# Talent market brief")

    markdown = client.get(f"/api/runs/{thread}/brief.md")
    assert markdown.status_code == 200
    assert "## Run notes" in markdown.text


def test_plan_pause_and_edit_over_http(settings, monkeypatch):
    client = _client(settings, monkeypatch)
    started = client.post("/api/runs", json={"request": "Data Analyst, Bangalore", "review_plan": True}).json()
    assert started["interrupt"]["type"] == "plan_review"

    resumed = client.post(
        f"/api/runs/{started['thread_id']}/resume",
        json={"approved": True, "plan": {"titles": ["Data Analyst"], "days_back": 21}},
    ).json()
    assert resumed["brief"]["run_notes"]["plan"]["days_back"] == 21


def test_unknown_thread_is_404(settings, monkeypatch):
    client = _client(settings, monkeypatch)
    assert client.get("/api/runs/nope").status_code == 404
    assert client.get("/api/runs/nope/brief.md").status_code == 404
