#!/usr/bin/env bash
# Creates a local kind cluster "cloudops", deploys demo-app, installs metrics-server and writes a
# least-privilege kubeconfig for CloudOps to deploy/kube/config.
set -euo pipefail
cd "$(dirname "$0")/.."
CLUSTER=cloudops

command -v kind >/dev/null || { echo "Install kind: brew install kind"; exit 1; }
command -v kubectl >/dev/null || { echo "Install kubectl: brew install kubectl"; exit 1; }

if ! kind get clusters | grep -qx "$CLUSTER"; then
  kind create cluster --name "$CLUSTER" --wait 120s
fi
kubectl config use-context "kind-$CLUSTER"

echo "==> Building and loading demo-app image"
docker build -t cloudops/demo-app:local-1.0.0 --build-arg APP_VERSION=local-1.0.0 demo-app
kind load docker-image cloudops/demo-app:local-1.0.0 --name "$CLUSTER"

echo "==> metrics-server (for pod CPU/memory in the Kubernetes explorer)"
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
kubectl -n kube-system patch deployment metrics-server --type=json \
  -p='[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]' || true

echo "==> demo workload + least-privilege CloudOps service account"
kubectl apply -f k8s/demo/demo-app.yaml
kubectl apply -f k8s/cloudops-rbac.yaml
kubectl -n demo rollout status deployment/demo-app --timeout=180s

echo "==> Writing deploy/kube/config (service-account token, NOT your admin credentials)"
for i in $(seq 1 30); do
  TOKEN=$(kubectl -n cloudops-system get secret cloudops-token -o jsonpath='{.data.token}' 2>/dev/null | base64 --decode || true)
  [ -n "$TOKEN" ] && break; sleep 1
done
CA=$(kubectl -n cloudops-system get secret cloudops-token -o jsonpath='{.data.ca\.crt}')
mkdir -p deploy/kube
# Inside Docker the API server is reachable on the kind network as <cluster>-control-plane:6443
cat > deploy/kube/config <<KCFG
apiVersion: v1
kind: Config
clusters:
- name: kind-$CLUSTER
  cluster:
    server: https://$CLUSTER-control-plane:6443
    certificate-authority-data: $CA
users:
- name: cloudops-sa
  user:
    token: $TOKEN
contexts:
- name: cloudops-sa
  context: { cluster: kind-$CLUSTER, user: cloudops-sa }
current-context: cloudops-sa
KCFG
chmod 600 deploy/kube/config
# Host variant (for running the backend natively on your Mac)
sed "s#https://$CLUSTER-control-plane:6443#$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')#" deploy/kube/config > deploy/kube/config.host
chmod 600 deploy/kube/config.host
echo "Done. Start CloudOps with: docker compose -f docker-compose.yml -f docker-compose.kind.yml up -d --build"
