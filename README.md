# Ingestion Framework Demo

## CI/CD flow

Nothing is run by hand after PR approval: merging the PR into `dev` triggers CD, which logs in to Databricks as the service principal and runs the SQL.

```
PR to dev ──> CI validates contract + SQL
   │ approve + merge
   ▼
CD (GitHub Actions) ──AWS OIDC──> SSM ──> EC2: scripts/deploy_contract.py
   PostgreSQL: DEPLOYING
   ├─ Secrets Manager: ingestion/dev/databricks
   ├─ OAuth login as SP_POC_SS  (POST /oidc/v1/token)
   ├─ run each SQL statement    (POST/GET /api/2.0/sql/statements)
   └─ PostgreSQL: READY  (or FAILED)
```

1. **CI** (`.github/workflows/ci.yml`, on PR to `dev`): runs `scripts/validate_contract.py` for every `contracts/*.json`. It checks the contract fields and that `migrations/<id>/V<version>__create_bronze.sql` is exactly the SQL generated from the contract.
2. **CD** (`.github/workflows/cd.yml`, on push/merge to `dev`): finds the merged PR, logs in to AWS (OIDC) and sends the SSM command `IngestionDeployContract` to the EC2 instance, which runs `scripts/deploy_contract.py`.
3. **deploy_contract.py**: re-validates the contract, checks it matches PostgreSQL, sets status `DEPLOYING`, then calls `api/databricks_service.execute_sql_file()` on the CI-validated SQL file.
4. **databricks_service.py** runs the approved SQL file as it is (CREATE, ALTER, DROP, ...):
   * splits the file on `;`
   * points every `catalog`.`schema`.`table` name at `statestreet_poc_s3.iceberg_bronze` as `<source_schema>_<table>` (e.g. `custody`.`custody_bronze_raw`.`aws_positions` -> `statestreet_poc_s3`.`iceberg_bronze`.`custody_bronze_raw_aws_positions`). The SQL file in Git is not changed; everything except the table name is sent exactly as approved
   * sends each statement, in order, with the SQL Statement Execution API: `POST /api/2.0/sql/statements`, then poll `GET /api/2.0/sql/statements/{statement_id}` every 5s while `PENDING`/`RUNNING` (max 3 min per statement, then cancel); stops at the first failure
5. PostgreSQL `ingestion_contracts.deployment_status` (source of truth):

| Status | When |
| --- | --- |
| `DEPLOYING` | set before Databricks is called (in progress) |
| `READY` | only after every statement SUCCEEDED in Databricks |
| `FAILED` | validation, config or Databricks error |
| `DRY_RUN_SUCCESS` | `DRY_RUN=true`, SQL only logged |

   `FAILED` can be retried (re-run CD). CD passes only when the EC2 output shows `PR <n>: READY` (or `DRY_RUN_SUCCESS`).

## Databricks configuration

* Runs as the service principal `SP_POC_SS` (application ID `d73b4de0-95d0-4dc2-ae61-2db3cb7d67f0`) with OAuth M2M: `POST /oidc/v1/token` (client_credentials, scope `all-apis`) returns a ~1 hour access token used for the Statement API calls.
* AWS (`APP_ENV=aws`): Secrets Manager secret `ingestion/dev/databricks` as JSON with `DATABRICKS_HOST`, `DATABRICKS_CLIENT_ID`, `DATABRICKS_CLIENT_SECRET`, `DATABRICKS_WAREHOUSE_ID`. The EC2 role needs `secretsmanager:GetSecretValue` on it.
* Local: the same four keys as environment variables or in `.env`.
* `DRY_RUN=true` only logs the SQL (status `DRY_RUN_SUCCESS`); default is to execute.
* `TARGET_CATALOG` / `TARGET_SCHEMA` override the target (default `statestreet_poc_s3` / `iceberg_bronze`).
* The service principal needs `CAN USE` on the warehouse, `USE CATALOG` on `statestreet_poc_s3`, and `USE SCHEMA` + `CREATE TABLE` (+ `MODIFY` for ALTER on tables it does not own) on `statestreet_poc_s3.iceberg_bronze`. These are Unity Catalog grants; S3 access goes through the catalog's storage credential, so no AWS IAM permission is needed for the principal.

## One-time setup

1. Warehouse `2cf07ebe4da5b0d4`: `CAN USE` for SP_POC_SS.
2. Unity Catalog (catalog owner or metastore admin):

```sql
GRANT USE CATALOG ON CATALOG statestreet_poc_s3 TO `d73b4de0-95d0-4dc2-ae61-2db3cb7d67f0`;
GRANT USE SCHEMA, CREATE TABLE, MODIFY, SELECT ON SCHEMA statestreet_poc_s3.iceberg_bronze TO `d73b4de0-95d0-4dc2-ae61-2db3cb7d67f0`;
```

3. AWS Secrets Manager `ingestion/dev/databricks` (ap-south-1):

```json
{
  "DATABRICKS_HOST": "https://dbc-e38ae912-e56c.cloud.databricks.com",
  "DATABRICKS_CLIENT_ID": "d73b4de0-95d0-4dc2-ae61-2db3cb7d67f0",
  "DATABRICKS_CLIENT_SECRET": "<service principal OAuth secret>",
  "DATABRICKS_WAREHOUSE_ID": "2cf07ebe4da5b0d4"
}
```

4. EC2 instance role: `secretsmanager:GetSecretValue` on that secret; EC2 runs with `APP_ENV=aws` and without `DRY_RUN=true`.

## Day-to-day: adding or changing a table

1. Generate the contract and SQL (API) -> feature branch + PR to `dev` (status `PENDING_APPROVAL`).
2. CI must be green; reviewer checks the SQL in `migrations/` and approves.
3. Merge. CD starts automatically; follow it in GitHub Actions -> "Ingestion Contract CD".
4. Check the result: CD green and `deployment_status = READY` in PostgreSQL; tables in `statestreet_poc_s3.iceberg_bronze`.
5. If `FAILED`: read the CD / EC2 log (`Statement ... FAILED: <Databricks error>`), fix the cause (permission, SQL), then re-run the CD workflow; `FAILED` contracts are picked up again.
