import { useState } from "react";
import { api, fmtDate, timeAgo } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { useAuth } from "../lib/auth";
import { Badge, Button, Card, ConfirmText, ErrorBox, Field, Modal, PageHeader, Stat, Table, Tabs } from "../components/ui";

type Overview = { server_version: string; nodes: number; nodes_ready: number; namespaces: number; pods: number; pods_running: number; pods_unhealthy: number; total_restarts: number; fetched_at: string };
type Pod = { namespace: string; name: string; phase: string; node: string; ready: string; restarts: number; waiting_reasons: string[]; health: string; created: string };
type Dep = { namespace: string; name: string; replicas: number; ready_replicas: number; images: string[]; health: string };
type Svc = { namespace: string; name: string; type: string; cluster_ip: string; ports: { port: number; target: string; protocol: string }[]; dns: string };
type Ev = { namespace: string; type: string; reason: string; message: string; object: string; count: number; last_seen: string };
type Node = { name: string; ready: boolean; pressure: string[]; kubelet: string; capacity: { cpu: string; memory: string } };
type Metrics = { available: boolean; reason?: string; pods: { namespace: string; name: string; cpu_cores: number; memory_mb: number }[] };

export default function Kubernetes() {
  const { can } = useAuth();
  const [ns, setNs] = useState("");
  const [tab, setTab] = useState("workloads");
  const q = ns ? `?namespace=${ns}` : "";
  const ov = useAsync(() => api<Overview>("/api/kubernetes/overview"), [], 20000);
  const nss = useAsync(() => api<{ name: string }[]>("/api/kubernetes/namespaces"), []);
  const pods = useAsync(() => api<Pod[]>(`/api/kubernetes/pods${q}`), [ns], 15000);
  const deps = useAsync(() => api<Dep[]>(`/api/kubernetes/deployments${q}`), [ns], 15000);
  const svcs = useAsync(() => (tab === "services" ? api<Svc[]>(`/api/kubernetes/services${q}`) : Promise.resolve(null)), [ns, tab]);
  const evs = useAsync(() => (tab === "events" ? api<Ev[]>(`/api/kubernetes/events${q}`) : Promise.resolve(null)), [ns, tab]);
  const nodes = useAsync(() => (tab === "nodes" ? api<Node[]>("/api/kubernetes/nodes") : Promise.resolve(null)), [tab]);
  const metrics = useAsync(() => (tab === "resources" ? api<Metrics>(`/api/kubernetes/metrics${q}`) : Promise.resolve(null)), [ns, tab]);
  const [op, setOp] = useState<{ kind: "scale" | "restart"; d: Dep } | null>(null);
  const [replicas, setReplicas] = useState(1);
  const [confirm, setConfirm] = useState("");
  const [err, setErr] = useState<unknown>(null);

  const run = async () => {
    if (!op) return;
    setErr(null);
    try {
      if (op.kind === "scale") await api("/api/kubernetes/scale", { body: { namespace: op.d.namespace, name: op.d.name, replicas, confirm } });
      else await api("/api/kubernetes/restart", { body: { namespace: op.d.namespace, name: op.d.name, confirm } });
      setOp(null); deps.reload(); pods.reload();
    } catch (e) { setErr(e); }
  };
  const o = ov.data;
  return (
    <>
      <PageHeader title="Kubernetes explorer" subtitle={o ? `Cluster ${o.server_version} · live from the Kubernetes API · ${timeAgo(o.fetched_at)}` : "Live view of the explicitly configured cluster."}
        actions={<select className="input w-48" value={ns} onChange={(e) => setNs(e.target.value)}><option value="">all namespaces</option>{nss.data?.map((n) => <option key={n.name}>{n.name}</option>)}</select>} />
      <ErrorBox error={ov.error} />
      {o && <div className="mb-6 grid grid-cols-2 gap-4 md:grid-cols-5">
        <Stat label="Nodes ready" value={`${o.nodes_ready}/${o.nodes}`} tone={o.nodes_ready === o.nodes ? "good" : "warn"} />
        <Stat label="Namespaces" value={o.namespaces} />
        <Stat label="Pods running" value={`${o.pods_running}/${o.pods}`} />
        <Stat label="Unhealthy pods" value={o.pods_unhealthy} tone={o.pods_unhealthy ? "bad" : "good"} />
        <Stat label="Container restarts" value={o.total_restarts} tone={o.total_restarts > 10 ? "warn" : "default"} />
      </div>}
      <Card>
        <Tabs tabs={["workloads", "pods", "services", "events", "resources", "nodes"]} value={tab} onChange={setTab} />
        {tab === "workloads" && <><ErrorBox error={deps.error} /><Table rows={deps.data} cols={[
          { key: "namespace", label: "Namespace" }, { key: "name", label: "Deployment", render: (d) => <span className="font-medium">{d.name}</span> },
          { key: "replicas", label: "Ready", render: (d) => `${d.ready_replicas}/${d.replicas}` },
          { key: "health", label: "Health", render: (d) => <Badge>{d.health}</Badge> },
          { key: "images", label: "Images", render: (d) => <span className="font-mono text-xs">{d.images.join(", ")}</span> },
          { key: "ops", label: "", render: (d) => can("devops") && <div className="flex gap-1">
            <Button small variant="secondary" onClick={() => { setOp({ kind: "scale", d }); setReplicas(d.replicas); setConfirm(""); }}>Scale</Button>
            <Button small variant="secondary" onClick={() => { setOp({ kind: "restart", d }); setConfirm(""); }}>Restart</Button></div> },
        ]} /></>}
        {tab === "pods" && <><ErrorBox error={pods.error} /><Table rows={pods.data} cols={[
          { key: "namespace", label: "Namespace" }, { key: "name", label: "Pod", render: (p) => <span className="font-mono text-xs">{p.name}</span> },
          { key: "phase", label: "Phase" }, { key: "ready", label: "Ready" },
          { key: "restarts", label: "Restarts", render: (p) => <span className={p.restarts > 5 ? "text-amber-400" : ""}>{p.restarts}</span> },
          { key: "health", label: "Health", render: (p) => <span className="flex gap-1"><Badge>{p.health}</Badge>{p.waiting_reasons.map((w) => <Badge key={w} tone="bad">{w}</Badge>)}</span> },
          { key: "node", label: "Node" },
        ]} /></>}
        {tab === "services" && <><ErrorBox error={svcs.error} /><Table rows={svcs.data} cols={[
          { key: "namespace", label: "Namespace" }, { key: "name", label: "Service" }, { key: "type", label: "Type" },
          { key: "cluster_ip", label: "Cluster IP", render: (s) => <span className="font-mono text-xs">{s.cluster_ip}</span> },
          { key: "ports", label: "Ports", render: (s) => s.ports.map((p) => `${p.port}→${p.target}/${p.protocol}`).join(", ") },
          { key: "dns", label: "DNS", render: (s) => <span className="font-mono text-xs">{s.dns}</span> },
        ]} /></>}
        {tab === "events" && <><ErrorBox error={evs.error} /><Table rows={evs.data} cols={[
          { key: "last_seen", label: "Last seen", render: (e) => <span title={fmtDate(e.last_seen)}>{timeAgo(e.last_seen)}</span> },
          { key: "type", label: "Type", render: (e) => <Badge tone={e.type === "Warning" ? "warn" : "muted"}>{e.type}</Badge> },
          { key: "reason", label: "Reason" }, { key: "object", label: "Object", render: (e) => <span className="font-mono text-xs">{e.object}</span> },
          { key: "message", label: "Message", className: "max-w-md" }, { key: "count", label: "×" },
        ]} /></>}
        {tab === "resources" && <><ErrorBox error={metrics.error} />{metrics.data && !metrics.data.available && <p className="text-sm text-amber-300">{metrics.data.reason}. Install metrics-server (scripts/kind-up.sh does this).</p>}
          <Table rows={metrics.data?.pods} cols={[
            { key: "namespace", label: "Namespace" }, { key: "name", label: "Pod" },
            { key: "cpu_cores", label: "CPU (cores)", render: (p) => p.cpu_cores.toFixed(3) }, { key: "memory_mb", label: "Memory (MiB)" },
          ]} /></>}
        {tab === "nodes" && <><ErrorBox error={nodes.error} /><Table rows={nodes.data} cols={[
          { key: "name", label: "Node" }, { key: "ready", label: "Ready", render: (n) => <Badge>{n.ready ? "ready" : "unhealthy"}</Badge> },
          { key: "pressure", label: "Pressure", render: (n) => n.pressure.join(", ") || "none" }, { key: "kubelet", label: "Kubelet" },
          { key: "cap", label: "Capacity", render: (n) => `${n.capacity.cpu} CPU / ${n.capacity.memory}` },
        ]} /></>}
      </Card>
      <Modal open={!!op} title={op ? `${op.kind === "scale" ? "Scale" : "Rolling restart"} ${op.d.namespace}/${op.d.name}` : ""} onClose={() => setOp(null)}>
        <ErrorBox error={err} />
        {op?.kind === "scale" && <Field label="Replicas" hint="0 is reserved for super admins"><input type="number" min={0} max={50} className="input" value={replicas} onChange={(e) => setReplicas(Number(e.target.value))} /></Field>}
        {op?.kind === "restart" && <p className="mb-3 text-sm text-slate-300">Pods are replaced gradually using the deployment's rolling-update strategy (equivalent to <span className="font-mono">kubectl rollout restart</span>).</p>}
        {op && <ConfirmText expected={op.d.name} value={confirm} onChange={setConfirm} />}
        <Button variant="danger" disabled={!op || confirm !== op.d.name} onClick={run}>Confirm</Button>
      </Modal>
    </>
  );
}
