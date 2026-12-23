import os
import logging

from uuid import uuid4


logger = logging.getLogger(__name__)


DRY_RUN = os.getenv("DRY_RUN", "true").lower() == "true"


def trigger_databricks_job(
    contract_id,
    version,
    contract_path,
    ddl_path,
    commit_sha
):

    payload = {
        "job_parameters": {
            "contract_id": contract_id,
            "version": version,
            "contract_path": contract_path,
            "ddl_path": ddl_path,
            "commit_sha": commit_sha
        }
    }

    if DRY_RUN:

        mock_run_id = str(uuid4())

        logger.info(
            "Mock Databricks job triggered"
        )

        logger.info(
            "Job parameters: %s",
            payload
        )

        return {
            "run_id": mock_run_id,
            "status": "SUCCESS",
            "dry_run": True
        }

    raise NotImplementedError(
        "Live Databricks integration is not configured"
    )