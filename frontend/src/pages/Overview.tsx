import { Link } from "react-router-dom";
import { api, num, timeAgo } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { Badge, Card, ErrorBox, PageHeader, SourceStamp, Stat, Table } from "../components/ui";
import type { Stamped } from "../types";

type Dash = {
  applications: number; pending_approvals: number; open_incidents: number; firing_alerts: number;
  deployments: Record<string, number>; resources_by_health: Record<string, number>;
  recent_deployments: { id: number; application: string; version: string; status: string; created_at: string }[];
};
type Metric = { value: number | null; error?: string };

export default function Overview() {
  const dash = useAsync(() => api<Dash>("/api/dashboard"), [], 15000);
  const mon = useAsync(() => api<Stamped<Record<string, Metric>>>("/api/monitoring/overview"), [], 15000);
  const d = dash.data;
  const m = mon.data?.data;
  const v = (k: string) => m?.[k]?.value ?? null;
  const tone = (x: number | null, warn: number, bad: number) => (x === null ? "default" : x >= bad ? "bad" : x >= warn ? "warn" : "good");

  return (
    <>
      <PageHeader title="Overview" subtitle="Live state of applications, infrastructure and operations in this workspace." />
      <ErrorBox error={dash.error} />
      <div className="mb-6 grid grid-cols-2 gap-4 md:grid-cols-4">
        <Stat label="Applications" value={d?.applications ?? "—"} />
        <Stat label="Pending approvals" value={d?.pending_approvals ?? "—"} tone={d?.pending_approvals ? "warn" : "default"} />
        <Stat label="Open incidents" value={d?.open_incidents ?? "—"} tone={d?.open_incidents ? "bad" : "good"} />
        <Stat label="Firing alerts" value={d?.firing_alerts ?? "—"} tone={d?.firing_alerts ? "bad" : "good"} />
      </div>
      <Card title="Platform signals" actions={<SourceStamp source={mon.data?.source} at={mon.data?.fetched_at} />} className="mb-6">
        <ErrorBox error={mon.error} />
        <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
          <Stat label="Host CPU" value={`${num(v("cpu_percent"))}%`} tone={tone(v("cpu_percent"), 70, 85)} />
          <Stat label="Host memory" value={`${num(v("memory_percent"))}%`} tone={tone(v("memory_percent"), 80, 90)} />
          <Stat label="Request rate" value={`${num(v("request_rate"), 2)} rps`} />
          <Stat label="5xx error rate" value={`${num(v("error_rate_percent"), 2)}%`} tone={tone(v("error_rate_percent"), 1, 5)} />
          <Stat label="p95 latency" value={`${num(v("latency_p95_ms"), 0)} ms`} tone={tone(v("latency_p95_ms"), 300, 500)} />
          <Stat label="Containers running" value={num(v("containers_running"), 0)} />
          <Stat label="Target availability" value={`${num(v("availability_percent"))}%`} tone={v("availability_percent") === null ? "default" : (v("availability_percent") ?? 0) < 100 ? "warn" : "good"} />
          <Stat label="K8s workloads ready" value={`${num(v("k8s_workload_ready_percent"))}%`} hint="needs kube-state-metrics" />
        </div>
        <p className="mt-3 text-xs text-slate-500">"—" means Prometheus returned no series for that signal.</p>
      </Card>
      <div className="grid gap-6 md:grid-cols-2">
        <Card title="Recent deployments" actions={<Link className="text-xs text-sky-400" to="/deployments">All →</Link>}>
          <Table rows={d?.recent_deployments} empty="No deployments yet." cols={[
            { key: "id", label: "#", render: (r) => <Link className="text-sky-400" to={`/deployments/${r.id}`}>#{r.id}</Link> },
            { key: "application", label: "App" },
            { key: "version", label: "Version", render: (r) => <span className="font-mono">{r.version}</span> },
            { key: "status", label: "Status", render: (r) => <Badge>{r.status}</Badge> },
            { key: "created_at", label: "When", render: (r) => timeAgo(r.created_at) },
          ]} />
        </Card>
        <Card title="Inventory health" actions={<Link className="text-xs text-sky-400" to="/inventory">Inventory →</Link>}>
          {d && Object.keys(d.resources_by_health).length === 0 && <p className="text-sm text-slate-500">No resources synced yet. Open Infrastructure and sync Docker or Kubernetes.</p>}
          <div className="flex flex-wrap gap-3">
            {d && Object.entries(d.resources_by_health).map(([h, n]) => <div key={h} className="flex items-center gap-2"><Badge>{h}</Badge><span className="text-lg font-semibold">{n}</span></div>)}
          </div>
        </Card>
      </div>
    </>
  );
}
