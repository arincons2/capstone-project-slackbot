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

## Semantic Layer Instructions
The semantic layer describes the tables, their keys and how they connect. PandasAI 3.x ignores its custom YAML keys (`measures`, `derived_dimensions`, `golden_queries`, relationships), so `capstone_project_slackbot/engine/pandasai_engine.py` injects the relevant parts into the SQL-generation prompt. When you write, modify or review SQL, or the engine code that builds that context, follow the same rules.

Before generating SQL:

1. Identify the tables required to answer the question.
2. Read the corresponding table schemas (`datasets/public/<table>/schema.yaml`: grain, primary key, role, columns, measures, derived dimensions and golden queries).
3. If multiple tables are required, consult `datasets/public/relationships.yaml`. Tables that are not directly related may be connected only through a path of documented relationships (for example `payments` -> `subscriptions` -> `users`).
4. Consult `datasets/public/cross_table_queries.yaml` for relevant Golden Queries. Use them as patterns to adapt (period, grouping), not as text to copy. They reference relationships by name and do not redefine join conditions.
5. Always use documented join conditions (`join_condition` in `relationships.yaml`) exactly as written. Use the documented `join_type`, except that a LEFT JOIN from the parent table is appropriate when the question needs rows without a match, as the relationship's analytical guidance describes.
6. Consider table grain and relationship cardinality. `cardinality` is what the schema guarantees; `observed_cardinality` only describes the current data and is not a business rule.
7. Avoid fanout and double counting. Joining from the referencing table to the referenced table does not multiply rows; the reverse direction does. When tables of different grains are combined, aggregate each table separately first and use `COUNT(DISTINCT ...)` for entity counts.
8. Use the documented measures and derived dimensions (`measures` and `derived_dimensions` in each `schema.yaml`) whenever applicable instead of redefining them.
9. Do not invent relationships or join conditions.
10. If the required relationship is not documented, do not silently assume a join. Report the limitation (the engine answers with `NO_RELATIONSHIP_MESSAGE`) or ask for the relationship to be documented.

Note: SQL executed through PandasAI uses dataset names without the `public.` schema prefix; the engine removes the prefix from the example SQL it gives the model.

## Ask first
- Before installing a new dependency.
- Before deleting or overwriting any data file.
- Never write credentials into code. Read them from environment variables.