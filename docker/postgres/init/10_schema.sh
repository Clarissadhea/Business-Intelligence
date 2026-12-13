#!/bin/bash
# Menjalankan DDL dari folder sql/ (sumber tunggal, juga dipakai untuk rebuild/DR).
set -e
for f in /sql/0*.sql; do
  echo ">> $f"
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f "$f"
done
