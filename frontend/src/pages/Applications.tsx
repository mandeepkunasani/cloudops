import { useState } from "react";
import { Link } from "react-router-dom";
import { Plus, GitBranch, Rocket } from "lucide-react";
import { api, timeAgo } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { useAuth } from "../lib/auth";
import { Badge, Button, Card, ErrorBox, Field, Modal, PageHeader, Table, useForm } from "../components/ui";
import type { App } from "../types";

type GhInfo = { repo: { full_name: string; html_url: string; default_branch: string }; runs: { id: number; title: string; status: string; conclusion: string | null; branch: string; sha: string; url: string; created_at: string }[] };

export default function Applications() {
  const { can } = useAuth();
  const apps = useAsync(() => api<App[]>("/api/applications"), []);
  const [open, setOpen] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [sel, setSel] = useState<App | null>(null);
  const [gh, setGh] = useState<GhInfo | null>(null);
  const [ghErr, setGhErr] = useState<unknown>(null);
  const [deployEnv, setDeployEnv] = useState<number | null>(null);
  const [version, setVersion] = useState("main");
  const f = useForm({ name: "", description: "", repo_full_name: "", default_branch: "main", workflow_file: "deploy.yml", k8s_namespace: "", k8s_deployment: "", prometheus_job: "", project: "default", owner_team: "" });

  const create = async () => {
    setErr(null);
    try { await api("/api/applications", { body: f.values }); setOpen(false); apps.reload(); } catch (e) { setErr(e); }
  };
  const openApp = async (a: App) => {
    setSel(a); setGh(null); setGhErr(null); setDeployEnv(a.environments[0]?.id ?? null);
    if (a.repo_full_name) {
      try { setGh(await api<GhInfo>(`/api/applications/${a.id}/github`)); } catch (e) { setGhErr(e); }
    }
  };
  const deploy = async () => {
    if (!sel || !deployEnv) return;
    setErr(null);
    try {
      const d = await api<{ id: number }>("/api/deployments", { body: { application_id: sel.id, environment_id: deployEnv, version } });
      window.location.href = `/deployments/${d.id}`;
    } catch (e) { setErr(e); }
  };
  const toggleApproval = async (envId: number, name: string, requires: boolean, ns: string) => {
    if (!sel) return;
    await api(`/api/applications/${sel.id}/environments/${envId}`, { method: "PATCH", body: { name, requires_approval: requires, k8s_namespace: ns, variables: {} } });
    const fresh = await api<App>(`/api/applications/${sel.id}`);
    setSel(fresh); apps.reload();
  };

  return (
    <>
      <PageHeader title="Applications" subtitle="Registered services, their GitHub repositories, environments and versions."
        actions={can("devops") && <Button onClick={() => setOpen(true)}><Plus size={14} /> Register application</Button>} />
      <ErrorBox error={apps.error} />
      <Card>
        <Table rows={apps.data} onRow={openApp} empty="No applications registered." cols={[
          { key: "name", label: "Name", render: (a) => <span className="font-medium text-white">{a.name}</span> },
          { key: "repo", label: "Repository", render: (a) => a.repo_full_name ? <span className="font-mono text-xs">{a.repo_full_name}</span> : <span className="text-slate-500">not linked</span> },
          { key: "project", label: "Project" },
          { key: "envs", label: "Environments", render: (a) => <div className="flex flex-wrap gap-1">{a.environments.map((e) => <Badge key={e.id} tone="muted">{e.name}{e.current_version ? `@${e.current_version}` : ""}</Badge>)}</div> },
          { key: "last", label: "Last deployment", render: (a) => a.last_deployment ? <span className="flex items-center gap-2"><Badge>{a.last_deployment.status}</Badge>{timeAgo(a.last_deployment.created_at)}</span> : "—" },
        ]} />
      </Card>

      <Modal open={open} title="Register application" onClose={() => setOpen(false)} wide>
        <ErrorBox error={err} />
        <div className="grid grid-cols-2 gap-x-4">
          <Field label="Name" hint="lowercase, dashes"><input className="input" {...f.bind("name")} /></Field>
          <Field label="Project"><input className="input" {...f.bind("project")} /></Field>
          <Field label="GitHub repository" hint="owner/repo"><input className="input" {...f.bind("repo_full_name")} /></Field>
          <Field label="Workflow file" hint="in .github/workflows"><input className="input" {...f.bind("workflow_file")} /></Field>
          <Field label="Default branch"><input className="input" {...f.bind("default_branch")} /></Field>
          <Field label="Prometheus job"><input className="input" {...f.bind("prometheus_job")} /></Field>
          <Field label="K8s namespace"><input className="input" {...f.bind("k8s_namespace")} /></Field>
          <Field label="K8s deployment"><input className="input" {...f.bind("k8s_deployment")} /></Field>
        </div>
        <Field label="Description"><textarea className="input" rows={2} {...f.bind("description")} /></Field>
        <p className="mb-3 text-xs text-slate-500">development, staging and production environments are created; production requires approval.</p>
        <Button onClick={create}>Register</Button>
      </Modal>

      <Modal open={!!sel} title={sel?.name ?? ""} onClose={() => setSel(null)} wide>
        {sel && <>
          <ErrorBox error={err} />
          <p className="mb-4 text-sm text-slate-400">{sel.description || "No description."}</p>
          <h4 className="label">Environments</h4>
          <Table rows={sel.environments} cols={[
            { key: "name", label: "Environment" },
            { key: "current_version", label: "Running version (confirmed)", render: (e) => <span className="font-mono">{e.current_version || "—"}</span> },
            { key: "ns", label: "Namespace", render: (e) => e.k8s_namespace || "—" },
            { key: "approval", label: "Approval", render: (e) => can("devops")
              ? <label className="flex items-center gap-2 text-xs"><input type="checkbox" checked={e.requires_approval} onChange={(ev) => toggleApproval(e.id, e.name, ev.target.checked, e.k8s_namespace)} /> required</label>
              : (e.requires_approval ? "required" : "none") },
          ]} />
          {can("devops", "developer") && (
            <div className="mt-4 flex flex-wrap items-end gap-2 rounded-lg border border-slate-800 p-3">
              <div><span className="label">Environment</span>
                <select className="input" value={deployEnv ?? ""} onChange={(e) => setDeployEnv(Number(e.target.value))}>{sel.environments.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select></div>
              <div><span className="label">Git ref / tag</span><input className="input font-mono" value={version} onChange={(e) => setVersion(e.target.value)} /></div>
              <Button onClick={deploy}><Rocket size={14} /> Deploy via GitHub Actions</Button>
            </div>
          )}
          <h4 className="label mt-5 flex items-center gap-1"><GitBranch size={12} /> GitHub Actions</h4>
          {!sel.repo_full_name && <p className="text-sm text-slate-500">No repository linked.</p>}
          <ErrorBox error={ghErr} />
          {gh && <Table rows={gh.runs} cols={[
            { key: "title", label: "Run", render: (r) => <a className="text-sky-400" href={r.url} target="_blank" rel="noreferrer">{r.title}</a> },
            { key: "branch", label: "Branch" }, { key: "sha", label: "SHA", render: (r) => <span className="font-mono">{r.sha}</span> },
            { key: "status", label: "Result", render: (r) => <Badge>{r.conclusion ?? r.status}</Badge> },
            { key: "created_at", label: "When", render: (r) => timeAgo(r.created_at) },
          ]} />}
          <div className="mt-4 text-right"><Link to={`/deployments?app=${sel.id}`} className="text-sm text-sky-400">Deployment history →</Link></div>
        </>}
      </Modal>
    </>
  );
}
