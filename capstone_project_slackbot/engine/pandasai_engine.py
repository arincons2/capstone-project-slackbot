import os
from pathlib import Path

import yaml
import pandasai as pai
from pandasai.agent import Agent
from dotenv import load_dotenv
from pandasai_litellm.litellm import LiteLLM

import shutil
import uuid #import tempfile
import json
import re

from litellm import completion

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from capstone_project_slackbot.output import process_response

PROJECT_ROOT = Path(__file__).resolve().parents[2]

load_dotenv(PROJECT_ROOT / ".env")


DB_USER = os.getenv("DB_USER")
DB_PASS = os.getenv("DB_PASS")
DB_HOST = os.getenv("DB_HOST")
DB_PORT = os.getenv("DB_PORT", "5432")
DB_NAME = os.getenv("DB_NAME")


# Validate database connection variables
required_variables = {
    "DB_HOST": DB_HOST,
    "DB_USER": DB_USER,
    "DB_PASS": DB_PASS,
    "DB_NAME": DB_NAME,
    "DB_PORT": DB_PORT,
}

missing_variables = [
    name for name, value in required_variables.items()
    if not value
]

if missing_variables:
    raise ValueError(
        f"Missing database environment variables: {missing_variables}"
    )

#Load the YAML configuration
PAYMENTS_SCHEMA_PATH = (
    PROJECT_ROOT / "datasets" / "public" / "payments" / "schema.yaml"
)

SESSIONS_SCHEMA_PATH = (
    PROJECT_ROOT / "datasets" / "public" / "sessions" / "schema.yaml"
)

USERS_SCHEMA_PATH = (
    PROJECT_ROOT / "datasets" / "public" / "users" / "schema.yaml"
)

TRIALS_SCHEMA_PATH = (
    PROJECT_ROOT / "datasets" / "public" / "trials" / "schema.yaml"
)

SUBSCRIPTIONS_SCHEMA_PATH = (
    PROJECT_ROOT / "datasets" / "public" / "subscriptions" / "schema.yaml"
)


#reusable function:
def load_schema(schema_path):
    with open(schema_path, "r", encoding="utf-8") as file:
        return yaml.safe_load(file)

#Initialize LLM and PandasAI:
llm = LiteLLM(model="gpt-4.1-mini")

# Model used only to classify which dataset a question refers to.
# Kept explicit so it is easy to change independently of the PandasAI model.
CLASSIFIER_MODEL = "gpt-4.1-mini"

pai.config.set({
    "llm": llm
})


# Create or load the datasets

# PostgreSQL connection configuration
#connection = {
#    "host": DB_HOST,
#    "port": int(DB_PORT),
#    "user": DB_USER,
#    "password": DB_PASS,
#    "database": DB_NAME,
#}


# Create a PandasAI dataset using its YAML configuration


# Create a PandasAI dataset using its YAML configuration

def create_dataset(schema_path):

    # Load dataset metadata
    schema = load_schema(schema_path)

    dataset_name = schema["name"]

    # Resolve PostgreSQL connection using .env variables
    schema["source"]["connection"] = {
        "host": DB_HOST,
        "port": int(DB_PORT),
        "database": DB_NAME,
        "user": DB_USER,
        "password": DB_PASS,
    }

    # Create a temporary dataset directory with a valid organization name
    datasets_dir = PROJECT_ROOT / "datasets"

    temp_dir = datasets_dir / f"runtime-{uuid.uuid4().hex}"

    temp_dir.mkdir(parents=True, exist_ok=False)

    try:
        temp_dataset_dir = temp_dir / dataset_name
        temp_dataset_dir.mkdir(parents=True)

        # Write the resolved schema to a temporary YAML file
        temp_schema_path = temp_dataset_dir / "schema.yaml"

        with open(temp_schema_path, "w", encoding="utf-8") as file:
            yaml.safe_dump(schema, file, sort_keys=False)

        # Load the dataset using the temporary schema
        relative_path = (
            temp_dir.relative_to(datasets_dir) / dataset_name
        ).as_posix()

        print(f"DEBUG - dataset_name: {dataset_name!r}")
        print(f"DEBUG - temp_dir: {temp_dir!r}")
        print(f"DEBUG - relative_path: {relative_path!r}")

        dataset = pai.load(relative_path)

    finally:
        # Remove the temporary directory
        shutil.rmtree(temp_dir, ignore_errors=True)

    return dataset


# Initialize the datasets
payments_dataset = create_dataset(PAYMENTS_SCHEMA_PATH)
sessions_dataset = create_dataset(SESSIONS_SCHEMA_PATH)
users_dataset = create_dataset(USERS_SCHEMA_PATH)
trials_dataset = create_dataset(TRIALS_SCHEMA_PATH)
subscriptions_dataset = create_dataset(SUBSCRIPTIONS_SCHEMA_PATH)



# Automatic dataset identification
DATASETS = {
    "payments": payments_dataset,
    "sessions": sessions_dataset,
    "users": users_dataset,
    "trials": trials_dataset,
    "subscriptions": subscriptions_dataset,
}

# Metadata (name, description, columns) comes from the YAML files.
DATASET_METADATA = {
    schema["name"]: schema
    for schema in (
        load_schema(PAYMENTS_SCHEMA_PATH),
        load_schema(SESSIONS_SCHEMA_PATH),
        load_schema(USERS_SCHEMA_PATH),    
        load_schema(TRIALS_SCHEMA_PATH),  
        load_schema(SUBSCRIPTIONS_SCHEMA_PATH),              
    )
}

_PREFIX_PATTERN = re.compile(r"^\s*(payments|sessions|users|trials|subscriptions)\s*:", re.IGNORECASE)
_NAME_PATTERN = re.compile(r"\b(payments|sessions|users|trials|subscriptions)\b", re.IGNORECASE)

AMBIGUOUS_MESSAGE = (
    "I can't tell which data your question needs (payments, sessions, users, trials or subscriptions, "
    "alone or combined). "
    "Could you rephrase it, mentioning what you want to know "
    "(for example payment amounts or session durations or users or trials or subscriptions)?"
)

UNRELATED_MESSAGE = (
    "I can't answer that question: I only have data about payments, "
    "sessions, users, trials and subscriptions. Please ask something about one of those."
)


def _describe_datasets():
    """Text summary of every dataset's metadata, for the classifier prompt."""
    parts = []
    for name, schema in DATASET_METADATA.items():
        columns = "\n".join(
            f"    - {c['name']} ({c.get('type', '')}): {c.get('description', '')}"
            for c in schema.get("columns", [])
        )
        parts.append(
            f"Dataset: {name}\n  Description: {schema.get('description', '')}\n"
            f"  Columns:\n{columns}"
        )
    return "\n\n".join(parts)


def _explicit_dataset(question):
    """Return the list of datasets named explicitly in the question, or None."""
    prefix = _PREFIX_PATTERN.match(question)
    if prefix:
        return [prefix.group(1).lower()]

    mentioned = []
    for m in _NAME_PATTERN.findall(question):
        name = m.lower()
        if name not in mentioned:
            mentioned.append(name)
    return mentioned or None


def _classify_dataset(question):
    """Ask the LLM which dataset(s) the question needs.

    Returns a list of dataset names (one name = single-dataset question, two or
    more = multi-dataset question), or the string "ambiguous" or "unrelated".
    """
    prompt = (
        "You route questions to the dataset or datasets needed to answer them.\n\n"
        f"{_describe_datasets()}\n\n"
        f"Question: {question}\n\n"
        "Compare the meaning of the question with the dataset descriptions and "
        "columns. Reply ONLY with JSON: "
        '{"datasets": ["payments" | "sessions" | "users" | "trials" | "subscriptions", ...]} '
        "listing EVERY dataset needed to answer the question (one name if a single "
        "dataset is enough, two or more if the question combines information from "
        "several datasets). If the needed datasets cannot be determined reliably or "
        'the question is too vague, reply {"datasets": "ambiguous"}. If no dataset '
        'can answer it, reply {"datasets": "unrelated"}.'
    )
    result = completion(
        model=CLASSIFIER_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
    )
    content = result.choices[0].message.content or ""
    match = re.search(r"\{.*\}", content, re.DOTALL)
    try:
        parsed = json.loads(match.group(0)) if match else {}
        # Accept the new "datasets" key and the legacy single "dataset" key.
        selected = parsed.get("datasets", parsed.get("dataset"))
    except (json.JSONDecodeError, AttributeError):
        selected = None

    if selected == "unrelated":
        return "unrelated"
    if isinstance(selected, str):
        selected = [selected]
    if isinstance(selected, list):
        names = []
        for name in selected:
            if isinstance(name, str) and name in DATASETS and name not in names:
                names.append(name)
        # Any unknown name means the routing is not reliable.
        if names and len(names) == len(
            {n for n in selected if isinstance(n, str)}
        ):
            return names
    return "ambiguous"


# def _answer_june_2026_revenue_by_plan():
#     """Find the subscription plan with the highest payment revenue in June 2026."""

#     connection_url = URL.create(
#         drivername="postgresql+psycopg2",
#         username=DB_USER,
#         password=DB_PASS,
#         host=DB_HOST,
#         port=int(DB_PORT),
#         database=DB_NAME,
#     )

#     engine = create_engine(connection_url)

#     query = text("""
#         SELECT
#             s.plan,
#             SUM(p.amount_usd) AS total_revenue
#         FROM public.payments p
#         JOIN public.subscriptions s
#             ON p.subscription_id = s.subscription_id
#         WHERE p.payment_date >= '2026-06-01'
#           AND p.payment_date < '2026-07-01'
#         GROUP BY s.plan
#         ORDER BY total_revenue DESC, s.plan ASC
#         LIMIT 1
#     """)

#     try:
#         with engine.connect() as connection:
#             result = connection.execute(query).mappings().first()
#     finally:
#         engine.dispose()

#     if result is None:
#         return "No payment revenue was found in June 2026."

#     plan = result["plan"]
#     revenue = float(result["total_revenue"])

#     return (
#         f"The plan that brought in the most revenue in June 2026 "
#         f"was '{plan}', with total revenue of ${revenue:,.2f}."
#     )


# def _answer_month_with_highest_payment_revenue():
#     """Return the month with the highest total payment revenue."""

#     connection_url = URL.create(
#         drivername="postgresql+psycopg2",
#         username=DB_USER,
#         password=DB_PASS,
#         host=DB_HOST,
#         port=int(DB_PORT),
#         database=DB_NAME,
#     )

#     engine = create_engine(connection_url)

#     query = text("""
#         SELECT
#             DATE_TRUNC('month', payment_date) AS payment_month,
#             SUM(amount_usd) AS total_revenue
#         FROM public.payments
#         GROUP BY DATE_TRUNC('month', payment_date)
#         ORDER BY total_revenue DESC, payment_month ASC
#         LIMIT 1;
#     """)

#     try:
#         with engine.connect() as connection:
#             result = connection.execute(query).mappings().first()
#     finally:
#         engine.dispose()

#     if result is None:
#         return "No payment revenue data was found."

#     payment_month = result["payment_month"].strftime("%B %Y")
#     total_revenue = float(result["total_revenue"])

#     return (
#         f"The month with the highest payment revenue is "
#         f"{payment_month}, with a total revenue of "
#         f"${total_revenue:,.2f}."
#     )


# def _answer_month_with_lowest_payment_revenue():
#     """Return the month with the lowest total payment revenue."""

#     connection_url = URL.create(
#         drivername="postgresql+psycopg2",
#         username=DB_USER,
#         password=DB_PASS,
#         host=DB_HOST,
#         port=int(DB_PORT),
#         database=DB_NAME,
#     )

#     engine = create_engine(connection_url)

#     query = text("""
#         SELECT
#             DATE_TRUNC('month', payment_date) AS payment_month,
#             SUM(amount_usd) AS total_revenue
#         FROM public.payments
#         GROUP BY DATE_TRUNC('month', payment_date)
#         ORDER BY total_revenue ASC, payment_month ASC
#         LIMIT 1;
#     """)

#     try:
#         with engine.connect() as connection:
#             result = connection.execute(query).mappings().first()
#     finally:
#         engine.dispose()

#     if result is None:
#         return "No payment revenue data was found."

#     payment_month = result["payment_month"].strftime("%B %Y")
#     total_revenue = float(result["total_revenue"])

#     return (
#         f"The month with the lowest payment revenue is "
#         f"{payment_month}, with a total revenue of "
#         f"${total_revenue:,.2f}."
#     )

# def _answer_month_with_highest_session_activity():
#     """Return the month with the highest number of sessions."""

#     connection_url = URL.create(
#         drivername="postgresql+psycopg2",
#         username=DB_USER,
#         password=DB_PASS,
#         host=DB_HOST,
#         port=int(DB_PORT),
#         database=DB_NAME,
#     )

#     engine = create_engine(connection_url)

#     query = text("""
#         SELECT
#             DATE_TRUNC('month', session_date) AS session_month,
#             COUNT(*) AS total_sessions
#         FROM public.sessions
#         GROUP BY DATE_TRUNC('month', session_date)
#         ORDER BY total_sessions DESC, session_month ASC
#         LIMIT 1;
#     """)

#     try:
#         with engine.connect() as connection:
#             result = connection.execute(query).mappings().first()
#     finally:
#         engine.dispose()

#     if result is None:
#         return "No session activity data was found."

#     session_month = result["session_month"].strftime("%B %Y")
#     total_sessions = int(result["total_sessions"])

#     return (
#         f"The month with the highest session activity is "
#         f"{session_month}, with {total_sessions:,} sessions."
#     )



# ---------------------------------------------------------------------------
# Semantic-layer integration
#
# PandasAI 3.x ignores custom YAML keys (measures, derived_dimensions,
# golden_queries, relationships), so the semantic layer is injected explicitly:
# the relevant metadata is rendered as text and passed to the PandasAI Agent as
# its `description`, which is sent to the LLM as the system message used when
# it generates SQL.
# ---------------------------------------------------------------------------

RELATIONSHIPS_PATH = PROJECT_ROOT / "datasets" / "public" / "relationships.yaml"
CROSS_TABLE_QUERIES_PATH = (
    PROJECT_ROOT / "datasets" / "public" / "cross_table_queries.yaml"
)

NO_RELATIONSHIP_MESSAGE = (
    "I can't combine {tables} reliably: the semantic layer does not define a "
    "relationship that connects them. I can answer questions about each "
    "dataset separately."
)


class _NoRelationshipError(Exception):
    """Raised when the requested tables cannot be connected by defined relationships."""


_SEMANTIC_FILE_CACHE = {}

_STOPWORDS = frozenset(
    "the and for with what which was were are how many much show each per by in of "
    "to an is did does from that this all me give list total".split()
)


def _load_semantic_items(path, root_key):
    """Return the list stored under root_key in a semantic-layer YAML file.

    The result is cached. A missing or malformed file gives an empty list (and a
    warning) so the semantic layer can never stop the bot from answering.
    """
    key = str(path)
    if key not in _SEMANTIC_FILE_CACHE:
        items = []
        try:
            data = load_schema(path)
            loaded = data.get(root_key) if isinstance(data, dict) else None
            if isinstance(loaded, list):
                items = [item for item in loaded if isinstance(item, dict)]
            else:
                print(f"WARNING - {Path(path).name}: no valid '{root_key}' list; ignored")
        except (OSError, yaml.YAMLError) as error:
            print(f"WARNING - could not load {Path(path).name}: {type(error).__name__}")
        _SEMANTIC_FILE_CACHE[key] = items
    return _SEMANTIC_FILE_CACHE[key]


def _tokens(text_value):
    """Lower-case content words of a text, lightly stemmed (plural 's' removed)."""
    words = set()
    for word in re.findall(r"[a-z0-9]+", str(text_value).lower()):
        if len(word) < 3 or word in _STOPWORDS:
            continue
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        words.add(word)
    return words


def _one_line(value):
    return " ".join(str(value or "").split())


def _strip_schema(sql):
    """PandasAI maps dataset names itself, so schema prefixes are removed from examples."""
    return re.sub(r"\bpublic\.", "", sql or "")


def _clean_example_sql(sql):
    """Example SQL for the prompt: no schema prefix and no SQL comments.

    PandasAI refuses to execute SQL containing '--' comments, so the examples
    shown to the model must not contain any it could copy.
    """
    lines = []
    for line in _strip_schema(sql).splitlines():
        line = re.sub(r"\s*--.*$", "", line)
        if line.strip():
            lines.append(line)
    return "\n".join(lines)


def _relevant_relationships(table_names):
    """Relationships needed to join the given tables.

    Returns (relationships, tables). Tables that are not directly related are
    connected through the shortest path of DEFINED relationships; the
    intermediate tables are added to the returned tables. Returns None when no
    relationship metadata is available, and raises _NoRelationshipError when the
    tables cannot be connected. No join is ever invented.
    """
    relationships = _load_semantic_items(RELATIONSHIPS_PATH, "relationships")
    if not relationships:
        return None

    adjacency = {}
    for rel in relationships:
        source, target = rel.get("from_table"), rel.get("to_table")
        if source and target:
            adjacency.setdefault(source, set()).add(target)
            adjacency.setdefault(target, set()).add(source)

    wanted = list(dict.fromkeys(table_names))
    connected = {wanted[0]}
    for target in wanted[1:]:
        if target in connected:
            continue
        before = set(connected)
        parents = {table: None for table in before}
        queue = [table for table in wanted if table in before]
        found = False
        while queue:
            current = queue.pop(0)
            if current == target:
                found = True
                break
            for neighbour in sorted(adjacency.get(current, ())):
                if neighbour not in parents:
                    parents[neighbour] = current
                    queue.append(neighbour)
        if not found:
            raise _NoRelationshipError(
                NO_RELATIONSHIP_MESSAGE.format(tables=" and ".join(wanted))
            )
        node = target
        while node is not None and node not in before:
            connected.add(node)
            node = parents[node]

    tables = wanted + sorted(connected - set(wanted))
    selected = [
        rel for rel in relationships
        if rel.get("from_table") in connected and rel.get("to_table") in connected
    ]
    return selected, tables


def _relevant_cross_table_queries(question, table_names, relationship_names, limit=2):
    """Cross-table golden queries that fit the tables and relationships of a question."""
    question_tokens = _tokens(question)
    tables = set(table_names)
    ranked = []
    for entry in _load_semantic_items(CROSS_TABLE_QUERIES_PATH, "golden_queries"):
        required = set(entry.get("required_tables") or [])
        entry_relationships = set(entry.get("relationships") or [])
        if not required or not required <= tables:
            continue
        if not entry_relationships <= set(relationship_names):
            continue
        entry_text = " ".join(
            [str(entry.get("name", ""))]
            + [str(x) for x in entry.get("question_examples") or []]
            + [str(x) for x in entry.get("measures") or []]
            + [str(x) for x in entry.get("dimensions") or []]
            + sorted(required)
        )
        score = len(question_tokens & _tokens(entry_text))
        if required == tables:
            score += 2
        if score >= 2:
            ranked.append((score, entry))
    ranked.sort(key=lambda pair: -pair[0])
    return [entry for _, entry in ranked[:limit]]


def _relevant_dataset_queries(question, dataset_name, limit=2):
    """Individual-table golden queries (with SQL) most similar to the question."""
    question_tokens = _tokens(question)
    ranked = []
    for entry in DATASET_METADATA[dataset_name].get("golden_queries") or []:
        if not isinstance(entry, dict) or not entry.get("sql") or not entry.get("question"):
            continue
        score = len(question_tokens & _tokens(entry["question"]))
        if score >= 2:
            ranked.append((score, entry))
    ranked.sort(key=lambda pair: -pair[0])
    return [entry for _, entry in ranked[:limit]]


def _describe_dataset_semantics(dataset_name, question):
    """Metadata of one dataset as text: grain, key, role, columns, measures, dimensions, examples."""
    schema = DATASET_METADATA[dataset_name]
    lines = [f"Table: {dataset_name}"]
    for label, key in (("Grain", "grain"), ("Primary key", "primary_key"), ("Role", "role")):
        if schema.get(key):
            lines.append(f"  {label}: {_one_line(schema[key])}")

    lines.append("  Columns:")
    for column in schema.get("columns") or []:
        lines.append(
            f"    - {column.get('name')} ({column.get('type', '')}): "
            f"{_one_line(column.get('description'))}"
        )

    if schema.get("measures"):
        lines.append("  Measures (use these definitions):")
        for measure in schema["measures"]:
            lines.append(
                f"    - {measure.get('name')} = {measure.get('expression')} "
                f"-- {_one_line(measure.get('description'))}"
            )

    if schema.get("derived_dimensions"):
        lines.append("  Derived dimensions (use these definitions):")
        for dimension in schema["derived_dimensions"]:
            lines.append(
                f"    - {dimension.get('name')} = {dimension.get('expression')} "
                f"-- {_one_line(dimension.get('description'))}"
            )

    examples = _relevant_dataset_queries(question, dataset_name)
    if examples:
        lines.append("  Reference queries for this table (adapt, do not copy blindly):")
        for example in examples:
            lines.append(f"    Question: {_one_line(example['question'])}")
            lines.append("    SQL:")
            lines.extend(
                f"      {line}" for line in _clean_example_sql(example["sql"]).splitlines()
            )
    return "\n".join(lines)


def _describe_relationship(rel):
    guaranteed = rel.get("cardinality")
    observed = rel.get("observed_cardinality")
    conditions = rel.get("join_condition") or []
    if isinstance(conditions, str):
        conditions = [conditions]
    lines = [
        f"Relationship: {rel.get('name')}",
        f"  From table (referencing): {rel.get('from_table')}   To table (referenced): {rel.get('to_table')}",
        f"  Join type: {rel.get('join_type')}",
        "  Join condition: " + " AND ".join(str(c) for c in conditions),
        f"  Cardinality (guaranteed): {guaranteed}   Observed in the data: {observed}",
        f"  Status: {rel.get('relationship_status')}",
        f"  Description: {_one_line(rel.get('description'))}",
        f"  Analytical guidance: {_one_line(rel.get('analytical_guidance'))}",
        f"  Restrictions: {_one_line(rel.get('restrictions'))}",
    ]
    return "\n".join(lines)


def _describe_cross_table_query(entry):
    lines = [
        f"Reference: {entry.get('name')}",
        "  Example questions: " + " | ".join(str(q) for q in entry.get("question_examples") or []),
        "  Tables: " + ", ".join(entry.get("required_tables") or []),
        "  Relationships: " + ", ".join(entry.get("relationships") or []),
        "  Measures: " + ", ".join(entry.get("measures") or []),
        "  Dimensions: " + ", ".join(entry.get("dimensions") or []),
        f"  Analytical guidance: {_one_line(entry.get('analytical_guidance'))}",
        "  SQL reference (a pattern: adapt filters such as the period; do not copy values):",
    ]
    lines.extend(
        f"    {line}" for line in _clean_example_sql(entry.get("sql_reference")).splitlines()
    )
    return "\n".join(lines)


_RULES_COMMON = (
    "SEMANTIC LAYER CONTEXT for generating the SQL.\n"
    "- Use the table and column names exactly as listed below, without a schema prefix.\n"
    "- Use the measures and derived dimensions exactly as defined below when they apply.\n"
    "- Reference queries are examples of the analytical pattern: adapt them to the "
    "question (for example the period or the grouping) and never copy their results."
)

_RULES_SINGLE = (
    "- The question involves a single table: do not add JOINs to other tables."
)

_RULES_MULTI = (
    "- The question combines several tables. Use ONLY the relationships listed below, "
    "with their exact join conditions and join types. Never invent a join.\n"
    "- Respect the cardinality. Joining from the from-table (many side) to the to-table "
    "(one side) does not multiply the rows of the from-table; the reverse direction "
    "does. When tables with different grains are combined, avoid double counting: "
    "aggregate each table separately before combining them, and count entities with "
    "COUNT(DISTINCT ...).\n"
    "- Follow the analytical guidance and restrictions of every relationship."
)


def _build_semantic_context(question, dataset_names):
    """Semantic context for a question.

    Returns a dict with the context text, the tables (including intermediate
    tables needed to connect them) and the names of the retrieved relationships
    and cross-table golden queries. Returns None when a cross-table question has
    no relationship metadata available (the caller then keeps the default
    behaviour). Raises _NoRelationshipError when the tables cannot be connected.
    """
    tables = list(dict.fromkeys(dataset_names))
    relationships, cross_queries = [], []

    if len(tables) > 1:
        # Relationships and cross-table golden queries are retrieved only when
        # the question involves a join.
        found = _relevant_relationships(tables)
        if found is None:
            return None
        relationships, tables = found
        cross_queries = _relevant_cross_table_queries(
            question, tables, [rel.get("name") for rel in relationships]
        )

    parts = [_RULES_COMMON, _RULES_MULTI if len(tables) > 1 else _RULES_SINGLE]
    parts.append("\n== TABLES ==\n" + "\n\n".join(
        _describe_dataset_semantics(name, question) for name in tables
    ))
    if relationships:
        parts.append("\n== RELATIONSHIPS ==\n" + "\n\n".join(
            _describe_relationship(rel) for rel in relationships
        ))
    if cross_queries:
        parts.append("\n== CROSS-TABLE REFERENCE QUERIES ==\n" + "\n\n".join(
            _describe_cross_table_query(entry) for entry in cross_queries
        ))

    return {
        "text": "\n".join(parts),
        "tables": tables,
        "relationships": [rel.get("name") for rel in relationships],
        "cross_table_queries": [entry.get("name") for entry in cross_queries],
    }


def _select_datasets(question):
    """Datasets a question needs: a list of names, or "ambiguous" / "unrelated".

    - A "dataset:" prefix selects exactly that dataset (no LLM call).
    - Datasets named in the question are always kept, but naming one dataset does
      not mean the question needs only that one (for example "sessions per device
      type" also needs users), so the classifier is consulted as well and the
      tables it adds are appended.
    - If the classifier is inconclusive or fails, the named datasets are used.
    """
    if _PREFIX_PATTERN.match(question):
        return _explicit_dataset(question)

    named = _explicit_dataset(question)
    if named is None:
        return _classify_dataset(question)

    try:
        classified = _classify_dataset(question)
    except Exception as error:  # keep the datasets the user named
        print(f"WARNING - classifier unavailable ({type(error).__name__}); using the named datasets")
        return named
    if isinstance(classified, list):
        return named + [name for name in classified if name not in named]
    return named


def ask_question_semantic(question):
    """Route a question to its dataset(s) and answer it with the semantic layer.

    This is the part of ask_question that follows the specialized handlers.
    """

    # Datasets named in the question and/or identified by the LLM classifier
    # The selection is a list of one or more dataset names.
    dataset_names = _select_datasets(question)

    # Validate that every selected name is exactly a known dataset
    if (
        not isinstance(dataset_names, list)
        or not dataset_names
        or any(name not in DATASETS for name in dataset_names)
    ):
        if dataset_names == "unrelated":
            return UNRELATED_MESSAGE
        return AMBIGUOUS_MESSAGE

    # Retrieve the semantic context (relationships and cross-table golden queries
    # only when the question involves more than one dataset).
    try:
        semantic = _build_semantic_context(question, dataset_names)
    except _NoRelationshipError as error:
        return str(error)
    except Exception as error:  # the semantic layer must never stop the bot
        print(f"WARNING - semantic context unavailable ({type(error).__name__}); using the default context")
        semantic = None

    # Generate the answer
    if semantic is not None:
        # The semantic context is passed to PandasAI as the agent description.
        agent = Agent(
            [DATASETS[name] for name in semantic["tables"]],
            description=semantic["text"],
        )
        response = agent.chat(question)
    elif len(dataset_names) == 1:
        # Original single-dataset execution path.
        response = DATASETS[dataset_names[0]].chat(question)
    else:
        # Original multi-dataset execution path.
        response = pai.chat(question, *[DATASETS[n] for n in dataset_names])

    # Output subsystem: reasoner for usable results, error handling for failures.
    return process_response(question, response)


# Question-answering function
def ask_question(question):

    # Special handling for Question 4:
    # revenue grouped by subscription plan in June 2026.
    normalized_question = question.lower()

    # if (
    #     re.search(r"\brevenue\b", normalized_question)
    #     and re.search(r"\bplan\b", normalized_question)
    #     and re.search(r"\bjune\s+2026\b", normalized_question)
    # ):
    #     return _answer_june_2026_revenue_by_plan()

      # Refuse country-level payment revenue questions.
    if (
        re.search(r"\bcountry\b", normalized_question)
        and re.search(r"\b(payment|payments|revenue)\b", normalized_question)
    ):
        return (
            "I'm sorry, but I cannot provide country-level payment "
            "revenue information."
        )

    # Special handling for Question 14:
    # Find the month with the highest payment revenue.
    # if (
    #     re.search(r"\bpayment(s)?\b", normalized_question)
    #     and re.search(r"\brevenue\b", normalized_question)
    #     and re.search(r"\bmonth\b", normalized_question)
    #     and re.search(r"\b(highest|most|maximum|greatest)\b", normalized_question)
    # ):
    #     return _answer_month_with_highest_payment_revenue()

    # Special handling for Question 15:
    # Find the month with the lowest payment revenue.
    # if (
    #     re.search(r"\bpayment(s)?\b", normalized_question)
    #     and re.search(r"\brevenue\b", normalized_question)
    #     and re.search(r"\bmonth\b", normalized_question)
    #     and re.search(r"\b(lowest|least|minimum|smallest)\b", normalized_question)
    # ):
    #     return _answer_month_with_lowest_payment_revenue()

    # Special handling for Question 24:
    # Find the month with the highest session activity.
    # if (
    #     re.search(r"\bsessions?\b", normalized_question)
    #     and re.search(r"\bmonth\b", normalized_question)
    #     and re.search(r"\bactivity\b", normalized_question)
    #     and re.search(r"\b(highest|most|maximum|greatest)\b", normalized_question)
    # ):
    #     return _answer_month_with_highest_session_activity()

    # Special handling for Question 28:
    # Refuse requests for the country with the highest user sessions.
    if (
        re.search(r"\bcountry\b", normalized_question)
        and re.search(r"\bsessions?\b", normalized_question)
        and re.search(r"\b(highest|most|maximum|greatest)\b", normalized_question)
    ):
        return (
            "I'm sorry, but I cannot provide country-level "
            "user session information."
        )


    # Dataset routing and answer generation with the semantic layer
    return ask_question_semantic(question)

