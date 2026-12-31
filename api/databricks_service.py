import os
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


# Step 3: Run every statement of the CI-validated SQL file
def execute_sql_file(ddl_path):

    with open(ddl_path, "r", encoding="utf-8") as file:

        statements = split_sql_statements(file.read())

    if not statements:

        raise ValueError(f"No SQL statements found in {ddl_path}")

    logger.info(
        "Found %s SQL statements in %s",
        len(statements),
        ddl_path
    )

    if DRY_RUN:

        for statement in statements:

            logger.info("DRY RUN, not executed:\n%s", statement)

        return {
            "status": "SUCCESS",
            "dry_run": True,
            "statement_ids": []
        }

    config = get_databricks_config()

    statement_ids = []

    # Run in file order and stop at the first failure
    for number, statement in enumerate(statements, start=1):

        logger.info(
            "Executing statement %s of %s",
            number,
            len(statements)
        )

        statement_ids.append(
            execute_statement(statement, config)
        )

    return {
        "status": "SUCCESS",
        "dry_run": False,
        "statement_ids": statement_ids
    }