import psycopg

from psycopg.types.json import Jsonb
from psycopg.rows import dict_row

from api.secrets_service import (
    get_database_config,
    APP_ENV
)


# Step 1: Establish PostgreSQL connection
def get_connection():

    config = get_database_config()

    return psycopg.connect(
        **config,
        row_factory=dict_row,
        connect_timeout=15
    )


# Step 2: Test database connectivity
def test_connection():

    query = """
        SELECT
            current_database() AS database_name,
            current_user AS username,
            version() AS database_version
    """

    with get_connection() as conn:

        with conn.cursor() as cursor:

            cursor.execute(query)

            result = cursor.fetchone()

            print("Database connected successfully")
            print("Environment:", APP_ENV)
            print("Database:", result["database_name"])
            print("Username:", result["username"])
            print("Version:", result["database_version"])

            return result


# Step 3: Insert ingestion contract metadata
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
                raise RuntimeError(
                    "Contract lookup failed"
                )

            if (
                existing["contract_json"] != contract
                or existing["commit_sha"] != commit_sha
                or existing["branch_name"] != branch_name
            ):
                raise ValueError(
                    "Contract version already exists "
                    "with different content or Git details"
                )

            print(
                "Contract already exists. "
                "Skipping duplicate."
            )

            return {
                "contract_id": existing["contract_id"],
                "version": existing["version"],
                "deployment_status": existing["deployment_status"]
            }


# Step 4: Fetch contract metadata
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


# Step 5: Update PR details after GitHub PR creation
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


# Step 6: Read-only connectivity test
if __name__ == "__main__":

    test_connection()