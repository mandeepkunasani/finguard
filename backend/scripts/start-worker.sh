#!/bin/sh
set -e
# Wait for the API to finish migrations
for i in $(seq 1 60); do
  curl -sf http://api:8000/api/health >/dev/null && break
  echo "Waiting for API ($i/60)…"; sleep 3
done
exec python -m app.worker
