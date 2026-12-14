"""Flask web app for the IT ticket classifier.

The ANTHROPIC_API_KEY is read exclusively from the server environment — it is
never sent to or visible from the browser.

Usage (local):
  export ANTHROPIC_API_KEY=sk-ant-...
  python app.py

Production:
  Set ANTHROPIC_API_KEY as a *secret* environment variable on your hosting
  platform (Render, Railway, Fly.io, …), then deploy.  Never put it in a file.
"""
import os
import time

import anthropic
from flask import Flask, jsonify, render_template, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.middleware.proxy_fix import ProxyFix

# Import shared logic from the CLI module so there is only one source of truth.
from classify import CATEGORIES, classify_ticket

MAX_TICKET_CHARS = 2_000

# ---------------------------------------------------------------------------
# App + middleware
# ---------------------------------------------------------------------------
app = Flask(__name__)

# ProxyFix teaches Flask/Limiter to trust the real visitor IP that Render
# (and most reverse proxies) forward in X-Forwarded-For.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1)

# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],        # no blanket default; we set them per route
    storage_uri="memory://",  # in-process store; fine for single gunicorn worker
)

# ---------------------------------------------------------------------------
# Claude client — created once at startup; key comes from the environment only
# ---------------------------------------------------------------------------
try:
    _client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from environment
except Exception as exc:
    raise RuntimeError(
        "ANTHROPIC_API_KEY is not set. "
        "Export it as an environment variable before starting the server."
    ) from exc


# ---------------------------------------------------------------------------
# Error handlers
# ---------------------------------------------------------------------------
@app.errorhandler(429)
def ratelimit_handler(e):
    """Return a friendly JSON body instead of the default HTML 429 page."""
    return jsonify({"error": "Rate limit exceeded. Please slow down and try again later."}), 429


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    return render_template("index.html", categories=CATEGORIES)


@app.route("/api/classify", methods=["POST"])
@limiter.limit("10 per minute; 100 per day")               # per visitor IP
@limiter.limit("300 per day", key_func=lambda: "global")   # across all visitors
def api_classify():
    """Accepts JSON {"ticket_text": "..."} and returns the classification."""
    data = request.get_json(silent=True)
    if not data or "ticket_text" not in data:
        return jsonify({"error": "Request body must be JSON with a 'ticket_text' field."}), 400

    ticket_text = str(data["ticket_text"]).strip()
    if not ticket_text:
        return jsonify({"error": "ticket_text cannot be empty."}), 400
    if len(ticket_text) > MAX_TICKET_CHARS:
        return jsonify({"error": f"ticket_text exceeds {MAX_TICKET_CHARS} characters."}), 400

    t0 = time.time()
    try:
        category, summary, steps = classify_ticket(_client, ticket_text)
    except Exception as exc:
        app.logger.error("Classification failed: %s", exc)
        return jsonify({"error": "Classification failed. Please try again."}), 500

    return jsonify({
        "category": category,
        "summary": summary,
        "steps": steps,
        "latency_ms": int((time.time() - t0) * 1000),
    })


# ---------------------------------------------------------------------------
# Entry point (local dev only — production uses gunicorn via Procfile)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
