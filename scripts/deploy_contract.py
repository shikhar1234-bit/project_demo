import os
import sys
import json
import logging

from pathlib import Path

from api.database_service import get_connection
from api.databricks_service import trigger_databricks_job
from scripts.validate_contract import validate_contract


ROOT = Path(__file__).resolve().parents[1]


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger(__name__)


# Step 1: Fetch contract using PR number
def get_contract_by_pr(pr_number):

    query = """
        SELECT
            contract_id,
            version,
            contract_json,
            branch_name,
            commit_sha,
            deployment_status,
            pr_number,
            pr_url
        FROM ingestion_contracts
        WHERE pr_number = %s
    """

    with get_connection() as conn:

        with conn.cursor() as cursor:

            cursor.execute(query, (pr_number,))

            records = cursor.fetchall()

    if len(records) > 1:
        raise ValueError(
            f"Multiple contracts found for PR {pr_number}"
        )

    if not records:
        return None

    return records[0]


# Step 2: Update existing deployment status
def update_deployment_status(
    contract_id,
    version,
    new_status,
    expected_status
):

    query = """
        UPDATE ingestion_contracts
        SET deployment_status = %s
        WHERE contract_id = %s
          AND version = %s
          AND deployment_status = %s
        RETURNING deployment_status
    """

    with get_connection() as conn:

        with conn.cursor() as cursor:

            cursor.execute(
                query,
                (
                    new_status,
                    contract_id,
                    version,
                    expected_status
                )
            )

            result = cursor.fetchone()

            if result is None:

                raise ValueError(
                    "Contract status changed unexpectedly"
                )

    logger.info(
        "Contract %s version %s updated to %s",
        contract_id,
        version,
        new_status
    )


# Step 3: Main deployment orchestration
def deploy_contract(pr_number, head_sha, merge_sha):

    logger.info(
        "Starting deployment for PR %s",
        pr_number
    )

    metadata = get_contract_by_pr(pr_number)

    # Skip implementation PRs without contract metadata
    if metadata is None:

        logger.info(
            "No contract metadata found for PR %s. Skipping.",
            pr_number
        )

        return

    contract_id = metadata["contract_id"]
    version = metadata["version"]
    current_status = metadata["deployment_status"]

    logger.info("Contract ID: %s", contract_id)
    logger.info("Version: %s", version)
    logger.info("Current status: %s", current_status)

    # Verify original feature branch commit
    if metadata["commit_sha"] != head_sha:

        raise ValueError(
            "PR head SHA does not match PostgreSQL metadata"
        )

    # Prevent repeated deployment
    if current_status in ("READY", "DRY_RUN_SUCCESS"):

        logger.info(
            "Contract already processed. Skipping."
        )

        return

    # Allow initial execution and retries
    if current_status not in (
        "PENDING_APPROVAL",
        "FAILED"
    ):

        raise ValueError(
            f"Unexpected deployment status: {current_status}"
        )

    # Claim deployment
    update_deployment_status(
        contract_id,
        version,
        "DEPLOYING",
        current_status
    )

    try:

        contract_path = (
            f"contracts/{contract_id}.json"
        )

        ddl_path = (
            f"migrations/{contract_id}/"
            f"V{version}__create_bronze.sql"
        )

        # Validate contract and DDL
        validate_contract(ROOT / contract_path)

        # Verify GitHub JSON matches PostgreSQL JSON
        with open(
            ROOT / contract_path,
            "r",
            encoding="utf-8"
        ) as file:

            contract = json.load(file)

        if (
            contract["id"] != contract_id
            or contract["version"] != version
            or contract != metadata["contract_json"]
        ):

            raise ValueError(
                "GitHub contract does not match "
                "PostgreSQL metadata"
            )

        logger.info(
            "Contract metadata verified successfully"
        )

        # Invoke Databricks integration
        result = trigger_databricks_job(
            contract_id=contract_id,
            version=version,
            contract_path=contract_path,
            ddl_path=ddl_path,
            commit_sha=merge_sha
        )

        logger.info(
            "Databricks run ID: %s",
            result["run_id"]
        )

        if result.get("status") != "SUCCESS":

            raise RuntimeError(
                "Databricks execution failed"
            )

        # Only mock deployment is supported currently
        if result.get("dry_run") is not True:

            raise RuntimeError(
                "Live deployment verification "
                "is not implemented"
            )

        update_deployment_status(
            contract_id,
            version,
            "DRY_RUN_SUCCESS",
            "DEPLOYING"
        )

        logger.info(
            "Dry-run deployment completed successfully"
        )

    except Exception:

        logger.exception("Deployment failed")

        update_deployment_status(
            contract_id,
            version,
            "FAILED",
            "DEPLOYING"
        )

        raise


# Step 4: Command-line execution
if __name__ == "__main__":

    try:

        pr_number = int(os.environ["PR_NUMBER"])

        head_sha = os.environ["PR_HEAD_SHA"]

        merge_sha = os.environ["MERGE_SHA"]

        deploy_contract(
            pr_number,
            head_sha,
            merge_sha
        )

    except Exception:

        logger.exception("CD pipeline failed")

        sys.exit(1)

    sys.exit(0)