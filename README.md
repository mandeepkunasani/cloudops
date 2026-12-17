# CloudOps

CloudOps is a cloud infrastructure management platform. Engineering teams use it to register applications, deploy them through GitHub Actions, inspect Kubernetes and Docker infrastructure, watch metrics, logs and SLOs, run incidents from alert to post-mortem, plan Terraform changes safely and review costs, all in one app.

**Stack:** React + TypeScript + Vite + Tailwind · FastAPI · PostgreSQL (SQLAlchemy + Alembic) · Redis · Docker Compose · Kubernetes (kind) · Terraform · GitHub Actions · Prometheus + Alertmanager + Grafana · Loki + Grafana Alloy · OpenTelemetry → Jaeger · JWT + RBAC.

---

## Live demo

| | |
|---|---|
| App | https://cloudops-mandeep.netlify.app |
| API | https://cloudops-api-hb4r.onrender.com (docs at `/docs`) |
| Demo login | admin@cloudops.local / Admin@12345 |

Hosted on free tiers (Netlify + Render + Neon). The API sleeps when idle, so the first request after a break can take about a minute. The hosted demo has no Kubernetes cluster, Prometheus or GitHub connection, so those panels show "Integration not configured".

## 1. Honesty rules built into the code

| Area | What CloudOps does |
|---|---|
| Deployments | A deployment becomes `success` **only** when its GitHub Actions run reports `conclusion=success` (verified webhook or API sync). Until then it shows `dispatched` / `queued` / `in_progress`. |
| Monitoring | Every number is a live Prometheus/Loki/Kubernetes query, stamped with its source and fetch time. Missing series show as **—**, and an unconfigured integration shows *"Integration not configured"*. |
| Costs | Costs are **estimates**: real container CPU/memory from Prometheus × your rate card. Demo history can be generated, but it is stored as `synthetic` and shown with a purple **synthetic** badge. Real billing appears only with AWS Cost Explorer. |
| Seed data | Seeding creates only users, a workspace, the `demo-app` application, alert rules and SLOs. It creates **no** fake deployments, metrics, incidents or resources. |
| Terraform | Nothing is ever auto-applied. Apply needs a successful plan, approval by a *different* engineer who types the plan hash, an unchanged plan file (sha256 check) and `TERRAFORM_APPLY_ENABLED=true`. |
| Kubernetes | CloudOps only connects to an explicitly configured cluster, using a least-privilege service account (read access plus scale/restart in `demo` only). Destructive actions need a typed confirmation. |

---

## 2. Mac setup (Apple Silicon or Intel)

### 2.1 Prerequisites

```bash
# Homebrew: https://brew.sh
brew install --cask docker          # Docker Desktop: open it once and give it at least 6 GB RAM
brew install kind kubectl git python@3.12 node@22 terraform
```

### 2.2 Configure

```bash
unzip cloudops.zip && cd cloudops
cp .env.example .env
# put real values in .env:
#   JWT_SECRET            -> openssl rand -hex 32
#   ALERT_INGEST_TOKEN    -> openssl rand -hex 24
#   SECRET_ENCRYPTION_KEY -> python3 -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"
#                            (pip3 install cryptography first, or leave it empty for local dev)
```

### 2.3 Run the whole platform (no AWS needed)

```bash
docker compose up -d --build        # first build takes a few minutes
docker compose ps                   # everything should be "running"/"healthy"
```

| URL | What |
|---|---|
| http://localhost:5173 | **CloudOps UI** |
| http://localhost:8000/docs | API (OpenAPI) |
| http://localhost:3001 | Grafana (admin / admin): "CloudOps overview" dashboard |
| http://localhost:9090 | Prometheus |
| http://localhost:16686 | Jaeger (OpenTelemetry traces) |
| http://localhost:8081 | demo-app (the sample service being monitored) |

**Demo logins** (change them after the first login):

| Role | Email | Password |
|---|---|---|
| Super Admin | admin@cloudops.local | Admin@12345 |
| DevOps Engineer | devops@cloudops.local | Devops@12345 |
| Developer | dev@cloudops.local | Developer@12345 |
| Viewer | viewer@cloudops.local | Viewer@12345 |

### 2.4 Add a local Kubernetes cluster (kind)

```bash
./scripts/kind-up.sh                # cluster "cloudops", demo-app (2 replicas), metrics-server, least-privilege SA
docker compose -f docker-compose.yml -f docker-compose.kind.yml up -d   # backend joins the kind network
```

The Kubernetes explorer now shows nodes, namespaces, pods (with restart counts), deployments, services, events and pod CPU/memory. A DevOps user can **Scale** or **Restart** `demo/demo-app` after typing its name.

The kubeconfig in `deploy/kube/config` holds a *service-account token*, not your admin credentials. Its permissions are defined in `k8s/cloudops-rbac.yaml`.

### 2.5 Run without Docker (for development)

```bash
# infrastructure only
docker compose up -d postgres redis prometheus loki alloy node-exporter cadvisor demo-app loadgen
# backend
cd backend && python3.12 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
export DATABASE_URL=postgresql+psycopg://cloudops:cloudops@localhost:5432/cloudops
export PROMETHEUS_URL=http://localhost:9090 LOKI_URL=http://localhost:3100
alembic upgrade head && python -m app.seed && uvicorn app.main:app --reload
# frontend (new terminal)
cd frontend && npm install && npm run dev     # http://localhost:5173 (proxies /api to :8000)
```

---

## 3. Demo walkthrough (definition of done)

1. **Register an application**: Applications → *Register application* (or use the seeded `demo-app`).
2. **Inspect infrastructure**: Infrastructure → *Sync Docker* (containers via cAdvisor) and *Sync Kubernetes* (with kind).
3. **Monitor containers and Kubernetes**: Monitoring → Metrics / Containers / Targets, and the Kubernetes explorer.
4. **Initiate a deployment** (needs GitHub, see §4): Applications → demo-app → choose environment → *Deploy via GitHub Actions*. Production waits for approval from a different DevOps user.
5. **View logs and metrics**: Logs → `{service="demo-app"}`; Grafana dashboard; Jaeger traces.
6. **Investigate an incident**: run `./scripts/demo-chaos.sh errors`. Within about 1 minute the *Elevated HTTP 5xx error rate* rule fires and an incident opens automatically. Prometheus → Alertmanager → CloudOps also delivers `DemoAppHighErrorRate`. Then acknowledge, assign, add notes, resolve and download the post-incident report. Finish with `./scripts/demo-chaos.sh reset`. Use `./scripts/demo-chaos.sh down` to fire *Service down*.
7. **Review costs**: Costs → *Collect usage now* (real usage × rate card). Optionally *Generate synthetic demo history*, which is clearly labelled, to see trends, anomaly detection and budgets.
8. **Terraform**: Terraform → `local-kind-namespace` (works against kind with no AWS) or any AWS template → *Generate & plan* → a second DevOps user/admin approves with the plan hash → apply (only if `TERRAFORM_APPLY_ENABLED=true`).

---

## 4. Real deployments with GitHub Actions

1. Push this project to your GitHub repository (it contains `.github/workflows/deploy.yml` and `ci.yml`).
2. Create a **fine-grained PAT** for that repo with *Actions: Read and write* and *Contents: Read*. Paste it in CloudOps → Settings → GitHub token → *Test token*.
3. In CloudOps → Applications → demo-app, set the repository to `your-user/your-repo` (or set `DEMO_APP_REPO` in `.env` before first start).
4. Choose where the workflow deploys:
   * **Local kind cluster (recommended for this demo):** install a [self-hosted runner](https://docs.github.com/actions/hosting-your-own-runners) on your Mac and set the repo variable `DEPLOY_TARGET=kind`. The job builds the image, runs `kind load` and `kubectl rollout status`.
   * **Remote cluster:** leave `DEPLOY_TARGET` unset, then add a repo secret `KUBECONFIG_B64` (`base64 -i kubeconfig`). The image is pushed to GHCR.
5. Optional: add instant status updates with a repo webhook → `https://<public-url>/api/webhooks/github` (content type JSON, event *Workflow runs*, secret = `GITHUB_WEBHOOK_SECRET`). For local use, expose port 8000 with `ngrok http 8000` or `smee`. Without a webhook, CloudOps polls GitHub every 30 s for in-flight deployments.

Failed runs are **diagnosed** automatically. CloudOps downloads the failed job logs and matches evidence such as ErrImagePull, CrashLoopBackOff, OOMKilled, rollout timeouts, test failures, dependency or permission errors. The matching log lines are shown, and *Roll back* redeploys the last version GitHub confirmed successful.

---

## 5. Architecture

```
 Browser ── React SPA (nginx) ──/api──▶ FastAPI backend ──▶ PostgreSQL (state, audit, encrypted secrets)
                                          │   │   │   └──▶ Redis (rate limiting)
                                          │   │   └──────▶ GitHub REST API (workflow_dispatch, runs, job logs) ◀── signed webhooks
                                          │   └──────────▶ Kubernetes API (least-privilege SA; kind locally)
                                          ├─────────────▶ Prometheus (metrics, SLOs, alert-rule evaluation every 30 s)
                                          ├─────────────▶ Loki (LogQL)
                                          └─ terraform CLI (isolated per-run dirs; plan → approve → apply)
 demo-app ──/metrics──▶ Prometheus ◀── node-exporter, cAdvisor        Prometheus rules ─▶ Alertmanager ─▶ /api/webhooks/alertmanager/{workspace}
 all containers' stdout ──▶ Grafana Alloy ──▶ Loki                     OTel SDK (backend, demo-app) ─▶ OTel Collector ─▶ Jaeger
```

Backend layout: `app/routers/*` (HTTP API), `app/services/*` (Prometheus/Loki, Kubernetes, GitHub, Terraform, alerting, costs), `app/models.py` (SQLAlchemy), `alembic/` (migrations), `tests/`.

### Security
* JWT bearer auth, bcrypt password hashing, password strength rules, and login rate limiting (10/min/IP) on top of the global API rate limit (Redis-backed).
* **RBAC** per workspace (super_admin, devops, developer, viewer) with a permission matrix (`app/deps.py`). **Workspace isolation**: every object lookup is scoped to the caller's workspace.
* Secrets (GitHub token, alert ingestion token) are **Fernet-encrypted at rest**. The API never returns them, and the audit log redacts them.
* GitHub webhooks are verified with HMAC-SHA256 (`X-Hub-Signature-256`, constant-time compare) before parsing. Alertmanager pushes need a per-workspace bearer token.
* Four-eyes approvals for production deployments and Terraform plans. Typed confirmations for scale and restart, and scale-to-zero is reserved for super admins.
* Kubernetes: read-only cluster role plus patch on `deployments`/`deployments/scale` in `demo` only, with no secrets, exec or delete. `KUBE_ALLOWED_NAMESPACES` adds a server-side boundary.
* AWS: never stores keys. It uses the standard credential chain (`AWS_PROFILE`, SSO, instance role) and is off unless `AWS_ENABLED=true`.
* Pydantic validation on every input (names, refs, PromQL length, Terraform variables whitelisted from `variables.tf` and character-checked), security headers, non-root containers.
* Audit log of logins, deployments, approvals, Kubernetes operations, Terraform actions, secret changes and team changes (Settings → Audit log).

---

## 6. Tests

```bash
cd backend && pip install -r requirements.txt && pytest -q      # 38 tests, SQLite, no external services
```

They cover authentication, role permissions, workspace isolation, resource registration, the deployment workflow (dispatch → GitHub status, approval and four-eyes, rejection, diagnosis, rollback), GitHub webhook signature verification, Kubernetes pods/health/scale/restart/namespace boundaries, monitoring ingestion, alert creation and resolution, Alertmanager ingestion, the full incident lifecycle and report, Loki queries, cost estimates and labelled synthetic data, and the Terraform plan/approve/apply workflow including tamper detection. External APIs (GitHub, Prometheus, Loki, the K8s API and the terraform binary) are replaced with programmable fakes.

CI (`.github/workflows/ci.yml`) also runs the tests and `alembic check` on PostgreSQL, builds the frontend, runs `terraform fmt`/`validate` on every template, and builds all images.

---

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| `required variable ALERT_INGEST_TOKEN is missing` | You haven't created `.env`: `cp .env.example .env`. |
| cAdvisor shows no containers on Mac | Restart Docker Desktop. Under Settings → Advanced, enable *Allow the default Docker socket to be used*. |
| Kubernetes page says "not configured" | Run `./scripts/kind-up.sh` and start with `-f docker-compose.kind.yml`. |
| `metrics-server not available` | Wait about 60 s after `kind-up.sh`. metrics-server needs a minute to collect. |
| Deployment stuck in `dispatched` | Check that the workflow file exists on the default branch, the PAT scopes are right, and a runner is available (`DEPLOY_TARGET=kind` needs your self-hosted runner online). |
| Terraform "binary not found" when running natively | `brew install terraform`. |
