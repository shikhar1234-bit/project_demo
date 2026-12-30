CREATE TABLE IF NOT EXISTS `custody`.`custody_bronze_raw`.`aws_positions` (
    `_ingested_at` TIMESTAMP,
    `_run_id` STRING,
    `_contract_version` STRING,
    `_feed_type` STRING,
    `_transport_meta` MAP<STRING, STRING>,
    `_raw_payload` STRING
)
USING ICEBERG;

CREATE TABLE IF NOT EXISTS `custody`.`custody_bronze`.`aws_positions` (
    `account_id` STRING,
    `security_id` STRING,
    `quantity` DECIMAL(18,4),
    `as_of_date` DATE,
    `file_version` INT,
    `_updated_at` TIMESTAMP,
    `_run_id` STRING,
    `_contract_version` STRING
)
USING ICEBERG;

CREATE TABLE IF NOT EXISTS `custody`.`custody_bronze_quarantine`.`aws_positions` (
    `_quarantined_at` TIMESTAMP,
    `_run_id` STRING,
    `_contract_version` STRING,
    `_rule_id` STRING,
    `_reason` STRING,
    `_raw_ingested_at` TIMESTAMP,
    `_transport_meta` MAP<STRING, STRING>,
    `_raw_payload` STRING
)
USING ICEBERG;
