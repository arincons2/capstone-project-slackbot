"""Dataset context used by the query validator.

The context is built from the existing engine (``DATASET_METADATA`` and
``_describe_datasets``) so the schema logic is not duplicated. The engine is
imported lazily: importing it connects to the database and builds the PandasAI
datasets, which must not happen just because this module was imported.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class SchemaContext:
    """What the validator needs to know about the available data."""

    dataset_names: tuple
    description: str  # prompt-ready text: every dataset, its description and columns
    model: str  # LLM model used for validation
    unrelated_message: str = ""  # engine's standard "out of scope" text, if available


def load_schema_context() -> SchemaContext:
    """Build the context from the existing engine (imported lazily)."""
    from capstone_project_slackbot.engine import pandasai_engine as engine

    return SchemaContext(
        dataset_names=tuple(engine.DATASET_METADATA),
        description=engine._describe_datasets(),
        model=engine.CLASSIFIER_MODEL,
        unrelated_message=engine.UNRELATED_MESSAGE,
    )
