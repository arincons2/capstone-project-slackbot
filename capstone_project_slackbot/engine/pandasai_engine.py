import os
from pathlib import Path

import yaml
import pandasai as pai
from dotenv import load_dotenv
from pandasai_litellm.litellm import LiteLLM

import tempfile
import shutil
import json
import re
from litellm import completion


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

    # Create a temporary dataset directory
    datasets_dir = PROJECT_ROOT / "datasets"

    with tempfile.TemporaryDirectory(
        prefix="runtime-",
        dir=datasets_dir
    ) as temp_dir:

        temp_dir = Path(temp_dir)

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

    return dataset


# Create a PandasAI dataset using its YAML configuration
#def create_dataset(schema_path):
#
#    # Load dataset metadata
#    schema = load_schema(schema_path)
#
#    dataset_name = schema["name"]
#    #description = schema["description"] #quitar
#
#    # Get the source configuration from YAML
#    #source_config = schema["source"].copy() #quitar
#
#    # Add database connection and column metadata
#    #source_config["connection"] = connection #quitar
#    #source_config["columns"] = schema["columns"] #quitar
#
#    ## Create the PandasAI dataset
#    ##dataset = pai.create(
#    ##    path=f"public/{dataset_name}",
#    ##    description=description,
#    ##    source=source_config,
#    ##)
#    dataset = pai.load(f"public/{dataset_name}")
#
#    return dataset



# Initialize the datasets
payments_dataset = create_dataset(PAYMENTS_SCHEMA_PATH)
sessions_dataset = create_dataset(SESSIONS_SCHEMA_PATH)



# Automatic dataset identification
DATASETS = {
    "payments": payments_dataset,
    "sessions": sessions_dataset,
}

# Metadata (name, description, columns) comes from the YAML files.
DATASET_METADATA = {
    schema["name"]: schema
    for schema in (
        load_schema(PAYMENTS_SCHEMA_PATH),
        load_schema(SESSIONS_SCHEMA_PATH),
    )
}

_PREFIX_PATTERN = re.compile(r"^\s*(payments|sessions)\s*:", re.IGNORECASE)
_NAME_PATTERN = re.compile(r"\b(payments|sessions)\b", re.IGNORECASE)

AMBIGUOUS_MESSAGE = (
    "I can't tell whether your question is about payments or sessions. "
    "Could you rephrase it, mentioning what you want to know "
    "(for example payment amounts or session durations)?"
)

UNRELATED_MESSAGE = (
    "I can't answer that question: I only have data about payments "
    "and sessions. Please ask something about one of those."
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
    """Ask the LLM which dataset fits; return payments, sessions, ambiguous or unrelated."""
    prompt = (
        "You route questions to one of these datasets.\n\n"
        f"{_describe_datasets()}\n\n"
        f"Question: {question}\n\n"
        "Compare the meaning of the question with the dataset descriptions and "
        "columns. Reply ONLY with JSON: "
        '{"dataset": "payments" | "sessions" | "ambiguous" | "unrelated"}. '
        "Use \"ambiguous\" if both datasets could apply or the question is too "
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


# Question-answering function
def ask_question(question):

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

    return response

