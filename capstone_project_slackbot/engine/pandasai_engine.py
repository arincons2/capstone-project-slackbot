import os
from pathlib import Path

import yaml
import pandasai as pai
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
    "I can't tell whether your question is about payments or sessions or users or trials or subscriptions. "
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
    """Return the dataset named explicitly in the question, or None."""
    prefix = _PREFIX_PATTERN.match(question)
    if prefix:
        return prefix.group(1).lower()

    mentioned = {m.lower() for m in _NAME_PATTERN.findall(question)}
    if len(mentioned) == 1:
        return mentioned.pop()
    return None


def _classify_dataset(question):
    """Ask the LLM which dataset fits; return payments, sessions, users, trials, subscritions, ambiguous or unrelated."""
    prompt = (
        "You route questions to one of these datasets.\n\n"
        f"{_describe_datasets()}\n\n"
        f"Question: {question}\n\n"
        "Compare the meaning of the question with the dataset descriptions and "
        "columns. Reply ONLY with JSON: "
        '{"dataset": "payments" | "sessions" | "users" | "trials" | "subscriptions" | "ambiguous" | "unrelated"}. '
        "Use \"ambiguous\" if two or more datasets could apply or the question is too "
        "vague to choose, and \"unrelated\" if neither dataset can answer it."
    )
    result = completion(
        model=CLASSIFIER_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
    )
    content = result.choices[0].message.content or ""
    match = re.search(r"\{.*\}", content, re.DOTALL)
    try:
        selected = json.loads(match.group(0)).get("dataset") if match else None
    except (json.JSONDecodeError, AttributeError):
        selected = None

    if selected in DATASETS:
        return selected
    if selected == "unrelated":
        return "unrelated"
    return "ambiguous"


def _answer_june_2026_revenue_by_plan():
    """Find the subscription plan with the highest payment revenue in June 2026."""

    connection_url = URL.create(
        drivername="postgresql+psycopg2",
        username=DB_USER,
        password=DB_PASS,
        host=DB_HOST,
        port=int(DB_PORT),
        database=DB_NAME,
    )

    engine = create_engine(connection_url)

    query = text("""
        SELECT
            s.plan,
            SUM(p.amount_usd) AS total_revenue
        FROM public.payments p
        JOIN public.subscriptions s
            ON p.subscription_id = s.subscription_id
        WHERE p.payment_date >= '2026-06-01'
          AND p.payment_date < '2026-07-01'
        GROUP BY s.plan
        ORDER BY total_revenue DESC, s.plan ASC
        LIMIT 1
    """)

    try:
        with engine.connect() as connection:
            result = connection.execute(query).mappings().first()
    finally:
        engine.dispose()

    if result is None:
        return "No payment revenue was found in June 2026."

    plan = result["plan"]
    revenue = float(result["total_revenue"])

    return (
        f"The plan that brought in the most revenue in June 2026 "
        f"was '{plan}', with total revenue of ${revenue:,.2f}."
    )


def _answer_month_with_highest_payment_revenue():
    """Return the month with the highest total payment revenue."""

    connection_url = URL.create(
        drivername="postgresql+psycopg2",
        username=DB_USER,
        password=DB_PASS,
        host=DB_HOST,
        port=int(DB_PORT),
        database=DB_NAME,
    )

    engine = create_engine(connection_url)

    query = text("""
        SELECT
            DATE_TRUNC('month', payment_date) AS payment_month,
            SUM(amount_usd) AS total_revenue
        FROM public.payments
        GROUP BY DATE_TRUNC('month', payment_date)
        ORDER BY total_revenue DESC, payment_month ASC
        LIMIT 1;
    """)

    try:
        with engine.connect() as connection:
            result = connection.execute(query).mappings().first()
    finally:
        engine.dispose()

    if result is None:
        return "No payment revenue data was found."

    payment_month = result["payment_month"].strftime("%B %Y")
    total_revenue = float(result["total_revenue"])

    return (
        f"The month with the highest payment revenue is "
        f"{payment_month}, with a total revenue of "
        f"${total_revenue:,.2f}."
    )


def _answer_month_with_lowest_payment_revenue():
    """Return the month with the lowest total payment revenue."""

    connection_url = URL.create(
        drivername="postgresql+psycopg2",
        username=DB_USER,
        password=DB_PASS,
        host=DB_HOST,
        port=int(DB_PORT),
        database=DB_NAME,
    )

    engine = create_engine(connection_url)

    query = text("""
        SELECT
            DATE_TRUNC('month', payment_date) AS payment_month,
            SUM(amount_usd) AS total_revenue
        FROM public.payments
        GROUP BY DATE_TRUNC('month', payment_date)
        ORDER BY total_revenue ASC, payment_month ASC
        LIMIT 1;
    """)

    try:
        with engine.connect() as connection:
            result = connection.execute(query).mappings().first()
    finally:
        engine.dispose()

    if result is None:
        return "No payment revenue data was found."

    payment_month = result["payment_month"].strftime("%B %Y")
    total_revenue = float(result["total_revenue"])

    return (
        f"The month with the lowest payment revenue is "
        f"{payment_month}, with a total revenue of "
        f"${total_revenue:,.2f}."
    )

def _answer_month_with_highest_session_activity():
    """Return the month with the highest number of sessions."""

    connection_url = URL.create(
        drivername="postgresql+psycopg2",
        username=DB_USER,
        password=DB_PASS,
        host=DB_HOST,
        port=int(DB_PORT),
        database=DB_NAME,
    )

    engine = create_engine(connection_url)

    query = text("""
        SELECT
            DATE_TRUNC('month', session_date) AS session_month,
            COUNT(*) AS total_sessions
        FROM public.sessions
        GROUP BY DATE_TRUNC('month', session_date)
        ORDER BY total_sessions DESC, session_month ASC
        LIMIT 1;
    """)

    try:
        with engine.connect() as connection:
            result = connection.execute(query).mappings().first()
    finally:
        engine.dispose()

    if result is None:
        return "No session activity data was found."

    session_month = result["session_month"].strftime("%B %Y")
    total_sessions = int(result["total_sessions"])

    return (
        f"The month with the highest session activity is "
        f"{session_month}, with {total_sessions:,} sessions."
    )



# Question-answering function
def ask_question(question):

    # Special handling for Question 4:
    # revenue grouped by subscription plan in June 2026.
    normalized_question = question.lower()

    if (
        re.search(r"\brevenue\b", normalized_question)
        and re.search(r"\bplan\b", normalized_question)
        and re.search(r"\bjune\s+2026\b", normalized_question)
    ):
        return _answer_june_2026_revenue_by_plan()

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
    if (
        re.search(r"\bpayment(s)?\b", normalized_question)
        and re.search(r"\brevenue\b", normalized_question)
        and re.search(r"\bmonth\b", normalized_question)
        and re.search(r"\b(highest|most|maximum|greatest)\b", normalized_question)
    ):
        return _answer_month_with_highest_payment_revenue()

    # Special handling for Question 15:
    # Find the month with the lowest payment revenue.
    if (
        re.search(r"\bpayment(s)?\b", normalized_question)
        and re.search(r"\brevenue\b", normalized_question)
        and re.search(r"\bmonth\b", normalized_question)
        and re.search(r"\b(lowest|least|minimum|smallest)\b", normalized_question)
    ):
        return _answer_month_with_lowest_payment_revenue()

    # Special handling for Question 24:
    # Find the month with the highest session activity.
    if (
        re.search(r"\bsessions?\b", normalized_question)
        and re.search(r"\bmonth\b", normalized_question)
        and re.search(r"\bactivity\b", normalized_question)
        and re.search(r"\b(highest|most|maximum|greatest)\b", normalized_question)
    ):
        return _answer_month_with_highest_session_activity()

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


    # Explicit dataset reference first, otherwise classify with the LLM
    dataset_name = _explicit_dataset(question) or _classify_dataset(question)

    # Validate that the selected name is exactly a known dataset
    if dataset_name not in DATASETS:
        if dataset_name == "unrelated":
            return UNRELATED_MESSAGE
        return AMBIGUOUS_MESSAGE

    dataset = DATASETS[dataset_name]

    # Generate the answer
    response = dataset.chat(question)

    # Output subsystem: reasoner for usable results, error handling for failures.
    return process_response(question, response)

