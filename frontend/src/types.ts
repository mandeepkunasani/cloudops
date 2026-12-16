export type Env = { id: number; name: string; requires_approval: boolean; k8s_namespace: string; current_version: string; variables: Record<string, string> };
export type App = {
  id: number; name: string; description: string; repo_full_name: string; default_branch: string; workflow_file: string;
  k8s_namespace: string; k8s_deployment: string; prometheus_job: string; project: string; owner_team: string; current_version: string;
  environments: Env[]; last_deployment: { id: number; status: string; version: string; created_at: string } | null; created_at: string;
};
export type Deployment = {
  id: number; application: string; application_id: number; environment: string; environment_id: number; version: string; commit_sha: string;
  status: string; conclusion: string; is_rollback: boolean; rollback_of_id: number | null; github_run_id: number | null; github_run_url: string;
  requested_by: number | null; approved_by: number | null; approved_at: string | null; started_at: string | null; finished_at: string | null;
  created_at: string; notes: string; duration_seconds: number | null;
  diagnosis: { summary?: string; failed_steps?: { job: string; step: string }[]; findings?: { category: string; advice: string; evidence: string[] }[]; error_lines?: string[] };
  events?: { id: number; source: string; kind: string; message: string; created_at: string }[];
};
export type Stamped<T> = { source: string; fetched_at: string; data: T };
