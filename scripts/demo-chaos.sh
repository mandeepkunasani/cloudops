#!/usr/bin/env bash
# Inject real failures into demo-app to exercise alerts -> incidents.
#   ./scripts/demo-chaos.sh errors   # 60% of /api requests return 503
#   ./scripts/demo-chaos.sh slow     # +800ms latency
#   ./scripts/demo-chaos.sh down     # stop the container (service_down rule)
#   ./scripts/demo-chaos.sh reset
set -euo pipefail
URL=${DEMO_URL:-http://localhost:8081}
H=(-H "content-type: application/json" -H "x-chaos-token: ${CHAOS_TOKEN:-}")
case "${1:-}" in
  errors) curl -s "${H[@]}" -XPOST "$URL/chaos" -d '{"error_rate":0.6,"extra_latency_ms":0}';;
  slow)   curl -s "${H[@]}" -XPOST "$URL/chaos" -d '{"error_rate":0,"extra_latency_ms":800}';;
  down)   docker compose stop demo-app;;
  up)     docker compose start demo-app;;
  reset)  curl -s "${H[@]}" -XPOST "$URL/chaos" -d '{"error_rate":0,"extra_latency_ms":0}';;
  *) echo "usage: $0 errors|slow|down|up|reset"; exit 1;;
esac
echo
