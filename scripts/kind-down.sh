#!/usr/bin/env bash
set -euo pipefail
kind delete cluster --name cloudops
rm -f "$(dirname "$0")/../deploy/kube/config" "$(dirname "$0")/../deploy/kube/config.host"
