import os
import re
import time
import logging

import requests

from api.secrets_service import get_databricks_config


logger = logging.getLogger(__name__)


# DRY_RUN=true only logs the SQL; anything else runs it on the warehouse
DRY_RUN = os.getenv("DRY_RUN", "false").lower() == "true"

# Databricks SQL Statement Execution API
STATEMENTS_API = "/api/2.0/sql/statements"

POLL_SECONDS = 5
MAX_WAIT_SECONDS = 600

# Where the Iceberg tables are created (the SQL file itself is never changed)
TARGET_CATALOG = os.getenv("TARGET_CATALOG", "statestreet_poc_s3")
TARGET_SCHEMA = os.getenv("TARGET_SCHEMA", "iceberg_bronze")

# Matches the table name of the generated DDL:
# CREATE TABLE IF NOT EXISTS `catalog`.`schema`.`table`
CREATE_TABLE_PATTERN = re.compile(
    r"^CREATE TABLE IF NOT EXISTS "
    r"`([A-Za-z0-9_]+)`\.`([A-Za-z0-9_]+)`\.`([A-Za-z0-9_]+)`"
)


# Raised when execution stops; tells the caller how many tables were created
class DeploymentError(Exception):

    def __init__(self, message, created_tables):

        super().__init__(message)

        self.created_tables = created_tables


# Step 1: Split a .sql file into single statements
def split_sql_statements(sql_text):

    # The generated DDL never has ';' inside strings,
    # so a plain split on ';' is enough here
    return [
        statement.strip()
        for statement in sql_text.split(";")
        if statement.strip()
    ]


# Step 2: Run one statement and wait until it finishes
def execute_statement(statement, config):

    url = config["host"].rstrip("/") + STATEMENTS_API

    headers = {
        "Authorization": f"Bearer {config['token']}"
    }

    # Submit the statement; Databricks waits up to 30s before replying
    response = requests.post(
        url,
        headers=headers,
        json={
            "warehouse_id": config["warehouse_id"],
            "statement": statement,
            "wait_timeout": "30s",
            "on_wait_timeout": "CONTINUE"
        },
        timeout=60
    )

    response.raise_for_status()

    result = response.json()

    statement_id = result["statement_id"]

    # Poll while the warehouse is starting or the statement is running
    waited = 0

    while result["status"]["state"] in ("PENDING", "RUNNING"):

        if waited >= MAX_WAIT_SECONDS:

            # Stop the statement so it does not keep running
            requests.post(
                f"{url}/{statement_id}/cancel",
                headers=headers,
                timeout=30
            )

            raise TimeoutError(
                f"Statement {statement_id} did not finish in time"
            )

        time.sleep(POLL_SECONDS)

        waited += POLL_SECONDS

        response = requests.get(
            f"{url}/{statement_id}",
            headers=headers,
            timeout=60
        )

        response.raise_for_status()

        result = response.json()

    state = result["status"]["state"]

    if state != "SUCCEEDED":

        error = result["status"].get("error", {}).get("message")

        raise RuntimeError(
            f"Statement {statement_id} {state}: {error}"
        )

    logger.info("Statement %s SUCCEEDED", statement_id)

    return statement_id


# Step 3: Point a CI statement at the target catalog/schema
def retarget_statement(statement):

    match = CREATE_TABLE_PATTERN.match(statement)

    # Only the generated CREATE TABLE statements are allowed
    if match is None:

        raise ValueError(
            "Only 'CREATE TABLE IF NOT EXISTS `c`.`s`.`t`' "
            f"is allowed, got: {statement[:80]}"
        )

    _, source_schema, source_table = match.groups()

    # One target schema holds raw, bronze and quarantine tables,
    # so the source schema becomes part of the table name
    target_table = (
        f"{TARGET_CATALOG}.{TARGET_SCHEMA}."
        f"{source_schema}_{source_table}"
    )

    quoted = "`" + target_table.replace(".", "`.`") + "`"

    # Only the table name changes; columns and USING ICEBERG stay as in CI
    return (
        target_table,
        "CREATE TABLE IF NOT EXISTS " + quoted + statement[match.end():]
    )


# Step 4: Confirm the table really exists in Unity Catalog
def verify_table(target_table, config):

    response = requests.get(
        config["host"].rstrip("/")
        + f"/api/2.1/unity-catalog/tables/{target_table}",
        headers={"Authorization": f"Bearer {config['token']}"},
        timeout=60
    )

    if response.status_code != 200:

        raise RuntimeError(
            f"Table {target_table} not found after CREATE"
        )

    logger.info(
        "Verified table %s (format %s)",
        target_table,
        response.json().get("data_source_format")
    )


# Step 5: Run every statement of the CI-validated SQL file
def execute_sql_file(ddl_path):

    with open(ddl_path, "r", encoding="utf-8") as file:

        statements = split_sql_statements(file.read())

    if not statements:

        raise ValueError(f"No SQL statements found in {ddl_path}")

    # Check and retarget ALL statements before running ANY of them
    plan = [retarget_statement(statement) for statement in statements]

    target_tables = [target_table for target_table, _ in plan]

    if len(set(target_tables)) != len(target_tables):

        raise ValueError(f"Duplicate target tables: {target_tables}")

    logger.info(
        "Found %s SQL statements in %s, targets: %s",
        len(plan),
        ddl_path,
        target_tables
    )

    if DRY_RUN:

        for _, statement in plan:

            logger.info("DRY RUN, not executed:\n%s", statement)

        return {
            "status": "SUCCESS",
            "dry_run": True,
            "created_tables": []
        }

    config = get_databricks_config()

    created_tables = []

    # Run in file order and stop at the first failure
    for number, (target_table, statement) in enumerate(plan, start=1):

        logger.info(
            "Executing statement %s of %s: %s",
            number,
            len(plan),
            target_table
        )

        try:

            execute_statement(statement, config)

            verify_table(target_table, config)

        except Exception as error:

            raise DeploymentError(
                f"Failed on {target_table}: {error}",
                created_tables
            ) from error

        created_tables.append(target_table)

    return {
        "status": "SUCCESS",
        "dry_run": False,
        "created_tables": created_tables
    }