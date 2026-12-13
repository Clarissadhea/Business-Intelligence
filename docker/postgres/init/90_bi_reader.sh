#!/bin/bash
# Role baca-saja untuk Power BI: hanya schema bi (data mart), tanpa akses ke dw/staging/etl_audit.
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
  CREATE ROLE bi_reader LOGIN PASSWORD '${BI_READER_PASSWORD}';
  GRANT CONNECT ON DATABASE ${POSTGRES_DB} TO bi_reader;
  GRANT USAGE ON SCHEMA bi TO bi_reader;
  GRANT SELECT ON ALL TABLES IN SCHEMA bi TO bi_reader;
  ALTER DEFAULT PRIVILEGES IN SCHEMA bi GRANT SELECT ON TABLES TO bi_reader;
EOSQL
