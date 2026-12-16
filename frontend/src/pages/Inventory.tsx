import { useState } from "react";
import { RefreshCw, Plus } from "lucide-react";
import { api, fmtDate, timeAgo } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { useAuth } from "../lib/auth";
import { Badge, Button, Card, ErrorBox, Field, Modal, Notice, PageHeader, Pre, Table, useForm } from "../components/ui";

type Res = { id: number | string; kind: string; name: string; provider: string; external_id: string; status: string; health: string; project: string; environment: string; meta: Record<string, unknown>; last_updated: string };
const KINDS = ["", "application", "container", "cluster", "namespace", "node", "pod", "deployment", "service", "database", "storage", "cloud"];

export default function Inventory() {
  const { can } = useAuth();
  const [kind, setKind] = useState("");
  const [q, setQ] = useState("");
  const list = useAsync(() => api<Res[]>(`/api/inventory?${new URLSearchParams({ ...(kind && { kind }), ...(q && { q }) })}`), [kind, q]);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState("");
  const [open, setOpen] = useState(false);
  const [detail, setDetail] = useState<Res | null>(null);
  const f = useForm({ kind: "database", name: "", external_id: "", project: "default", environment: "", health: "unknown" });

  const sync = async (src: string) => {
    setBusy(src); setErr(null); setMsg(null);
    try {
      const r = await api<{ synced: number; marked_missing: number }>(`/api/inventory/sync/${src}`, { method: "POST" });
      setMsg(`${src}: ${r.synced} resources synced, ${r.marked_missing} marked not found.`);
      list.reload();
    } catch (e) { setErr(e); } finally { setBusy(""); }
  };
  const register = async () => {
    try { await api("/api/inventory", { body: f.values }); setOpen(false); list.reload(); } catch (e) { setErr(e); }
  };

  return (
    <>
      <PageHeader title="Infrastructure inventory" subtitle="Discovered from Kubernetes, Docker (cAdvisor via Prometheus) and AWS when configured, plus manually registered resources."
        actions={can("devops") && <>
          <Button variant="secondary" onClick={() => sync("docker")} disabled={!!busy}><RefreshCw size={14} className={busy === "docker" ? "animate-spin" : ""} /> Sync Docker</Button>
          <Button variant="secondary" onClick={() => sync("kubernetes")} disabled={!!busy}><RefreshCw size={14} className={busy === "kubernetes" ? "animate-spin" : ""} /> Sync Kubernetes</Button>
          <Button variant="secondary" onClick={() => sync("aws")} disabled={!!busy}><RefreshCw size={14} className={busy === "aws" ? "animate-spin" : ""} /> Sync AWS</Button>
          <Button onClick={() => setOpen(true)}><Plus size={14} /> Register</Button>
        </>} />
      <ErrorBox error={err || list.error} />
      {msg && <Notice>{msg}</Notice>}
      <Card>
        <div className="mb-3 flex gap-2">
          <select className="input max-w-48" value={kind} onChange={(e) => setKind(e.target.value)}>{KINDS.map((k) => <option key={k} value={k}>{k || "all kinds"}</option>)}</select>
          <input className="input max-w-64" placeholder="Search name…" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <Table rows={list.data} onRow={setDetail} empty="No resources. Sync a source or register one." cols={[
          { key: "kind", label: "Kind", render: (r) => <Badge tone="info">{r.kind}</Badge> },
          { key: "name", label: "Name", render: (r) => <span className="font-medium text-slate-100">{r.name}</span> },
          { key: "provider", label: "Provider" },
          { key: "environment", label: "Namespace / env" },
          { key: "status", label: "Status" },
          { key: "health", label: "Health", render: (r) => <Badge>{r.health}</Badge> },
          { key: "last_updated", label: "Last updated", render: (r) => <span title={fmtDate(r.last_updated)}>{timeAgo(r.last_updated)}</span> },
        ]} />
      </Card>
      <Modal open={open} title="Register resource" onClose={() => setOpen(false)}>
        <Field label="Kind"><select className="input" {...f.bind("kind")}>{["database", "storage", "cloud", "service", "application"].map((k) => <option key={k}>{k}</option>)}</select></Field>
        <Field label="Name"><input className="input" {...f.bind("name")} /></Field>
        <Field label="Identifier" hint="Endpoint, host:port or ARN"><input className="input" {...f.bind("external_id")} /></Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Project"><input className="input" {...f.bind("project")} /></Field>
          <Field label="Environment"><input className="input" {...f.bind("environment")} /></Field>
        </div>
        <Field label="Health"><select className="input" {...f.bind("health")}>{["unknown", "healthy", "degraded", "unhealthy"].map((k) => <option key={k}>{k}</option>)}</select></Field>
        <Button onClick={register}>Register</Button>
      </Modal>
      <Modal open={!!detail} title={detail ? `${detail.kind}: ${detail.name}` : ""} onClose={() => setDetail(null)} wide>
        {detail && <>
          <p className="mb-2 text-sm text-slate-400">{detail.external_id} · last updated {fmtDate(detail.last_updated)}</p>
          <Pre>{JSON.stringify(detail.meta, null, 2)}</Pre>
          {can("devops") && typeof detail.id === "number" && detail.provider === "manual" && (
            <div className="mt-3"><Button variant="danger" small onClick={async () => { await api(`/api/inventory/${detail.id}`, { method: "DELETE" }); setDetail(null); list.reload(); }}>Remove</Button></div>
          )}
        </>}
      </Modal>
    </>
  );
}
