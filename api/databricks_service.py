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

# Per statement; 3 statements x 180s stays inside the CD wait (12.5 min)
MAX_WAIT_SECONDS = 180

# Where the Iceberg tables live (the SQL file itself is never changed)
TARGET_CATALOG = os.getenv("TARGET_CATALOG", "statestreet_poc_s3")
TARGET_SCHEMA = os.getenv("TARGET_SCHEMA", "iceberg_bronze")

# Any fully qualified table name in the DDL: `catalog`.`schema`.`table`
TABLE_NAME_PATTERN = re.compile(
    r"`([A-Za-z0-9_]+)`\.`([A-Za-z0-9_]+)`\.`([A-Za-z0-9_]+)`"
)


# Step 1: Split a .sql file into single statements
def split_sql_statements(sql_text):

    # The generated DDL never has ';' inside strings,
    # so a plain split on ';' is enough here
    return [
        statement.strip()
        for statement in sql_text.split(";")
        if statement.strip()
    ]


# Step 2: Log in as the service principal (OAuth M2M), token valid ~1 hour
def get_access_token(config):

    response = requests.post(
        config["host"].rstrip("/") + "/oidc/v1/token",
        auth=(config["client_id"], config["client_secret"]),
        data={
            "grant_type": "client_credentials",
            "scope": "all-apis"
        },
        timeout=60
    )

    if response.status_code != 200:

        raise RuntimeError(
            "Service principal login failed "
            f"(HTTP {response.status_code}): check client ID/secret"
        )

    return response.json()["access_token"]


# Step 3: Run one statement and wait until it finishes
def execute_statement(statement, config, token):

    url = config["host"].rstrip("/") + STATEMENTS_API

    headers = {
        "Authorization": f"Bearer {token}"
    }

    # Submit the statement; Databricks waits up to 30s before replying
    response = requests.post(
        url,
        headers=headers,
        json={
            "warehouse_id": config["warehouse_id"],
            "statement": statement,
            # Unqualified table names also land in the target schema
            "catalog": TARGET_CATALOG,
            "schema": TARGET_SCHEMA,
            "wait_timeout": "30s",
            "on_wait_timeout": "CONTINUE"
        },
        timeout=60
    )

    # 401/403 = login or warehouse permission problem (Databricks side)
    if response.status_code != 200:

        raise RuntimeError(
            f"Statement API HTTP {response.status_code}: {response.text}"
        )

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


# Step 4: Point every table name in a statement at the target schema
def retarget_statement(statement):

    # `custody`.`custody_bronze_raw`.`aws_positions` ->
    # `statestreet_poc_s3`.`iceberg_bronze`.`custody_bronze_raw_aws_positions`
    # Works the same for CREATE, ALTER, DROP, ...; nothing else changes
    return TABLE_NAME_PATTERN.sub(
        lambda m: (
            f"`{TARGET_CATALOG}`.`{TARGET_SCHEMA}`."
            f"`{m.group(2)}_{m.group(3)}`"
        ),
        statement
    )


# Step 5: Run every statement of the approved SQL file, as it is
def execute_sql_file(ddl_path):

    with open(ddl_path, "r", encoding="utf-8") as file:

        statements = split_sql_statements(file.read())

    if not statements:

        raise ValueError(f"No SQL statements found in {ddl_path}")

    statements = [retarget_statement(s) for s in statements]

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

    token = get_access_token(config)

    statement_ids = []

    # Run in file order; the first failure raises and stops the rest
    for number, statement in enumerate(statements, start=1):

        logger.info(
            "Executing statement %s of %s:\n%s",
            number,
            len(statements),
            statement
        )

        statement_ids.append(
            execute_statement(statement, config, token)
        )

    return {
        "status": "SUCCESS",
        "dry_run": False,
        "statement_ids": statement_ids
    }