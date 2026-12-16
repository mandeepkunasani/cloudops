#!/usr/bin/env bash
# Optional: run CloudOps itself inside kind (k8s/cloudops/cloudops.yaml)
set -euo pipefail
cd "$(dirname "$0")/.."
docker build -t cloudops/backend:local backend
docker build -t cloudops/frontend:local frontend
kind load docker-image cloudops/backend:local cloudops/frontend:local --name cloudops
kubectl apply -f k8s/cloudops/cloudops.yaml
kubectl -n cloudops get secret cloudops-env >/dev/null 2>&1 || kubectl -n cloudops create secret generic cloudops-env --from-env-file=.env
kubectl -n cloudops rollout status deploy/backend --timeout=300s
echo "Port-forward: kubectl -n cloudops port-forward svc/frontend 8088:80"
