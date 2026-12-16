from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "CloudOps"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://cloudops:cloudops@localhost:5432/cloudops"
    redis_url: str | None = "redis://localhost:6379/0"

    jwt_secret: str = "change-me-in-env"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60
    # Fernet key (urlsafe base64, 32 bytes) used to encrypt stored integration secrets.
    secret_encryption_key: str | None = None

    cors_origins: str = "http://localhost:5173,http://localhost:3000"
    rate_limit_per_minute: int = 300
    login_rate_limit_per_minute: int = 10

    # Observability backends (all optional; features report "not configured" when absent)
    prometheus_url: str | None = None
    loki_url: str | None = None
    grafana_url: str | None = None
    otel_exporter_otlp_endpoint: str | None = None

    # Kubernetes: must be explicitly configured. Path to a kubeconfig file + context name.
    kubeconfig_path: str | None = None
    kube_context: str | None = None
    kube_in_cluster: bool = False
    kube_allowed_namespaces: str = ""  # comma separated; empty = whatever RBAC permits

    # GitHub
    github_api_url: str = "https://api.github.com"
    github_webhook_secret: str | None = None

    # Terraform
    terraform_bin: str = "terraform"
    terraform_workdir: str = "/tmp/cloudops-terraform"
    terraform_templates_dir: str = "../terraform"

    # AWS (never hardcoded: uses the standard AWS credential chain / named profile)
    aws_enabled: bool = False
    aws_profile: str | None = None
    aws_region: str = "us-east-1"

    alert_eval_interval_seconds: int = 30
    enable_background_jobs: bool = True

    seed_admin_email: str = "admin@cloudops.local"
    seed_admin_password: str = "Admin@12345"

    @property
    def cors_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def allowed_namespaces(self) -> list[str]:
        return [n.strip() for n in self.kube_allowed_namespaces.split(",") if n.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
