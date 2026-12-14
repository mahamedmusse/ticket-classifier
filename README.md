# AI Ticket Classifier (Python + SQL + Claude)

Sorts IT help desk tickets with Claude, stores the results in SQLite, and checks Claude's
answers against my own labels.

**Stack:** Python, SQLite, Anthropic Claude API, pytest

## How it works

1. `tickets.csv` has 20 fictional IT tickets. I labeled each one myself (`my_label`) **before**
   running the model, so my labels are an independent answer key.
2. `classify.py` sends each ticket to Claude and asks for JSON:
   `{"category": ..., "summary": ...}`.
3. The reply is validated: it must be JSON, the category must be one of 5 allowed values, and
   the summary can't be empty. If the reply is malformed, it retries once.
4. Results are saved in the `predictions` table in `tickets.db`.
5. `queries.sql` counts tickets by category, calculates accuracy against my labels, and lists
   the mismatches.

**Categories:** Hardware · Software · Network · Account Access · Service Request

## Run it

```bash
pip install anthropic pytest
export ANTHROPIC_API_KEY=sk-ant-...    # Windows PowerShell: $env:ANTHROPIC_API_KEY="sk-ant-..."
python classify.py                     # classify + print the report
python classify.py --rerun             # classify everything again
python -m pytest -q                    # 8 tests, no API key needed (uses a fake client)
```

The model defaults to `claude-haiku-5-5`. To change it, set `CLAUDE_MODEL`.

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
  - Fix: ______

## Talking points

**Design choices**

- **Fixed category list + definitions in the prompt:** the model can't invent new categories,
  and the definitions remove guesswork.
- **JSON output + validation:** LLM output is untrusted input, so I check it before it goes into
  the database.
- **temperature = 0:** the same ticket gets the same answer, so results are repeatable.
- **Retry once on bad output:** one bad reply doesn't crash the batch, and failures are logged.
- **Skips tickets that are already classified:** rerunning doesn't waste API calls (it's
  idempotent).
- **Tests use a fake client:** I can test my logic without paying for API calls.

**How to explain a mistake (pick your real one)**

Many disagreements happen on **ambiguous tickets**, where two categories are both reasonable.
For example, ticket 14 ("install Tableau") could be *Software* or *Service Request*, and ticket
7 (webcam black only in Teams) could be *Hardware* or *Software*. The useful questions are:

1. Was Claude actually wrong, or was my label debatable?
2. What in the ticket text misled it?
3. How would I fix it? Options include a clearer category definition, a few labeled examples in
   the prompt (few-shot), a "confidence" field so unsure tickets go to a human, or allowing a
   secondary category.

**What I'd do next**

- Use more tickets and have a second person label them, to measure how often humans agree.
- Track accuracy per category, or build a confusion matrix.
- Add confidence scores and send low-confidence tickets to a human.
- Process tickets with the Batch API to cut cost.
- Connect it to a real ticketing system like ServiceNow.
