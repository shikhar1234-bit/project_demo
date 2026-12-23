import json
import re
import sys

from pathlib import Path

from api.ddl_generator import generate_ddl


ROOT = Path(__file__).resolve().parents[1]


# Validate mandatory contract fields
def validate_required_fields(contract):

    required_fields = [
        "id",
        "version",
        "engine",
        "source",
        "source_schema"
    ]

    for field in required_fields:

        if field not in contract:
            raise ValueError(
                f"Missing mandatory field: {field}"
            )

        if contract[field] is None:
            raise ValueError(
                f"Null value for field: {field}"
            )

    print("Mandatory fields validated successfully")


# Validate contract ID
def validate_contract_id(contract_id):

    pattern = r"[a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)*"

    if not isinstance(contract_id, str) or not re.fullmatch(
        pattern, contract_id
    ):
        raise ValueError(
            f"Invalid contract ID: {contract_id}"
        )

    print("Contract ID validated successfully")


# Validate contract version
def validate_version(version):

    pattern = r"[0-9]+\.[0-9]+\.[0-9]+"

    if not isinstance(version, str) or not re.fullmatch(
        pattern, version
    ):
        raise ValueError(
            f"Invalid contract version: {version}"
        )

    print("Contract version validated successfully")


# Read and validate JSON
def load_contract(contract_path):

    if not contract_path.is_file():
        raise FileNotFoundError(
            f"Contract file missing: {contract_path}"
        )

    with open(
        contract_path,
        "r",
        encoding="utf-8"
    ) as file:

        contract = json.load(file)

    if not isinstance(contract, dict):
        raise ValueError(
            "Contract must be a JSON object"
        )

    print("JSON syntax validated successfully")

    return contract


# Validate corresponding DDL
def validate_ddl(contract):

    contract_id = contract["id"]

    version = contract["version"]

    ddl_path = (
        ROOT
        / "migrations"
        / contract_id
        / f"V{version}__create_bronze.sql"
    )

    if not ddl_path.is_file():
        raise FileNotFoundError(
            f"DDL file missing: {ddl_path}"
        )

    print("DDL file found:", ddl_path)

    actual_ddl = ddl_path.read_text(
        encoding="utf-8"
    )

    expected_ddl = generate_ddl(contract)

    if actual_ddl.strip() != expected_ddl.strip():

        raise ValueError(
            "Submitted DDL does not match "
            "the generated contract DDL"
        )

    print("DDL matches the ingestion contract")


# Complete validation orchestration
def validate_contract(contract_path):

    contract_path = Path(contract_path).resolve()

    print("\nStarting contract validation")

    print("Contract file:", contract_path)

    contract = load_contract(contract_path)

    validate_required_fields(contract)

    validate_contract_id(contract["id"])

    validate_version(contract["version"])

    expected_path = (
        ROOT
        / "contracts"
        / f"{contract['id']}.json"
    )

    if contract_path != expected_path:

        raise ValueError(
            f"Expected contract path: {expected_path}"
        )

    print("Contract filename validated successfully")

    validate_ddl(contract)

    print("\nAll validation checks passed")

    return True


# Command-line execution
if __name__ == "__main__":

    if len(sys.argv) != 2:

        print(
            "Usage: python -m scripts.validate_contract "
            "contracts/<contract_id>.json"
        )

        sys.exit(1)

    try:

        validate_contract(sys.argv[1])

    except Exception as error:

        print("\nCONTRACT VALIDATION FAILED")

        print("Reason:", error)

        sys.exit(1)

    sys.exit(0)