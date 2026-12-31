import os
import json
import boto3

from pathlib import Path
from functools import lru_cache
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]

APP_ENV = os.getenv("APP_ENV", "local").lower()

AWS_REGION = os.getenv(
    "AWS_REGION",
    "ap-south-1"
)


if APP_ENV not in ("local", "aws"):
    raise ValueError("Invalid APP_ENV configuration")


if APP_ENV == "local":
    load_dotenv(ROOT / ".env")


@lru_cache(maxsize=1)
def get_secrets_client():

    return boto3.client(
        "secretsmanager",
        region_name=AWS_REGION
    )


@lru_cache(maxsize=10)
def get_aws_secret(secret_name):

    client = get_secrets_client()

    response = client.get_secret_value(
        SecretId=secret_name
    )

    secret = json.loads(
        response["SecretString"]
    )

    if not isinstance(secret, dict):
        raise ValueError(
            "Secret must contain a JSON object"
        )

    return secret


def get_github_config():

    if APP_ENV == "aws":

        config = get_aws_secret(
            "ingestion/dev/github"
        )

    else:

        config = {
            "GITHUB_TOKEN": os.getenv("GITHUB_TOKEN"),
            "GITHUB_OWNER": os.getenv("GITHUB_OWNER"),
            "GITHUB_REPO": os.getenv("GITHUB_REPO"),
            "GITHUB_BASE_BRANCH": os.getenv(
                "GITHUB_BASE_BRANCH", "main"
            ),
            "GITHUB_TARGET_BRANCH": os.getenv(
                "GITHUB_TARGET_BRANCH", "dev"
            )
        }

    required_keys = [
        "GITHUB_TOKEN",
        "GITHUB_OWNER",
        "GITHUB_REPO"
    ]

    for key in required_keys:

        if not config.get(key):
            raise ValueError(
                f"Missing GitHub configuration: {key}"
            )

    return config


def get_databricks_config():

    if APP_ENV == "aws":

        secret = get_aws_secret(
            "ingestion/dev/databricks"
        )

    else:

        secret = os.environ

    # Service principal (OAuth machine-to-machine) credentials
    config = {
        "host": secret.get("DATABRICKS_HOST"),
        "client_id": secret.get("DATABRICKS_CLIENT_ID"),
        "client_secret": secret.get("DATABRICKS_CLIENT_SECRET"),
        "warehouse_id": secret.get("DATABRICKS_WAREHOUSE_ID")
    }

    for key, value in config.items():

        if not value:
            raise ValueError(
                f"Missing Databricks configuration: {key}"
            )

    return config


def get_database_config():

    if APP_ENV == "aws":

        secret = get_aws_secret(
            "ingestion/dev/postgres"
        )

        return {
            "host": secret["host"],
            "port": int(secret.get("port", 5432)),
            "dbname": secret.get("dbname") or "ingestion_db",
            "user": secret["username"],
            "password": secret["password"],
            "sslmode": "verify-full",
            "sslrootcert": os.getenv(
                "RDS_CA_PATH",
                "/app/certs/global-bundle.pem"
            )
        }

    database_url = os.environ["DATABASE_URL"].strip()

    if (
        len(database_url) >= 2
        and database_url[0] == database_url[-1]
        and database_url[0] in ('"', "'")
    ):
        database_url = database_url[1:-1]

    return {
        "conninfo": database_url
    }