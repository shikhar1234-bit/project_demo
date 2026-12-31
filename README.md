# Ingestion Framework Demo

## CI/CD flow

1. **CI** (`.github/workflows/ci.yml`, on PR to `dev`): runs `scripts/validate_contract.py` for every `contracts/*.json`. It checks the contract fields and that `migrations/<id>/V<version>__create_bronze.sql` is exactly the SQL generated from the contract.
2. **CD** (`.github/workflows/cd.yml`, on push/merge to `dev`): finds the merged PR, logs in to AWS (OIDC) and sends the SSM command `IngestionDeployContract` to the EC2 instance, which runs `scripts/deploy_contract.py`.
3. **deploy_contract.py**: re-validates the contract, checks it matches PostgreSQL, sets status `DEPLOYING`, then calls `api/databricks_service.execute_sql_file()` on the CI-validated SQL file.
4. **databricks_service.py**:
   * splits the file on `;`; every statement must be `CREATE TABLE IF NOT EXISTS `c`.`s`.`t``, otherwise nothing runs
   * points each table at `statestreet_poc_s3.iceberg_bronze` as `<source_schema>_<table>` (e.g. `custody`.`custody_bronze_raw`.`aws_positions` -> `statestreet_poc_s3.iceberg_bronze.custody_bronze_raw_aws_positions`). The SQL file in Git is not changed; columns and `USING ICEBERG` are sent exactly as CI validated them
   * sends each statement, in order, with the SQL Statement Execution API: `POST /api/2.0/sql/statements`, then poll `GET /api/2.0/sql/statements/{statement_id}` every 5s while `PENDING`/`RUNNING` (max 10 min, then cancel)
   * after each `SUCCEEDED`, confirms the table exists with `GET /api/2.1/unity-catalog/tables/{full_name}`; stops at the first failure
5. PostgreSQL `ingestion_contracts.deployment_status` (source of truth):

| Status | When |
| --- | --- |
| `DEPLOYING` | set before Databricks is called (in progress) |
| `READY` | only after every table was created and verified |
| `PARTIALLY_DEPLOYED` | at least one table created, then a statement failed |
| `FAILED` | validation/config error, or the first statement failed (nothing created) |
| `DRY_RUN_SUCCESS` | `DRY_RUN=true`, SQL only logged |

   `FAILED` and `PARTIALLY_DEPLOYED` can be retried (re-run CD); `IF NOT EXISTS` skips tables already created. CD passes only when the EC2 output shows `PR <n>: READY` (or `DRY_RUN_SUCCESS`).

## Databricks configuration

* AWS (`APP_ENV=aws`): Secrets Manager secret `ingestion/dev/databricks` as JSON with `DATABRICKS_HOST`, `DATABRICKS_TOKEN`, `DATABRICKS_WAREHOUSE_ID`.
* Local: the same three keys as environment variables or in `.env`.
* `DRY_RUN=true` only logs the SQL (status `DRY_RUN_SUCCESS`); default is to execute.
* `TARGET_CATALOG` / `TARGET_SCHEMA` override the target (default `statestreet_poc_s3` / `iceberg_bronze`).
* The token's principal needs `CAN USE` on the warehouse, `USE CATALOG` on `statestreet_poc_s3`, and `USE SCHEMA` + `CREATE TABLE` on `statestreet_poc_s3.iceberg_bronze`.
* If `ingestion_contracts.deployment_status` has a CHECK constraint or enum, add `PARTIALLY_DEPLOYED` to it.
