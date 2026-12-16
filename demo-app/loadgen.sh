#!/bin/sh
# Generates steady real traffic against demo-app so Prometheus/Loki have data.
TARGET=${TARGET:-http://demo-app:8000}
echo "loadgen -> $TARGET"
while true; do
  curl -s -o /dev/null "$TARGET/api/items"
  curl -s -o /dev/null "$TARGET/api/items/$(( $(date +%s) % 25 + 1 ))"
  curl -s -o /dev/null -X POST "$TARGET/api/checkout"
  sleep 0.3
done
