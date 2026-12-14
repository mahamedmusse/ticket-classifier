"""Tests for the Flask web app (app.py).

No real API calls are made — a fake Anthropic client is injected via
unittest.mock.patch so the tests run without an API key.
"""
import json
import os

# Set a fake key *before* importing app so app.py's module-level
# `anthropic.Anthropic()` call succeeds at import time.
_FAKE_KEY = "sk-ant-fake-secret-9999-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
os.environ.setdefault("ANTHROPIC_API_KEY", _FAKE_KEY)

from unittest.mock import MagicMock, patch  # noqa: E402

import pytest  # noqa: E402

from app import app as flask_app, limiter  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _mock_response(
    category: str = "Software",
    summary: str = "Application crashes repeatedly.",
    steps: list = None,
):
    """Build a fake anthropic response whose .content[0].text is valid JSON."""
    if steps is None:
        steps = ["Close and reopen the application.", "Restart your computer."]
    r = MagicMock()
    r.content = [MagicMock(type="text", text=json.dumps({"category": category, "summary": summary, "steps": steps}))]
    return r


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def reset_rate_limits():
    """Reset the in-memory limiter counters before every test so tests are
    independent regardless of execution order."""
    try:
        limiter.reset()
    except Exception:
        pass
    yield


@pytest.fixture()
def client():
    flask_app.config["TESTING"] = True
    with flask_app.test_client() as c:
        yield c


@pytest.fixture()
def mock_claude():
    """Patch app._client so no real Anthropic calls are made."""
    with patch("app._client") as mock:
        mock.messages.create.return_value = _mock_response()
        yield mock


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_valid_ticket_returns_category_summary_and_steps(client, mock_claude):
    resp = client.post(
        "/api/classify",
        data=json.dumps({"ticket_text": "My laptop screen went black after the update."}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["category"] == "Software"
    assert body["summary"] == "Application crashes repeatedly."
    assert body["steps"] == ["Close and reopen the application.", "Restart your computer."]
    assert "latency_ms" in body


def test_empty_text_returns_400(client, mock_claude):
    resp = client.post(
        "/api/classify",
        data=json.dumps({"ticket_text": "   "}),
        content_type="application/json",
    )
    assert resp.status_code == 400
    assert "error" in resp.get_json()


def test_text_over_2000_chars_returns_400(client, mock_claude):
    resp = client.post(
        "/api/classify",
        data=json.dumps({"ticket_text": "x" * 2001}),
        content_type="application/json",
    )
    assert resp.status_code == 400
    assert "error" in resp.get_json()


def test_11th_request_in_a_minute_returns_429(mock_claude):
    """The per-IP limit is 10/minute; the 11th must return 429 with a JSON body."""
    with flask_app.test_client() as c:
        for i in range(10):
            r = c.post(
                "/api/classify",
                data=json.dumps({"ticket_text": f"ticket {i}"}),
                content_type="application/json",
            )
            assert r.status_code == 200, f"Request {i + 1} unexpectedly failed: {r.status_code}"

        r = c.post(
            "/api/classify",
            data=json.dumps({"ticket_text": "one more ticket"}),
            content_type="application/json",
        )
        assert r.status_code == 429
        body = r.get_json()
        assert body is not None, "429 response must have a JSON body"
        assert "error" in body


def test_api_key_absent_from_classify_response(client, mock_claude):
    resp = client.post(
        "/api/classify",
        data=json.dumps({"ticket_text": "Printer is jammed."}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    text = resp.get_data(as_text=True)
    assert _FAKE_KEY not in text, "Real API key leaked into /api/classify response"
    assert "sk-ant" not in text, "API key prefix leaked into /api/classify response"


def test_api_key_absent_from_html_page(client):
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert _FAKE_KEY not in html, "Real API key leaked into HTML page"
    assert "sk-ant" not in html, "API key prefix leaked into HTML page"
