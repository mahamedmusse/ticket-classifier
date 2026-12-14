"""Tests run without an API key by using a fake Claude client."""
import json
import os
import sqlite3
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
import classify  # noqa: E402


class FakeClient:
    """Mimics anthropic.Anthropic().messages.create with scripted replies."""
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
        text = self.replies.pop(0) if self.replies else self.default
        return SimpleNamespace(content=[SimpleNamespace(text=text)])

    default = json.dumps({"category": "Hardware", "summary": "Device problem."})


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    classify.setup_database(c)
    classify.load_tickets(c)
    return c


def test_loads_20_labeled_tickets(conn):
    assert conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 20


def test_parse_valid_reply_with_extra_text():
    cat, summ = classify.parse_reply('Sure! {"category": "Network", "summary": "VPN drops."}')
    assert (cat, summ) == ("Network", "VPN drops.")


@pytest.mark.parametrize("bad", ['{"category": "Printer", "summary": "x"}',
                                 "I think this is hardware", '{"category": "Network", "summary": ""}'])
def test_parse_rejects_invalid_replies(bad):
    with pytest.raises((ValueError, json.JSONDecodeError)):
        classify.parse_reply(bad)


def test_retry_after_malformed_reply():
    client = FakeClient(["not json", json.dumps({"category": "Software", "summary": "Excel crashes."})])
    assert classify.classify_ticket(client, "Excel crashes") == ("Software", "Excel crashes.")
    assert client.calls == 2


def test_full_run_counts_accuracy_and_mismatches(conn):
    labels = [r[0] for r in conn.execute("SELECT my_label FROM tickets ORDER BY ticket_id")]
    replies = [json.dumps({"category": l, "summary": "ok"}) for l in labels]
    replies[6] = json.dumps({"category": "Hardware", "summary": "Webcam black in Teams."})  # one miss
    classify.classify_all(conn, FakeClient(replies))

    cols, rows = classify.run_query(conn, "accuracy")
    assert rows[0] == (20, 19, 95.0)
    _, mism = classify.run_query(conn, "mismatches")
    assert [(r[0], r[1], r[2]) for r in mism] == [(7, "Software", "Hardware")]
    _, counts = classify.run_query(conn, "count_by_category")
    assert sum(n for _, n in counts) == 20


def test_already_classified_tickets_are_skipped(conn):
    client = FakeClient([])
    classify.classify_all(conn, client)
    classify.classify_all(conn, client)  # second run should do nothing
    assert client.calls == 20
