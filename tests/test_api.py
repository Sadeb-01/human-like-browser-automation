"""HTTP API surface (skipped when the api extras are not installed)."""

from __future__ import annotations

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from hba.api import create_app  # noqa: E402


@pytest.fixture
def client(agent_config, tmp_path):
    schedules = tmp_path / "schedules.json"
    schedules.write_text('{"schedules": [{"name": "nightly", "cron": "0 3 * * *", "goal": "g"}]}')
    return TestClient(create_app(agent_config, str(schedules)))


def test_console_and_health(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "HBA console" in page.text
    assert client.get("/health").json()["ok"] is True


def test_task_listing_and_validation(client):
    assert client.get("/tasks").json() == {"tasks": []}
    assert client.post("/tasks", json={"goal": ""}).status_code == 400
    assert client.get("/tasks/nope").status_code == 404
    assert client.post("/tasks/nope/approve", json={"allow": True}).status_code == 404
    assert client.delete("/tasks/nope").status_code == 404


def test_unknown_webhook_is_404(client):
    assert client.post("/hooks/missing").status_code == 404


def test_api_token_is_enforced(client, monkeypatch):
    monkeypatch.setenv("HBA_API_TOKEN", "sekrit")
    assert client.post("/tasks", json={"goal": "x"}).status_code == 401
    assert client.post("/hooks/nightly", headers={"Authorization": "Bearer sekrit"}).status_code == 200
