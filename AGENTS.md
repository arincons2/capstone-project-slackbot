# AGENTS.md
 
## Project overview
An autonomous, AI-powered *talk-to-your-data* agent designed to help users retrieve insights and answers from a database through natural-language questions.

## Commands
- Install dependencies: `poetry install`
- Run Python with `poetry run python`, never the system Python.
- Run tests: `poetry run pytest -q`
- Lint and format: `poetry run ruff check --fix` and `poetry run ruff format`
 
## Working with data
 
## Conventions
- Use paths relative to the project root, never absolute paths.
- Set `random_state=42` wherever randomness is involved.
- PandasAI version requirement: Always use PandasAI version 3.x (not older versions) when creating, modifying, or reviewing PandasAI-related code. Never assume that syntax or examples from previous PandasAI versions are compatible with v3.

## Ask first
- Before installing a new dependency.
- Before deleting or overwriting any data file.
- Never write credentials into code. Read them from environment variables.