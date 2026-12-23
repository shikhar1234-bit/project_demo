import os
import json
import subprocess

import psycopg

from pathlib import Path
from dotenv import load_dotenv
from psycopg.types.json import Jsonb
from psycopg.rows import dict_row


ROOT = Path(__file__).resolve().parents[1]

load_dotenv(ROOT / ".env")


# Establish PostgreSQL connection
def get_connection():

    return psycopg.connect(
        os.environ["DATABASE_URL"],
        row_factory=dict_row,
        connect_timeout=15
    )


# Test database connectivity
def test_connection():

    with get_connection() as conn:

        with conn.cursor() as cursor:

            cursor.execute("SELECT version();")

            result = cursor.fetchone()

            print("Database connected successfully")
            print(result["version"])


# Insert ingestion contract metadata
def insert_contract(contract, branch_name, commit_sha):

    query = """
        INSERT INTO ingestion_contracts (
            contract_id,
            version,
            contract_json,
            branch_name,
            commit_sha,
            deployment_status
        )
        VALUES (
            %s, %s, %s, %s, %s, 'PENDING_PR'
        )
        ON CONFLICT (contract_id, version)
        DO NOTHING
        RETURNING
            contract_id,
            version,
            deployment_status;
    """

    values = (
        contract["id"],
        contract["version"],
        Jsonb(contract),
        branch_name,
        commit_sha
    )

    with get_connection() as conn:

        with conn.cursor() as cursor:

            cursor.execute(query, values)

            result = cursor.fetchone()

            if result is not None:

                print("Contract inserted successfully")

                return result

            # Check whether this is an identical retry
            cursor.execute(
                """
                SELECT
                    contract_id,
                    version,
                    contract_json,
                    branch_name,
                    commit_sha,
                    deployment_status
                FROM ingestion_contracts
                WHERE contract_id = %s
                AND version = %s
                """,
                (contract["id"], contract["version"])
            )

            existing = cursor.fetchone()

            if existing is None:
                raise RuntimeError("Contract lookup failed")

            if (
                existing["contract_json"] != contract
                or existing["commit_sha"] != commit_sha
                or existing["branch_name"] != branch_name
            ):
                raise ValueError(
                    "Contract version already exists "
                    "with different content or Git details"
                )

            print("Contract already exists. Skipping duplicate.")

            return {
                "contract_id": existing["contract_id"],
                "version": existing["version"],
                "deployment_status": existing["deployment_status"]
            }


# Fetch contract metadata
def get_contract(contract_id, version):

    query = """
        SELECT *
        FROM ingestion_contracts
        WHERE contract_id = %s
        AND version = %s
    """

    with get_connection() as conn:

        with conn.cursor() as cursor:

            cursor.execute(
                query,
                (contract_id, version)
            )

            return cursor.fetchone()


# Update PR details after GitHub PR creation
def update_pr_details(
    contract_id,
    version,
    pr_number,
    pr_url
):

    query = """
        UPDATE ingestion_contracts
        SET
            pr_number = %s,
            pr_url = %s,
            deployment_status = 'PENDING_APPROVAL'
        WHERE contract_id = %s
        AND version = %s
        AND deployment_status = 'PENDING_PR'
        RETURNING
            contract_id,
            version,
            pr_number,
            pr_url,
            deployment_status
    """

    values = (
        pr_number,
        pr_url,
        contract_id,
        version
    )

    with get_connection() as conn:

        with conn.cursor() as cursor:

            cursor.execute(query, values)

            result = cursor.fetchone()

            if result is None:
                raise ValueError(
                    "Contract missing or no longer PENDING_PR"
                )

            return result


# Local testing using the committed GitHub contract
if __name__ == "__main__":

    test_connection()

    branch_name = "feature/custody_positions"

    commit_sha = subprocess.check_output(
        [
            "git",
            "rev-parse",
            f"origin/{branch_name}"
        ],
        cwd=ROOT,
        text=True
    ).strip()

    contract_content = subprocess.check_output(
        [
            "git",
            "show",
            f"{commit_sha}:contracts/custody.positions.json"
        ],
        cwd=ROOT,
        text=True
    )

    contract = json.loads(contract_content)

    result = insert_contract(
        contract=contract,
        branch_name=branch_name,
        commit_sha=commit_sha
    )

    print(result)