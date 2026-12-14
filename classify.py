"""Classify IT support tickets with Claude and store the results in SQLite.

Steps:
  1. Load 20 fictional tickets (with my own labels) from tickets.csv into SQLite
  2. Send each ticket to Claude -> get back a category + one-sentence summary (JSON)
  3. Validate the answer and save it in the `predictions` table
  4. Print the counts by category, accuracy vs. my labels, and every mismatch

Usage:
  export ANTHROPIC_API_KEY=sk-ant-...      (Windows: set ANTHROPIC_API_KEY=...)
  python classify.py
  python classify.py --rerun               # re-classify tickets already done
"""
import anthropic
import argparse
import csv
import json
import os
import sqlite3
import time

DB_PATH = "tickets.db"
CSV_PATH = "tickets.csv"
MODEL = os.getenv("CLAUDE_MODEL", "claude-haiku-5-5")

CATEGORIES = ["Hardware", "Software", "Network", "Account Access", "Service Request"]

SYSTEM_PROMPT = f"""You are an IT help desk assistant that triages support tickets.

Choose exactly ONE category:
- Hardware: physical equipment is broken or malfunctioning (laptop, monitor, printer, phone)
- Software: an application or the operating system crashes, errors, or misbehaves
- Network: connectivity problems (Wi-Fi, VPN, shared drives, blocked websites)
- Account Access: login, password, MFA, or permission problems
- Service Request: asking for something new (equipment, software install, access for a new hire)

Also suggest 2-3 short first steps the user can safely try while waiting for IT.
Rules for steps:
- Safe actions only: restarting apps, rebooting, checking cables, clearing a browser cache.
- Never suggest opening hardware, deleting files, or changing security/account settings.
- If nothing safe applies (e.g. a Service Request), return exactly one step: "Wait for IT to contact you."

Reply with ONLY a JSON object, no other text:
{{"category": "<one of {CATEGORIES}>", "summary": "<one sentence, max 15 words>", "steps": ["<step 1>", "<step 2>"]}}"""


# ----------------------------------------------------------------- database
def setup_database(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS tickets (
            ticket_id   INTEGER PRIMARY KEY,
            ticket_text TEXT NOT NULL,
            my_label    TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS predictions (
            ticket_id       INTEGER PRIMARY KEY REFERENCES tickets(ticket_id),
            claude_category TEXT NOT NULL,
            summary         TEXT NOT NULL,
            model           TEXT NOT NULL,
            latency_ms      INTEGER,
            classified_at   TEXT DEFAULT CURRENT_TIMESTAMP
        );
    """)
    # Add steps column to databases created before this feature was added.
    existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(predictions)")}
    if "steps" not in existing_cols:
        conn.execute("ALTER TABLE predictions ADD COLUMN steps TEXT")
        conn.commit()


def load_tickets(conn, csv_path=CSV_PATH):
    with open(csv_path, newline="", encoding="utf-8") as f:
        rows = [(int(r["ticket_id"]), r["ticket_text"], r["my_label"]) for r in csv.DictReader(f)]
    for _, _, label in rows:
        assert label in CATEGORIES, f"Bad label in CSV: {label}"
    conn.executemany("INSERT OR REPLACE INTO tickets VALUES (?, ?, ?)", rows)
    conn.commit()
    return len(rows)


# ------------------------------------------------------------------- Claude
def ask_claude(client, ticket_text):
    """Send one ticket to Claude and return the raw text reply.

    Extended-thinking responses include ThinkingBlock objects before the
    actual TextBlock.  We collect every block whose type is "text" and join
    them; if none exist the response is unusable so we raise ValueError.
    """
    response = client.messages.create(
        model=MODEL,
        max_tokens=2048,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": f"Ticket:\n{ticket_text}"}],
    )
    text_parts = [block.text for block in response.content if block.type == "text"]
    if not text_parts:
        raise ValueError(
            f"Claude response contained no text block (stop_reason={response.stop_reason!r})"
        )
    return "".join(text_parts)


def parse_reply(reply):
    """Turn Claude's reply into (category, summary, steps). Raises ValueError if invalid."""
    start, end = reply.find("{"), reply.rfind("}")  # tolerate extra text around the JSON
    if start == -1 or end == -1:
        raise ValueError(f"No JSON found in reply: {reply!r}")
    data = json.loads(reply[start:end + 1])
    category = data.get("category", "").strip()
    summary = data.get("summary", "").strip()
    steps = data.get("steps", [])
    if category not in CATEGORIES:
        raise ValueError(f"Invalid category: {category!r}")
    if not summary:
        raise ValueError("Empty summary")
    if not isinstance(steps, list) or not (1 <= len(steps) <= 3):
        raise ValueError(f"steps must be a list of 1-3 items, got: {steps!r}")
    if not all(isinstance(s, str) and s.strip() for s in steps):
        raise ValueError("Each step must be a non-empty string")
    return category, summary, [s.strip() for s in steps]


def classify_ticket(client, ticket_text, retries=1):
    """Ask Claude, validate the answer, retry once if it is malformed."""
    for attempt in range(retries + 1):
        reply = ask_claude(client, ticket_text)
        try:
            return parse_reply(reply)
        except (ValueError, json.JSONDecodeError) as err:
            print(f"   invalid reply (attempt {attempt + 1}): {err}")
    raise RuntimeError("Claude did not return a valid answer")


def classify_all(conn, client, rerun=False):
    query = "SELECT ticket_id, ticket_text FROM tickets"
    if not rerun:  # skip tickets that already have a prediction
        query += " WHERE ticket_id NOT IN (SELECT ticket_id FROM predictions)"
    todo = conn.execute(query + " ORDER BY ticket_id").fetchall()
    print(f"Classifying {len(todo)} tickets with {MODEL} ...")

    for ticket_id, text in todo:
        t0 = time.time()
        try:
            category, summary, steps = classify_ticket(client, text)
        except Exception as err:  # one bad ticket should not stop the batch
            print(f"   #{ticket_id}: FAILED - {err}")
            continue
        latency = int((time.time() - t0) * 1000)
        conn.execute(
            "INSERT OR REPLACE INTO predictions "
            "(ticket_id, claude_category, summary, model, latency_ms, steps) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (ticket_id, category, summary, MODEL, latency, json.dumps(steps)),
        )
        conn.commit()
        print(f"   #{ticket_id:>2}  {category:<16} {summary}")


# ------------------------------------------------------------------- report
def run_query(conn, name):
    """Run a named query from queries.sql."""
    with open("queries.sql", encoding="utf-8") as f:
        blocks = f.read().split("-- name: ")[1:]
    queries = {b.split("\n", 1)[0].strip(): b.split("\n", 1)[1] for b in blocks}
    cur = conn.execute(queries[name])
    cols = [c[0] for c in cur.description]
    return cols, cur.fetchall()


def print_table(cols, rows):
    widths = [max(len(str(c)), *(len(str(r[i])) for r in rows)) if rows else len(c)
              for i, c in enumerate(cols)]
    print("  ".join(str(c).ljust(w) for c, w in zip(cols, widths)))
    for r in rows:
        print("  ".join(str(v).ljust(w) for v, w in zip(r, widths)))


def report(conn):
    print("\n=== Tickets by category (Claude) ===")
    print_table(*run_query(conn, "count_by_category"))
    print("\n=== Claude vs. my labels ===")
    print_table(*run_query(conn, "accuracy"))
    print("\n=== Mismatches ===")
    cols, rows = run_query(conn, "mismatches")
    print_table(cols, rows) if rows else print("None, Claude agreed with every label.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rerun", action="store_true", help="re-classify all tickets")
    args = parser.parse_args()

    conn = sqlite3.connect(DB_PATH)
    setup_database(conn)
    print(f"Loaded {load_tickets(conn)} tickets into {DB_PATH}")

    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment
    classify_all(conn, client, rerun=args.rerun)
    report(conn)
    conn.close()


if __name__ == "__main__":
    main()
