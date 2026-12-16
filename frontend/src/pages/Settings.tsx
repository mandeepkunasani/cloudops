import { useState } from "react";
import { KeyRound, RefreshCw } from "lucide-react";
import { api, fmtDate } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { useAuth } from "../lib/auth";
import { Badge, Button, Card, ErrorBox, Notice, PageHeader, Pre, Table } from "../components/ui";

type S = { workspace: { id: number; name: string; slug: string }; role: string; integrations: Record<string, string | boolean | null>; secrets: { name: string }[]; environment: string };
type Audit = { id: number; action: string; user: string | null; target: string; detail: Record<string, unknown>; ip: string; at: string };

export default function SettingsPage() {
  const { can } = useAuth();
  const s = useAsync(() => api<S>("/api/settings"), []);
  const audit = useAsync(() => (can("devops") ? api<Audit[]>("/api/audit") : Promise.resolve(null)), []);
  const [token, setToken] = useState("");
  const [shown, setShown] = useState<string | null>(null);
  const [check, setCheck] = useState<unknown>(null);
  const [err, setErr] = useState<unknown>(null);
  const act = async (fn: () => Promise<unknown>) => { setErr(null); try { await fn(); s.reload(); audit.reload(); } catch (e) { setErr(e); } };
  const i = s.data?.integrations;
  return (
    <>
      <PageHeader title="Platform settings" subtitle={s.data ? `Workspace ${s.data.workspace.name} (${s.data.workspace.slug}) · ${s.data.environment}` : ""} />
      <ErrorBox error={err || s.error} />
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Integrations">
          {i && <table className="w-full text-sm"><tbody>
            {Object.entries(i).map(([k, v]) => <tr key={k} className="border-b border-slate-800/60"><td className="py-1.5 font-mono text-xs text-slate-400">{k}</td>
              <td className="py-1.5 text-right">{typeof v === "boolean" ? <Badge tone={v ? "good" : "muted"}>{v ? "configured" : "not configured"}</Badge> : <span className="font-mono text-xs">{v ?? "—"}</span>}</td></tr>)}
          </tbody></table>}
          <p className="mt-3 text-xs text-slate-500">Server-level integrations are configured through environment variables (.env). Secrets are encrypted at rest and never returned by the API.</p>
        </Card>
        {can("devops") && <Card title="Secrets">
          <div className="mb-2 text-sm font-medium">GitHub token</div>
          <p className="mb-2 text-xs text-slate-400">Fine-grained PAT with <b>Actions: read & write</b> and <b>Contents: read</b> on the application repositories.</p>
          <div className="flex gap-2">
            <input className="input font-mono" type="password" placeholder={i?.github_token_stored ? "•••••••• (stored)" : "github_pat_…"} value={token} onChange={(e) => setToken(e.target.value)} />
            <Button onClick={() => act(async () => { await api("/api/settings/secrets/github_token", { method: "PUT", body: { value: token } }); setToken(""); })} disabled={token.length < 8}><KeyRound size={14} /> Save</Button>
          </div>
          <div className="mt-2 flex gap-2">
            <Button small variant="secondary" onClick={async () => { try { setCheck(await api("/api/settings/github/check")); } catch (e) { setErr(e); } }}>Test token</Button>
            {Boolean(i?.github_token_stored) && <Button small variant="ghost" onClick={() => act(() => api("/api/settings/secrets/github_token", { method: "DELETE" }))}>Delete</Button>}
          </div>
          {check !== null && <Pre className="mt-2">{JSON.stringify(check, null, 2)}</Pre>}
          <div className="mb-2 mt-6 text-sm font-medium">Alertmanager ingestion token</div>
          <Button small variant="secondary" onClick={() => act(async () => setShown((await api<{ token: string }>("/api/settings/secrets/alert_ingest_token/rotate", { method: "POST" })).token))}><RefreshCw size={12} /> Rotate</Button>
          {shown && <Notice tone="warn">New token (shown once): <span className="break-all font-mono">{shown}</span><br />Update ALERT_INGEST_TOKEN in .env and restart alertmanager.</Notice>}
        </Card>}
      </div>
      {can("devops") && <Card title="Audit log" className="mt-6">
        <Table rows={audit.data} cols={[
          { key: "at", label: "When", render: (a) => fmtDate(a.at) }, { key: "user", label: "User", render: (a) => a.user ?? "system" },
          { key: "action", label: "Action", render: (a) => <span className="font-mono text-xs">{a.action}</span> }, { key: "target", label: "Target" },
          { key: "detail", label: "Detail", render: (a) => <span className="font-mono text-xs text-slate-400">{Object.keys(a.detail).length ? JSON.stringify(a.detail) : ""}</span> }, { key: "ip", label: "IP" },
        ]} />
      </Card>}
    </>
  );
}
