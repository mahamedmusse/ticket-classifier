"""Tests run without an API key by using a fake Claude client."""
import json
import os
import sqlite3
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
import classify  # noqa: E402


def _text_block(text):
    return SimpleNamespace(type="text", text=text)

def _thinking_block(thinking="Let me reason through this."):
    return SimpleNamespace(type="thinking", thinking=thinking)


class FakeClient:
    """Mimics anthropic.Anthropic().messages.create with scripted replies.

    Each entry in `replies` is either a plain string (returned as a single
    text block) or a list of SimpleNamespace blocks (returned as-is), which
    lets tests simulate a thinking block preceding the text block.
    """
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0
        self.messages = self

    _ALLOWED = {"model", "max_tokens", "system", "messages"}

    def create(self, **kwargs):
        unexpected = set(kwargs) - self._ALLOWED
        if unexpected:
            raise TypeError(f"Unexpected keyword arguments: {unexpected}")
        self.calls += 1
        reply = self.replies.pop(0) if self.replies else self.default
        if isinstance(reply, tuple):         # (block_list, stop_reason)
            content, stop_reason = reply
        elif isinstance(reply, list):        # pre-built block list, default stop_reason
            content, stop_reason = reply, "end_turn"
        else:                               # plain text string → single text block
            content, stop_reason = [_text_block(reply)], "end_turn"
        return SimpleNamespace(content=content, stop_reason=stop_reason)

    default = json.dumps({
        "category": "Hardware",
        "summary": "Device problem.",
        "steps": ["Restart the device.", "Check all cable connections."],
    })


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    classify.setup_database(c)
    classify.load_tickets(c)
    return c


def test_loads_20_labeled_tickets(conn):
    assert conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 20


def test_parse_valid_reply_with_extra_text():
    reply = 'Sure! {"category": "Network", "summary": "VPN drops.", "steps": ["Restart the VPN client.", "Reboot your router."]}'
    cat, summ, steps = classify.parse_reply(reply)
    assert cat == "Network"
    assert summ == "VPN drops."
    assert steps == ["Restart the VPN client.", "Reboot your router."]


@pytest.mark.parametrize("bad", [
    # original cases — still invalid after the steps addition
    '{"category": "Printer", "summary": "x"}',           # bad category (also missing steps)
    "I think this is hardware",                            # no JSON at all
    '{"category": "Network", "summary": ""}',             # empty summary
    # new cases — invalid steps
    '{"category": "Network", "summary": "VPN drops.", "steps": []}',
    '{"category": "Network", "summary": "VPN drops.", "steps": "restart router"}',
    '{"category": "Network", "summary": "VPN drops.", "steps": ["a", "b", "c", "d"]}',
    '{"category": "Network", "summary": "VPN drops.", "steps": ["ok", ""]}',
])
def test_parse_rejects_invalid_replies(bad):
    with pytest.raises((ValueError, json.JSONDecodeError)):
        classify.parse_reply(bad)


def test_retry_after_malformed_reply():
    good = json.dumps({
        "category": "Software",
        "summary": "Excel crashes.",
        "steps": ["Close and reopen Excel.", "Restart your computer."],
    })
    client = FakeClient(["not json", good])
    result = classify.classify_ticket(client, "Excel crashes")
    assert result == ("Software", "Excel crashes.", ["Close and reopen Excel.", "Restart your computer."])
    assert client.calls == 2


def test_full_run_counts_accuracy_and_mismatches(conn):
    labels = [r[0] for r in conn.execute("SELECT my_label FROM tickets ORDER BY ticket_id")]
    replies = [
        json.dumps({"category": l, "summary": "ok", "steps": ["Restart your device."]})
        for l in labels
    ]
    replies[6] = json.dumps({
        "category": "Hardware",
        "summary": "Webcam black in Teams.",
        "steps": ["Check the camera connection."],
    })
    classify.classify_all(conn, FakeClient(replies))

    cols, rows = classify.run_query(conn, "accuracy")
    assert rows[0] == (20, 19, 95.0)
    _, mism = classify.run_query(conn, "mismatches")
    assert [(r[0], r[1], r[2]) for r in mism] == [(7, "Software", "Hardware")]
    _, counts = classify.run_query(conn, "count_by_category")
    assert sum(n for _, n in counts) == 20


def test_steps_saved_as_json_in_db(conn):
    steps = ["Restart the device.", "Check cable connections."]
    reply = json.dumps({"category": "Hardware", "summary": "Device broken.", "steps": steps})
    classify.classify_all(conn, FakeClient([reply] + [
        json.dumps({"category": "Hardware", "summary": "ok.", "steps": ["Restart."]})
    ] * 19))
    raw = conn.execute("SELECT steps FROM predictions WHERE ticket_id = 1").fetchone()[0]
    assert json.loads(raw) == steps


def test_already_classified_tickets_are_skipped(conn):
    client = FakeClient([])
    classify.classify_all(conn, client)
    classify.classify_all(conn, client)  # second run should do nothing
    assert client.calls == 20


def test_setup_database_adds_steps_column_to_existing_db():
    """setup_database must safely add the steps column to a pre-existing DB."""
    conn = sqlite3.connect(":memory:")
    # Create the old schema without steps
    conn.executescript("""
        CREATE TABLE tickets (ticket_id INTEGER PRIMARY KEY, ticket_text TEXT NOT NULL, my_label TEXT NOT NULL);
        CREATE TABLE predictions (
            ticket_id INTEGER PRIMARY KEY, claude_category TEXT NOT NULL,
            summary TEXT NOT NULL, model TEXT NOT NULL,
            latency_ms INTEGER, classified_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
    """)
    # Must not raise, and must add the column
    classify.setup_database(conn)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(predictions)")}
    assert "steps" in cols
    # Calling again must also not raise (column already exists)
    classify.setup_database(conn)


def test_ask_claude_handles_thinking_block():
    """ask_claude must skip ThinkingBlocks and return only the text content."""
    text = json.dumps({
        "category": "Network",
        "summary": "VPN keeps dropping.",
        "steps": ["Restart the VPN client.", "Reboot your router."],
    })
    # Simulate a response where a thinking block precedes the text block
    client = FakeClient([[_thinking_block("I should pick Network."), _text_block(text)]])
    cat, summ, steps = classify.classify_ticket(client, "My VPN drops every hour.")
    assert cat == "Network"
    assert summ == "VPN keeps dropping."
    assert steps == ["Restart the VPN client.", "Reboot your router."]


def test_ask_claude_raises_if_no_text_block():
    """ask_claude must raise ValueError when the response has no text block at all."""
    client = FakeClient([[_thinking_block("thinking only, no text block")]])
    with pytest.raises((ValueError, RuntimeError)):
        classify.classify_ticket(client, "Some ticket.")


def test_ask_claude_error_message_includes_stop_reason():
    """When max_tokens is exhausted the error message must name the stop_reason."""
    # Simulate a response that hit the token limit before producing a text block
    client = FakeClient([([_thinking_block("still reasoning...")], "max_tokens")])
    with pytest.raises((ValueError, RuntimeError), match="max_tokens"):
        classify.classify_ticket(client, "Some ticket.")
