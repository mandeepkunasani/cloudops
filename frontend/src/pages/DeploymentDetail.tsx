import { useState } from "react";
import { useParams } from "react-router-dom";
import { RefreshCw, RotateCcw, Check, X, Stethoscope, ExternalLink } from "lucide-react";
import { api, fmtDate } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { useAuth } from "../lib/auth";
import { Badge, Button, Card, ErrorBox, Notice, PageHeader, Pre, Tabs } from "../components/ui";
import type { Deployment } from "../types";

type Logs = { timeline: { at: string; source: string; message: string }[]; jobs: { id: number; name: string; status: string; conclusion: string | null; steps: { name: string; conclusion: string | null; status: string }[]; log: string }[] };

export default function DeploymentDetail() {
  const { id } = useParams();
  const { can } = useAuth();
  const d = useAsync(() => api<Deployment>(`/api/deployments/${id}`), [id], 8000);
  const [tab, setTab] = useState("timeline");
  const [logs, setLogs] = useState<Logs | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [comment, setComment] = useState("");
  const act = async (path: string, body?: unknown) => {
    setErr(null);
    try {
      const r = await api<Deployment>(`/api/deployments/${id}/${path}`, { method: "POST", body: body ?? {} });
      if (path === "rollback") window.location.href = `/deployments/${r.id}`; else d.reload();
    } catch (e) { setErr(e); }
  };
  const loadLogs = async () => {
    setErr(null);
    try { setLogs(await api<Logs>(`/api/deployments/${id}/logs`)); } catch (e) { setErr(e); }
  };
  const x = d.data;
  if (!x) return <ErrorBox error={d.error} />;
  return (
    <>
      <PageHeader title={`Deployment #${x.id}: ${x.application} → ${x.environment}`}
        subtitle={<>version <span className="font-mono">{x.version}</span> {x.commit_sha && <>· commit <span className="font-mono">{x.commit_sha.slice(0, 10)}</span></>}</>}
        actions={<>
          <Badge>{x.status}</Badge>
          {x.github_run_url && <a href={x.github_run_url} target="_blank" rel="noreferrer"><Button variant="secondary"><ExternalLink size={14} /> GitHub run</Button></a>}
          <Button variant="secondary" onClick={() => act("sync")}><RefreshCw size={14} /> Sync from GitHub</Button>
          {can("devops", "developer") && ["success", "failure"].includes(x.status) && <Button variant="secondary" onClick={() => act("rollback")}><RotateCcw size={14} /> Roll back</Button>}
        </>} />
      <ErrorBox error={err} />
      {x.status === "pending_approval" && (
        <Notice tone="warn">
          This deployment targets an environment that requires approval.
          {can("devops") && <div className="mt-2 flex items-center gap-2">
            <input className="input max-w-md" placeholder="Approval comment" value={comment} onChange={(e) => setComment(e.target.value)} />
            <Button onClick={() => act("approve", { comment })}><Check size={14} /> Approve & dispatch</Button>
            <Button variant="danger" onClick={() => act("reject", { comment })}><X size={14} /> Reject</Button>
          </div>}
        </Notice>
      )}
      {["dispatched", "queued", "in_progress"].includes(x.status) && <Notice>Waiting for GitHub Actions to report. This page refreshes automatically; the backend also syncs in-flight runs every 30s.</Notice>}
      <div className="mb-6 grid grid-cols-2 gap-4 text-sm md:grid-cols-4">
        <Card><div className="label">Requested</div>{fmtDate(x.created_at)}</Card>
        <Card><div className="label">Approved</div>{fmtDate(x.approved_at)}</Card>
        <Card><div className="label">Started</div>{fmtDate(x.started_at)}</Card>
        <Card><div className="label">Finished</div>{fmtDate(x.finished_at)}</Card>
      </div>
      {x.status === "failure" && (
        <Card title={<span className="flex items-center gap-2"><Stethoscope size={16} /> Failure diagnosis</span>} actions={<Button small variant="secondary" onClick={() => act("diagnose")}>Re-run diagnosis</Button>} className="mb-6">
          {x.diagnosis?.summary ? <>
            <p className="mb-3 font-medium text-rose-200">{x.diagnosis.summary}</p>
            {x.diagnosis.failed_steps?.map((s, i) => <div key={i} className="text-sm">Failed step: <span className="font-mono">{s.job} › {s.step}</span></div>)}
            {x.diagnosis.findings?.map((f, i) => (
              <div key={i} className="mt-3"><Badge tone="bad">{f.category}</Badge> <span className="text-sm">{f.advice}</span><Pre className="mt-1">{f.evidence.join("\n")}</Pre></div>
            ))}
          </> : <p className="text-sm text-slate-400">No diagnosis yet. Click re-run to analyse the failed job logs.</p>}
        </Card>
      )}
      <Card>
        <Tabs tabs={["timeline", "github logs"]} value={tab} onChange={(t) => { setTab(t); if (t === "github logs" && !logs) loadLogs(); }} />
        {tab === "timeline" && (
          <ol className="space-y-3">
            {x.events?.map((e) => (
              <li key={e.id} className="flex gap-3 text-sm">
                <span className="w-44 shrink-0 text-xs text-slate-500">{fmtDate(e.created_at)}</span>
                <Badge tone={e.source === "github" ? "info" : e.source === "user" ? "purple" : "muted"}>{e.source}</Badge>
                <span>{e.message}</span>
              </li>
            ))}
          </ol>
        )}
        {tab === "github logs" && (
          !logs ? <p className="text-sm text-slate-500">Loading…</p> : logs.jobs.length === 0 ? <p className="text-sm text-slate-500">No GitHub run linked yet.</p> :
            logs.jobs.map((j) => (
              <div key={j.id} className="mb-4">
                <div className="mb-2 flex items-center gap-2 font-medium">{j.name} <Badge>{j.conclusion ?? j.status}</Badge></div>
                <div className="mb-2 flex flex-wrap gap-1">{j.steps.map((s) => <Badge key={s.name} tone={s.conclusion === "failure" ? "bad" : s.conclusion === "success" ? "good" : "muted"}>{s.name}</Badge>)}</div>
                <Pre>{j.log || "(log available after the job completes)"}</Pre>
              </div>
            ))
        )}
      </Card>
    </>
  );
}
