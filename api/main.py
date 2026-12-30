import re
import requests
import psycopg

from fastapi import FastAPI, HTTPException
from typing import Any

from api.github_service import (
    create_branch,
    commit_contract,
    create_contract_pr
)

from api.database_service import (
    insert_contract,
    get_contract
)

from api.ddl_generator import generate_ddl


app = FastAPI(
    title="Ingestion Contract API",
    description="API for onboarding ingestion contracts",
    version="1.0.0"
)


# Health check endpoint
@app.get("/health")
def health_check():

    return {
        "status": "healthy"
    }


# Create ingestion contract
@app.post("/ingestion-contracts")
def create_ingestion_contract(
    contract: dict[str, Any]
):

    try:

        # Step 1: Extract contract information
        contract_id = contract.get("id")
        version = contract.get("version")

        if not contract_id or not version:

            raise HTTPException(
                status_code=400,
                detail="Contract ID and version are required"
            )

        # Validate contract ID
        if not isinstance(contract_id, str) or not re.fullmatch(
            r"[a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)*",
            contract_id
        ):

            raise HTTPException(
                status_code=400,
                detail="Invalid contract ID"
            )

        # Validate version
        if not isinstance(version, str) or not re.fullmatch(
            r"\d+\.\d+\.\d+",
            version
        ):

            raise HTTPException(
                status_code=400,
                detail="Invalid version. Expected 1.0.0"
            )

        # Step 2: Check existing contract
        existing_contract = get_contract(
            contract_id,
            version
        )

        if existing_contract:

            if existing_contract["contract_json"] != contract:

                raise HTTPException(
                    status_code=409,
                    detail="Contract version already exists "
                           "with different content"
                )

            # Resume PR creation if previously interrupted
            if existing_contract["deployment_status"] == "PENDING_PR":

                return create_contract_pr(
                    contract_id,
                    version
                )

            return {
                "message": "Contract already exists",
                "contract_id": contract_id,
                "version": version,
                "branch_name": existing_contract["branch_name"],
                "pr_number": existing_contract["pr_number"],
                "pr_url": existing_contract["pr_url"],
                "deployment_status":
                    existing_contract["deployment_status"]
            }

        # Step 3: Validate DDL generation
        generate_ddl(contract)

        print("DDL validation successful")

        # Step 4: Generate branch name dynamically
        branch_name = (
            f"feature/{contract_id.replace('.', '_')}"
            f"_v{version}"
        )

        # Step 5: Create branch from main
        create_branch(branch_name)

        print("Branch created successfully")

        # Step 6: Commit JSON and DDL
        commit_sha = commit_contract(
            branch_name=branch_name,
            contract=contract
        )

        print("Commit successful:", commit_sha)

        # Step 7: Insert PostgreSQL metadata
        insert_contract(
            contract=contract,
            branch_name=branch_name,
            commit_sha=commit_sha
        )

        print("Metadata inserted successfully")

        # Step 8: Create PR and update PostgreSQL
        pr_result = create_contract_pr(
            contract_id=contract_id,
            version=version
        )

        # Step 9: Return final response
        return {
            "message": "Ingestion contract submitted successfully",
            "contract_id": contract_id,
            "version": version,
            "branch_name": branch_name,
            "commit_sha": commit_sha,
            "pr_number": pr_result["pr_number"],
            "pr_url": pr_result["pr_url"],
            "deployment_status":
                pr_result["deployment_status"]
        }

    except HTTPException:
        raise

    except requests.exceptions.HTTPError as error:

        raise HTTPException(
            status_code=502,
            detail=(
                f"GitHub API error: "
                f"{error.response.status_code}"
            )
        ) from error

    except requests.exceptions.RequestException as error:

        raise HTTPException(
            status_code=502,
            detail="Unable to connect to GitHub"
        ) from error

    except psycopg.Error as error:

        raise HTTPException(
            status_code=500,
            detail="PostgreSQL operation failed"
        ) from error

    except (ValueError, KeyError, TypeError, AttributeError) as error:

        raise HTTPException(
            status_code=400,
            detail=f"Contract validation failed: {error}"
        ) from error


# Get ingestion contract status
@app.get("/ingestion-contracts/{contract_id}/{version}")
def get_ingestion_contract_status(
    contract_id: str,
    version: str
):

    try:

        metadata = get_contract(
            contract_id,
            version
        )

        if metadata is None:

            raise HTTPException(
                status_code=404,
                detail="Contract not found"
            )

        return {
            "contract_id": metadata["contract_id"],
            "version": metadata["version"],
            "branch_name": metadata["branch_name"],
            "commit_sha": metadata["commit_sha"],
            "deployment_status":
                metadata["deployment_status"],
            "pr_number": metadata["pr_number"],
            "pr_url": metadata["pr_url"]
        }

    except psycopg.Error as error:

        raise HTTPException(
            status_code=500,
            detail="PostgreSQL operation failed"
        ) from error