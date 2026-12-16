# Talk to Your Data: Analyst Agent Slackbot

Week 6 capstone project of the AI Workflows Bootcamp: *From Design to Implementation: Building a "Talk to Your Data" Slackbot*.

**Slack app:** Analyst Agent by Alejandro Rincon (`analyst-agent-alejandro-rincon`)
**Repository:** https://github.com/arincons2/capstone-project-slackbot.git

## Overview

The Analyst Agent is a Slackbot that answers natural-language questions about data stored in a PostgreSQL database. A user sends a direct message in Slack (for example, "How many users signed up in January 2026?"). The bot works out which dataset the question refers to, uses PandasAI to query the database, and replies in the same conversation. No SQL knowledge is needed.

Main technologies:

- **Python** (3.10 or 3.11) managed with **Poetry**
- **Slack Bolt** (`slack-bolt`) running in **Socket Mode**
- **PandasAI 3.x** (`pandasai`, `pandasai-sql`, `pandasai-litellm`) with LiteLLM and the `gpt-4.1-mini` model
- **PostgreSQL**, accessed through PandasAI and SQLAlchemy/psycopg2
- **PyYAML** for the dataset (semantic layer) definitions

## Features and architecture

### Components

| Component | Role |
|-----------|------|
| `capstone_project_slackbot/main.py` | Slack entry point. Receives direct messages and sends the replies. |
| `capstone_project_slackbot/engine/` | `pandasai_engine.py` loads the five datasets, selects the right one for a question, runs the PandasAI query and returns the answer. |
| `capstone_project_slackbot/intake/` | Query validation and guardrail (see the note below on its current status). |
| `capstone_project_slackbot/output/` | Error handling and recovery, plus the reasoner that formats results. |
| `datasets/public/` | One `schema.yaml` per dataset: `payments`, `sessions`, `subscriptions`, `trials`, `users`. These are the semantic layer: descriptions, columns and analytical instructions for PandasAI. |
| `eval/` | Evaluation kit that scores the bot against a ground-truth question set. |
| `exports/` | Output folder used by PandasAI. It is git-ignored. |

### Workflow: from Slack message to response

1. `main.py` receives a Slack `message` event. It ignores events with a subtype (edits, deletes, joins), messages from bots (including its own), anything that is not a direct message, and empty text.
2. The bot sends "Analyzing your question… this may take a moment."
3. `ask_question()` in the engine processes the question:
   1. **Special-case rules.** A few question patterns are handled before PandasAI:
      - Direct SQL answers: revenue by plan in June 2026, the month with the highest or lowest payment revenue, and the month with the highest session activity.
      - Fixed refusals for country-level payment revenue and for the country with the most sessions.
   2. **Dataset selection.** If the question names a dataset explicitly (for example `payments: ...` or the word "payments"), that dataset is used. Otherwise an LLM classifier compares the question with the dataset descriptions and returns one dataset, `ambiguous` or `unrelated`. The last two produce a message asking the user to rephrase or explaining that only the five datasets are available.
   3. **Query.** `dataset.chat(question)` asks PandasAI to answer using the selected dataset.
4. The response goes through `output.process_response()`: a failed PandasAI response goes to error handling, and anything else goes to the reasoner.
5. `main.py` sends the text to Slack, truncated to 3000 characters with an "(answer truncated)" notice. If an exception occurs, the traceback is logged and the user gets a safe error message. The bot keeps running.

### Intake: query validation and guardrail

The `intake/` package implements the design's validation and guardrail subsystem:

- **Validation** (`validation.py`) asks an LLM to assess the question against the schemas (`schema_context.py`). It produces a structured result with one of these statuses: `answerable`, `unrelated`, `data_unavailable`, `ambiguous`, `missing_information` or `invalid`. Any malformed reply or error becomes `invalid`.
- **Guardrail** (`guardrail.py`) turns that result into a decision: `ALLOW`, `CLARIFY` or `REJECT`. It is fail-closed: only a fully consistent, clean "answerable" result allows execution. Unrelated or unavailable data is rejected. Ambiguous or incomplete questions get a clarification request. Anything inconclusive asks the user to rephrase.
- `intake_check(question)` combines both steps.

> **Current status:** `intake_check()` is implemented and covered by `intake/test_intake.py`, but `main.py` and `pandasai_engine.py` do not call it yet. The running bot uses the dataset routing described above instead.

### Output: error handling and reasoner

- **Error handling** (`error_handling.py`) turns exceptions and PandasAI error responses into a structured result with a category (`db_connection`, `sql_execution`, `llm_api`, `timeout`, `processing`, `empty_result`, `unexpected_format` or `unknown`), a suggested recovery, and a safe message for Slack. It does not retry or rewrite SQL. It redacts credentials and connection strings from user messages and diagnostics.
- **Reasoner** (`reasoner.py`) formats successful results deterministically, with no LLM call. It re-presents the values already in the result (numbers with thousands separators, dates, tables limited to 20 rows) and cannot change them.

## Prerequisites

- **Python 3.10 or 3.11** (`pyproject.toml` requires `>=3.10,<3.12`)
- **Poetry**
- **A Slack app** with Socket Mode enabled, a bot token and an app-level token (see below)
- **Access to the PostgreSQL database** that holds the `payments`, `sessions`, `subscriptions`, `trials` and `users` tables
- **An OpenAI API key.** The engine uses `gpt-4.1-mini` through LiteLLM, which reads `OPENAI_API_KEY` from the environment.

## Installation and configuration

### 1. Install Poetry (if needed)

**Windows (PowerShell)**:
```powershell
(Invoke-WebRequest -Uri https://install.python-poetry.org -UseBasicParsing).Content | py -
```

**macOS/Linux**:
```bash
curl -sSL https://install.python-poetry.org | python3 -
```

### 2. Install dependencies

```bash
poetry install
```

If you have several Python versions installed:

```bash
poetry env use python3.11
poetry install
```

### 3. Configure environment variables

Create a `.env` file in the project root. It is git-ignored and must never be committed. The repository does not include a `.env.example`, so use this template and fill in your own values:

```env
# PostgreSQL
DB_HOST=
DB_PORT=5432
DB_NAME=
DB_USER=
DB_PASS=

# OpenAI (read by LiteLLM)
OPENAI_API_KEY=

# Slack
SLACK_BOT_TOKEN=
SLACK_APP_TOKEN=
# Optional in Socket Mode
SLACK_SIGNING_SECRET=
```

| Variable | Required | Used for |
|----------|----------|----------|
| `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASS` | Yes | PostgreSQL connection. The engine stops at startup if any is missing. |
| `DB_PORT` | No (default `5432`) | PostgreSQL port |
| `OPENAI_API_KEY` | Yes | LLM calls (PandasAI and the dataset classifier) |
| `SLACK_BOT_TOKEN` | Yes | Slack Bolt app. `main.py` raises an error without it. |
| `SLACK_APP_TOKEN` | Yes | Socket Mode connection. `main.py` raises an error without it. |
| `SLACK_SIGNING_SECRET` | No | Passed to Slack Bolt if present |

### 4. Database connection

The `schema.yaml` files use `${DB_HOST}`, `${DB_NAME}` and `${DB_USER}` placeholders and contain no passwords. At startup the engine reads the `DB_*` variables from `.env`, writes a temporary schema with the real connection, loads each dataset with PandasAI, and deletes the temporary folder immediately.

### 5. Slack application

From the code, the Slack app needs:

- **Socket Mode enabled**, with an app-level token (`SLACK_APP_TOKEN`).
- **A bot token** (`SLACK_BOT_TOKEN`) from installing the app in your workspace.
- **Message events for direct messages**, because the bot subscribes to the `message` event and only answers direct messages (`channel_type == "im"`).

The code does not list the exact OAuth scopes. Configure them in your Slack app settings so the bot can receive and send direct messages.

## Usage

### Start the bot

From the project root:

```bash
poetry run python -m capstone_project_slackbot.main
```

The log shows "Starting Slack bot in Socket Mode..." when it is running. Stop it with `Ctrl+C`.

### Ask questions in Slack

Open a **direct message** with **Analyst Agent** and type a question. No prefix is needed because the dataset is identified automatically. You can start a question with a dataset name (for example `payments: ...`) to force that dataset.

The five datasets are:

| Dataset | Contents |
|---------|----------|
| `users` | `user_id`, `signup_date`, `country`, `device_type` |
| `subscriptions` | `subscription_id`, `user_id`, `plan`, `start_date`, `end_date`, `status` |
| `payments` | `payment_id`, `subscription_id`, `payment_date`, `amount_usd`, `method` |
| `sessions` | `session_id`, `user_id`, `session_date`, `duration_minutes`, `activity_type` |
| `trials` | `trial_id`, `user_id`, `started_at`, `ends_at`, `outcome`, `outcome_at` |

Examples (taken from the evaluation question set):

- How many users signed up in January 2026?
- How much revenue did we collect in June 2026?
- Of the trials that started in August 2026, what percent converted?
- Which plan brought in the most revenue in June 2026?
- What was the average payment amount in USD for card payments?
- Which month had the highest session activity?
- What was the average session duration in minutes for the listen activity type?

Some requests are declined by design, such as listing the email address of every user who cancelled, or country-level payment revenue and session rankings.

## Evaluation

The `eval/` folder measures how often the bot gives the right answer. It is separate from the Slackbot's own functionality: it calls the engine directly (no Slack) and only measures answer quality. Its own documentation is in `eval/README.md`.

| File | Role |
|------|------|
| `ground_truth.yaml` | The test questions. Each has a `kind` (`number`, `text` or `refusal`) and its expected value, accepted terms or refusal expectation. |
| `connect.py` | `ask_bot(question)` calls `ask_question()` from the engine and returns the answer as text. |
| `checks.py` | Deterministic checks (no LLM). `number` passes if any number in the answer is within the tolerance. `text` passes if any accepted term appears as a whole word. `refusal` passes if the answer contains a decline phrase and no `@`. |
| `run_eval.py` | Loads the questions, asks the bot, applies the checks, prints a table and the failures, and saves the run. |

Run the evaluation from the project root:

```bash
poetry run python eval/run_eval.py
```

**Score:** the number of complete questions that passed divided by the number of complete questions. Every question counts the same. Entries with missing fields are skipped and reported.

**Saved runs:** each run is written to its own file in `eval/runs/`, named by date and time (for example `2026-12-15_03-00-36.json`). It records the score, each question, the expected value, the bot's answer and any error. Existing runs are never overwritten.

Each evaluation sends every question through the engine, so it uses LLM and database calls. The checks are simple, so a pass is evidence rather than proof, and models do not always answer the same way.

## Project structure

```
capstone-project-slackbot/
├── capstone_project_slackbot/
│   ├── main.py                    # Slack entry point (Socket Mode)
│   ├── engine/
│   │   └── pandasai_engine.py     # Dataset loading, routing, PandasAI queries
│   ├── intake/
│   │   ├── guardrail.py           # ALLOW / CLARIFY / REJECT decisions
│   │   ├── schema_context.py      # Dataset context for validation
│   │   ├── validation.py          # LLM-based query validation
│   │   └── test_intake.py         # Tests
│   └── output/
│       ├── error_handling.py      # Error categories, safe messages, redaction
│       ├── reasoner.py            # Deterministic answer formatting
│       ├── test_error_handling.py # Tests
│       └── test_reasoner.py       # Tests
├── datasets/public/               # Semantic layer (git-ignored)
│   ├── payments/schema.yaml
│   ├── sessions/schema.yaml
│   ├── subscriptions/schema.yaml
│   ├── trials/schema.yaml
│   └── users/schema.yaml
├── eval/
│   ├── runs/                      # One JSON file per evaluation run
│   ├── checks.py
│   ├── connect.py
│   ├── ground_truth.yaml
│   ├── README.md                  # Documentation of the eval kit
│   └── run_eval.py
├── exports/                       # PandasAI output folder (git-ignored)
├── AGENTS.md                      # Instructions for coding agents
├── PROJECT_CONTEXT.md             # Design and architecture description
├── pandasai_preliminar.ipynb      # Preliminary PandasAI notebook
├── pandasai.log                   # PandasAI log (git-ignored)
├── poetry.lock
├── pyproject.toml
├── .env                           # Local credentials (git-ignored)
└── .gitignore
```

## Additional information

- **`poetry.lock` is committed** so that every user installs identical, tested dependency versions.
- **PandasAI 3.x only.** Syntax from earlier PandasAI versions is not compatible.
- **Secrets:** credentials are read from environment variables and never written in code. `.env` is git-ignored.
- **Git-ignored folders:** `datasets/`, `exports/`, `.env` and `pandasai.log` are not tracked by git. The `schema.yaml` files are therefore needed locally under `datasets/public/` to run the bot.
- **Tests:** `poetry run pytest -q`
- **Lint and format:** `poetry run ruff check --fix` and `poetry run ruff format`
- **Reproducibility:** use the committed `poetry.lock`, the Python version range above, and the same dataset schemas. The code does not use any randomness. LLM answers can still vary between runs.
