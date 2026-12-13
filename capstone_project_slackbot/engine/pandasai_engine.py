import os
from pathlib import Path

import yaml
import pandasai as pai
from dotenv import load_dotenv
from pandasai_litellm.litellm import LiteLLM

import tempfile
import shutil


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



# Question-answering function
def ask_question(dataset_name, question):

    # Select the appropriate dataset
    datasets = {
        "payments": payments_dataset,
        "sessions": sessions_dataset,
    }

    if dataset_name not in datasets:
        raise ValueError(
            f"Unknown dataset: {dataset_name}. "
            f"Available datasets: {list(datasets.keys())}"
        )

    dataset = datasets[dataset_name]

    # Generate the answer
    response = dataset.chat(question)

    return response

