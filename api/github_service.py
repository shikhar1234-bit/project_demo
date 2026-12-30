import os
import json
import requests

from pathlib import Path
from dotenv import load_dotenv

from api.ddl_generator import generate_ddl

from api.database_service import (
    get_contract,
    update_pr_details
)


ROOT = Path(__file__).resolve().parents[1]

load_dotenv(ROOT / ".env")


from api.secrets_service import APP_ENV, get_github_config

_config = get_github_config()

TOKEN = _config["GITHUB_TOKEN"]
OWNER = _config["GITHUB_OWNER"]
REPO = _config["GITHUB_REPO"]

BASE_BRANCH = _config.get("GITHUB_BASE_BRANCH") or "main"
TARGET_BRANCH = _config.get("GITHUB_TARGET_BRANCH") or "dev"




if not all([TOKEN, OWNER, REPO]):
    raise ValueError("Missing GitHub configuration")


BASE_URL = f"https://api.github.com/repos/{OWNER}/{REPO}"


HEADERS = {
    "Authorization": f"Bearer {TOKEN}",
    "Accept": "application/vnd.github+json"
}


# Step 1: Fetch latest commit SHA of a branch
def get_branch_sha(branch_name):

    url = f"{BASE_URL}/git/ref/heads/{branch_name}"

    response = requests.get(
        url,
        headers=HEADERS,
        timeout=15
    )

    response.raise_for_status()

    return response.json()["object"]["sha"]


# Step 2: Create a new branch from main
def create_branch(branch_name, base_branch=BASE_BRANCH):

    sha = get_branch_sha(base_branch)

    url = f"{BASE_URL}/git/refs"

    payload = {
        "ref": f"refs/heads/{branch_name}",
        "sha": sha
    }

    response = requests.post(
        url,
        headers=HEADERS,
        json=payload,
        timeout=15
    )

    response.raise_for_status()

    print(f"Branch created successfully: {branch_name}")

    return response.json()


# Step 3: Fetch existing root tree SHA
def get_tree_sha(commit_sha):

    url = f"{BASE_URL}/git/commits/{commit_sha}"

    response = requests.get(
        url,
        headers=HEADERS,
        timeout=15
    )

    response.raise_for_status()

    return response.json()["tree"]["sha"]


# Step 4: Create a new tree containing files
def create_tree(base_tree_sha, files):

    url = f"{BASE_URL}/git/trees"

    tree_entries = []

    for file_path, content in files.items():

        tree_entries.append({
            "path": file_path,
            "mode": "100644",
            "type": "blob",
            "content": content
        })

    payload = {
        "base_tree": base_tree_sha,
        "tree": tree_entries
    }

    response = requests.post(
        url,
        headers=HEADERS,
        json=payload,
        timeout=30
    )

    response.raise_for_status()

    return response.json()["sha"]


# Step 5: Create a commit
def create_commit(message, tree_sha, parent_sha):

    url = f"{BASE_URL}/git/commits"

    payload = {
        "message": message,
        "tree": tree_sha,
        "parents": [parent_sha]
    }

    response = requests.post(
        url,
        headers=HEADERS,
        json=payload,
        timeout=15
    )

    response.raise_for_status()

    return response.json()["sha"]


# Step 6: Update the branch pointer
def update_branch(branch_name, commit_sha):

    url = f"{BASE_URL}/git/refs/heads/{branch_name}"

    payload = {
        "sha": commit_sha,
        "force": False
    }

    response = requests.patch(
        url,
        headers=HEADERS,
        json=payload,
        timeout=15
    )

    response.raise_for_status()

    return response.json()


# Step 7: Orchestrate the complete commit process
def commit_contract(branch_name, contract):

    contract_id = contract["id"]
    version = contract["version"]

    # Generate DDL
    ddl_content = generate_ddl(contract)

    # Convert Python dictionary into formatted JSON
    json_content = json.dumps(
        contract,
        indent=4,
        ensure_ascii=False
    ) + "\n"

    # Define repository file paths
    files = {
        f"contracts/{contract_id}.json":
            json_content,

        f"migrations/{contract_id}/V{version}__create_bronze.sql":
            ddl_content
    }

    # Fetch existing commit
    parent_sha = get_branch_sha(branch_name)

    print("Parent commit SHA:", parent_sha)

    # Fetch existing tree
    base_tree_sha = get_tree_sha(parent_sha)

    print("Existing tree SHA:", base_tree_sha)

    # Create updated tree
    new_tree_sha = create_tree(base_tree_sha, files)

    print("New tree SHA:", new_tree_sha)

    # Prevent empty commits
    if new_tree_sha == base_tree_sha:

        print("No changes detected")

        return parent_sha

    # Create new commit
    commit_message = (
        f"Add ingestion contract {contract_id} "
        f"version {version}"
    )

    new_commit_sha = create_commit(
        commit_message,
        new_tree_sha,
        parent_sha
    )

    print("New commit SHA:", new_commit_sha)

    # Move branch to new commit
    update_branch(
        branch_name,
        new_commit_sha
    )

    print("Branch updated successfully")

    return new_commit_sha


# Step 8: Check whether an open PR already exists
def get_existing_pr(
    branch_name,
    target_branch=TARGET_BRANCH
):

    url = f"{BASE_URL}/pulls"

    params = {
        "state": "open",
        "head": f"{OWNER}:{branch_name}",
        "base": target_branch
    }

    response = requests.get(
        url,
        headers=HEADERS,
        params=params,
        timeout=15
    )

    response.raise_for_status()

    pull_requests = response.json()

    if pull_requests:

        print("Existing pull request found")

        return pull_requests[0]

    return None


# Step 9: Create a new pull request
def create_pull_request(
    branch_name,
    title,
    description,
    target_branch=TARGET_BRANCH
):

    # Prevent duplicate open PRs
    existing_pr = get_existing_pr(
        branch_name,
        target_branch
    )

    if existing_pr:

        print(
            "Pull request already exists:",
            existing_pr["html_url"]
        )

        return existing_pr

    url = f"{BASE_URL}/pulls"

    payload = {
        "title": title,
        "body": description,
        "head": branch_name,
        "base": target_branch
    }

    response = requests.post(
        url,
        headers=HEADERS,
        json=payload,
        timeout=15
    )

    response.raise_for_status()

    pr = response.json()

    print("Pull request created successfully")

    print("PR Number:", pr["number"])

    print("PR URL:", pr["html_url"])

    return pr


# Step 10: Create PR and update PostgreSQL metadata
def create_contract_pr(contract_id, version):

    # Fetch existing metadata from PostgreSQL
    metadata = get_contract(
        contract_id,
        version
    )

    if metadata is None:

        raise ValueError(
            f"Contract {contract_id} version {version} "
            "not found in PostgreSQL"
        )

    branch_name = metadata["branch_name"]

    deployment_status = metadata["deployment_status"]

    print("Contract ID:", contract_id)
    print("Version:", version)
    print("Branch name:", branch_name)
    print("Current deployment status:", deployment_status)

    # If PR details are already recorded
    if deployment_status == "PENDING_APPROVAL":

        print("PR already recorded in PostgreSQL")

        return {
            "contract_id": contract_id,
            "version": version,
            "branch_name": branch_name,
            "pr_number": metadata["pr_number"],
            "pr_url": metadata["pr_url"],
            "deployment_status": deployment_status
        }

    # Only allow PR creation for pending contracts
    if deployment_status != "PENDING_PR":

        raise ValueError(
            "Cannot create PR for contract with status "
            f"{deployment_status}"
        )

    # Verify that GitHub commit matches PostgreSQL metadata
    current_sha = get_branch_sha(branch_name)

    stored_sha = metadata["commit_sha"]

    if current_sha != stored_sha:

        raise ValueError(
            "GitHub branch commit SHA does not match "
            "PostgreSQL commit SHA"
        )

    print("Commit SHA verified successfully")

    # Generate PR title
    title = (
        f"Add ingestion contract {contract_id} "
        f"v{version}"
    )

    # Generate PR description
    description = f"""
## Ingestion Contract

### Contract Information

- Contract ID: {contract_id}
- Version: {version}
- Source branch: {branch_name}
- Target branch: {TARGET_BRANCH}
- Commit SHA: {stored_sha}

### Changes

- Added ingestion contract JSON
- Added raw Iceberg table DDL
- Added curated Iceberg table DDL
- Added quarantine Iceberg table DDL

### Files

- contracts/{contract_id}.json
- migrations/{contract_id}/V{version}__create_bronze.sql

### Review

Please review the ingestion contract and DDL scripts.

Generated automatically through the ingestion API.
"""

    # Create GitHub PR
    pr = create_pull_request(
        branch_name=branch_name,
        title=title,
        description=description,
        target_branch=TARGET_BRANCH
    )

    # Verify PR contains the expected commit
    if pr["head"]["sha"] != stored_sha:

        raise ValueError(
            "Pull request head SHA does not match "
            "the stored commit SHA"
        )

    # Extract required PR details
    pr_number = pr["number"]

    pr_url = pr["html_url"]

    # Update PostgreSQL
    result = update_pr_details(
        contract_id=contract_id,
        version=version,
        pr_number=pr_number,
        pr_url=pr_url
    )

    print("PostgreSQL metadata updated successfully")

    return {
        "contract_id": contract_id,
        "version": version,
        "branch_name": branch_name,
        "commit_sha": stored_sha,
        "pr_number": pr_number,
        "pr_url": pr_url,
        "deployment_status": result["deployment_status"]
    }


# Local testing - Read-only GitHub connectivity
if __name__ == "__main__":

    try:

        print("Environment:", APP_ENV)
        print("Repository:", f"{OWNER}/{REPO}")

        main_sha = get_branch_sha(BASE_BRANCH)

        print("Main branch SHA:", main_sha)

        dev_sha = get_branch_sha(TARGET_BRANCH)

        print("Dev branch SHA:", dev_sha)

        print("GitHub connection successful")

    except requests.exceptions.HTTPError as error:

        print("GitHub API error:", error)

        raise

    except requests.exceptions.RequestException as error:

        print("GitHub connection failed:", error)

        raise