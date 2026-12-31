# Ingestion Framework Demo

## CI/CD flow

1. **CI** (`.github/workflows/ci.yml`, on PR to `dev`): runs `scripts/validate_contract.py` for every `contracts/*.json`. It checks the contract fields and that `migrations/<id>/V<version>__create_bronze.sql` is exactly the SQL generated from the contract.
2. **CD** (`.github/workflows/cd.yml`, on push/merge to `dev`): finds the merged PR, logs in to AWS (OIDC) and sends the SSM command `IngestionDeployContract` to the EC2 instance, which runs `scripts/deploy_contract.py`.
3. **deploy_contract.py**: re-validates the contract, checks it matches PostgreSQL, sets status `DEPLOYING`, then calls `api/databricks_service.execute_sql_file()` on the CI-validated SQL file.
4. **databricks_service.py**: splits the file on `;` and sends each statement, in order, to the Databricks SQL warehouse with the SQL Statement Execution API:
   * `POST /api/2.0/sql/statements` with `warehouse_id`, `statement`, `wait_timeout=30s`
   * if still `PENDING`/`RUNNING` (e.g. warehouse starting), poll `GET /api/2.0/sql/statements/{statement_id}` every 5s (max 10 min, then cancel)
   * `SUCCEEDED` -> next statement; `FAILED`/`CANCELED` -> stop and raise
5. Status in PostgreSQL becomes `READY` (SQL executed) or `FAILED`. CD passes when the EC2 output shows `PR <n>: READY`.

## Databricks configuration

* AWS (`APP_ENV=aws`): Secrets Manager secret `ingestion/dev/databricks` as JSON with `DATABRICKS_HOST`, `DATABRICKS_TOKEN`, `DATABRICKS_WAREHOUSE_ID`.
* Local: the same three keys as environment variables or in `.env`.
* `DRY_RUN=true` only logs the SQL (status `DRY_RUN_SUCCESS`); default is to execute.
* The token's principal needs `CAN USE` on the warehouse and `USE CATALOG`, `USE SCHEMA`, `CREATE TABLE` on the target catalog/schemas (which must already exist).
