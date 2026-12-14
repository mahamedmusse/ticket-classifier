# IT Ticket Classifier (Python + Flask + Claude)

Classifies IT help desk tickets into one of five categories using Claude, then stores
the results in SQLite.  Ships as both a command-line script (`classify.py`) and a
public web app (`app.py`).

**Stack:** Python · Flask · SQLite · Anthropic Claude API · pytest

---

## How it works

1. `tickets.csv` contains 20 fictional IT tickets, each pre-labelled by hand (`my_label`)
   as an independent answer key.
2. `classify.py` (CLI) or `app.py` (web) sends each ticket to Claude and asks for JSON:
   `{"category": ..., "summary": ..., "steps": [...]}`.
3. The reply is validated: it must be JSON, the category must be one of 5 allowed values,
   the summary can't be empty, and steps must be a list of 1-3 non-empty strings.
   If the reply is malformed it retries once.
4. CLI results are saved in `tickets.db` (steps stored as a JSON array); the web app returns JSON directly and the page shows the steps as a numbered list.
5. `queries.sql` counts tickets by category, calculates accuracy, and lists mismatches.

**Categories:** Hardware · Software · Network · Account Access · Service Request

---

## Run the CLI

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...    # Windows: $env:ANTHROPIC_API_KEY="sk-ant-..."
python classify.py                     # classify + print the report
python classify.py --rerun             # re-classify everything
python -m pytest -q                    # 14 tests, no API key needed
```

The model defaults to `claude-haiku-5-5`.  Override with `CLAUDE_MODEL=<model-id>`.

## Run the web app locally

```bash
export ANTHROPIC_API_KEY=sk-ant-...
python app.py                          # starts on http://localhost:5000
```

---

## Deploy

### One-click on Render (free tier)

1. Push this repo to GitHub (the `.gitignore` blocks all secret files).
2. Go to **render.com → New → Blueprint** and connect your GitHub repo.
   Render reads `render.yaml` automatically.
3. In the Render dashboard for your new service, go to **Environment** and add:
   ```
   ANTHROPIC_API_KEY = sk-ant-your-real-key-here
   ```
   This is set as a *secret variable* — Render encrypts it at rest and it never
   appears in logs, build output, or any file in the repo.
4. Click **Deploy**.  Render gives you a public URL like
   `https://ticket-classifier.onrender.com`.

### Manual (any platform)

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...   # set once on the server, NOT in a file
gunicorn app:app --workers 1
```

---

## Security

### API key protection

| Layer | What it does |
|-------|-------------|
| Server-side only | The key is read from an environment variable at startup. It is never embedded in code, never written to a file, never sent in any HTTP response. |
| `.gitignore` | Blocks `.env` and `.claude/` from ever being committed. |
| Browser isolation | The browser talks to `POST /api/classify` on *your* server; it never contacts Anthropic directly. |
| `render.yaml` | `sync: false` on the key means it must be entered manually in the Render secrets vault, not synced from the repo. |

### Rate limiting

To prevent someone from burning through your Anthropic quota the API endpoint is
double-limited:

| Limit | Scope |
|-------|-------|
| 10 requests / minute | Per visitor IP |
| 100 requests / day | Per visitor IP |
| 300 requests / day | Global across all visitors |

When a limit is hit the server returns HTTP 429 with a JSON error body (never a
bare HTML page).  `ProxyFix` ensures the real visitor IP is used even behind
Render's load balancer.

### Spending cap

Set a **monthly spend limit** in the Anthropic console
(console.anthropic.com → Billing → Usage limits) so that even if the rate limits
are somehow exhausted, your bill is capped at a known maximum.

---

## The SQL that answers "count tickets by category"

```sql
SELECT claude_category AS category, COUNT(*) AS tickets
FROM predictions
GROUP BY claude_category
ORDER BY tickets DESC, category;
```

## My results (fill in after your run)

- Accuracy: __ / 20 (__%)
- Ticket Claude got "wrong": #__
  - My label: ______ · Claude: ______
  - Why: ______
  - Who's right? ______

## Design notes

- **Fixed category list + definitions in the prompt** — the model can't invent new categories.
- **JSON output + validation** — LLM output is untrusted input; validate before storing.
- **Retry once on bad output** — one bad reply doesn't crash the batch.
- **Idempotent CLI** — skips already-classified tickets unless `--rerun` is passed.
- **Tests use a fake client** — all 14 tests run without an API key.
