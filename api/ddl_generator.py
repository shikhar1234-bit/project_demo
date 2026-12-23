import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


# Standard raw table columns
RAW = [
    ("_ingested_at", "TIMESTAMP"),
    ("_run_id", "STRING"),
    ("_contract_version", "STRING"),
    ("_feed_type", "STRING"),
    ("_transport_meta", "MAP<STRING, STRING>"),
    ("_raw_payload", "STRING"),
]


# Standard curated table columns
STANDARD = [
    ("_updated_at", "TIMESTAMP"),
    ("_run_id", "STRING"),
    ("_contract_version", "STRING"),
]


# Standard quarantine table columns
QUARANTINE = [
    ("_quarantined_at", "TIMESTAMP"),
    ("_run_id", "STRING"),
    ("_contract_version", "STRING"),
    ("_rule_id", "STRING"),
    ("_reason", "STRING"),
    ("_raw_ingested_at", "TIMESTAMP"),
    ("_transport_meta", "MAP<STRING, STRING>"),
    ("_raw_payload", "STRING"),
]


# Validate table and column names
def identifier(name):

    if not isinstance(name, str) or not re.fullmatch(
        r"[A-Za-z_][A-Za-z0-9_]*", name
    ):
        raise ValueError(f"Invalid SQL identifier: {name!r}")

    return f"`{name}`"


# Validate supported SQL data types
def sql_type(value):

    value = value.strip().upper()

    supported_types = {
        "STRING",
        "INT",
        "BIGINT",
        "DATE",
        "TIMESTAMP",
        "BOOLEAN",
        "DOUBLE"
    }

    if value in supported_types:
        return value

    match = re.fullmatch(
        r"DECIMAL\(([0-9]{1,2}),\s*([0-9]{1,2})\)",
        value
    )

    if match:
        precision, scale = map(int, match.groups())

        if 1 <= precision <= 38 and 0 <= scale <= precision:
            return f"DECIMAL({precision},{scale})"

    raise ValueError(
        f"Unsupported or invalid column type: {value}"
    )


# Generate curated columns dynamically from contract
def curated_columns(contract):

    sources = {}

    for field in contract["source_schema"]["columns"]:

        name = field["name"]

        if name.casefold() in sources:
            raise ValueError(
                f"Duplicate source field: {name}"
            )

        sources[name.casefold()] = sql_type(field["type"])

    reserved = {
        name for name, _ in RAW + STANDARD + QUARANTINE
    }

    reserved.update({"_is_deleted", "_deleted_at"})

    columns = []

    for field in contract["curated_schema"]["columns"]:

        name = field["name"]

        identifier(name)

        if name.casefold() in reserved:
            raise ValueError(
                f"Duplicate or reserved column: {name}"
            )

        reserved.add(name.casefold())

        kind = sql_type(field["type"])

        refs = field["from"]

        if (
            "transform" in field
            or not isinstance(refs, list)
            or len(refs) != 1
        ):
            raise ValueError(
                f"Expected a single direct source for {name}"
            )

        if sources.get(refs[0].casefold()) != kind:
            raise ValueError(
                f"Missing source or incompatible type for {name}"
            )

        columns.append((name, kind))

    if not columns:
        raise ValueError(
            "At least one curated column is required"
        )

    return columns + STANDARD


# Generate CREATE TABLE SQL
def create_table(parts, columns):

    target = ".".join(
        identifier(part) for part in parts
    )

    body = ",\n".join(
        f"    {identifier(name)} {kind}"
        for name, kind in columns
    )

    return (
        f"CREATE TABLE IF NOT EXISTS {target} (\n"
        f"{body}\n"
        f")\n"
        f"USING ICEBERG;"
    )


# Main DDL generation function
def generate_ddl(contract):

    current = contract["source"]["current"]

    if (
        contract["engine"],
        current["type"],
        current["load"],
        contract["write"]["type"]
    ) != ("databricks", "s3", "full", "overwrite"):

        raise ValueError(
            "This example supports full S3 snapshots "
            "with overwrite only"
        )

    targets = [
        target
        for target in contract["targets"]
        if target["stage"] == "curated"
    ]

    if (
        len(targets) != 1
        or targets[0]["type"] != "databricks_iceberg"
    ):
        raise ValueError(
            "Expected one curated Databricks Iceberg target"
        )

    parts = targets[0]["table"].split(".")

    if len(parts) != 3:
        raise ValueError(
            "Expected catalog.schema.table"
        )

    catalog, schema, table = parts

    statements = [

        # Raw table
        create_table(
            (catalog, schema + "_raw", table),
            RAW
        ),

        # Curated table
        create_table(
            (catalog, schema, table),
            curated_columns(contract)
        ),

        # Quarantine table
        create_table(
            (catalog, schema + "_quarantine", table),
            QUARANTINE
        )
    ]

    return "\n\n".join(statements) + "\n"


# Local testing
if __name__ == "__main__":

    file_path = ROOT / "sample.json"

    with open(file_path, "r", encoding="utf-8") as file:
        contract = json.load(file)

    ddl = generate_ddl(contract)

    print(ddl)