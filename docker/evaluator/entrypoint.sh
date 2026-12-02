#!/bin/bash
set -e

echo "[EVALUATOR] TASKS_DIR=${TASKS_DIR}"

echo "[EVALUATOR] Waiting for database to be ready..."
RETRY_COUNT=0
# credentials are read from the environment, never pasted into the Python source
until python3 -c "import os, psycopg2; e = os.environ; psycopg2.connect(host=e['DB_HOST'], port=e['DB_PORT'], user=e['DB_USER'], password=e['DB_PASSWORD'], dbname=e['DB_DATABASE'], sslmode=e.get('DB_SSLMODE', 'prefer'), connect_timeout=5).close()" 2>&1; do
  RETRY_COUNT=$((RETRY_COUNT + 1))
  echo "[EVALUATOR] Database connection attempt $RETRY_COUNT failed, retrying in 2 seconds..."
  sleep 2
  
  if [ $RETRY_COUNT -ge 60 ]; then
    echo "[EVALUATOR] ERROR: Could not connect to database after 60 attempts"
    exit 1
  fi
done
echo "[EVALUATOR] Database is ready!"

cd /app

# configuration is taken from the container environment, no .env file is written
echo "[EVALUATOR] Starting evaluator service..."
exec python3 evaluator.py
