import { useState } from "react";
import { Plus, Play, Trash2 } from "lucide-react";
import { api, fmtDate, num, timeAgo } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { useAuth } from "../lib/auth";
import { Badge, Button, Card, ErrorBox, Field, Modal, PageHeader, SourceStamp, Table, Tabs, useForm } from "../components/ui";
import { TimeChart, promToRows } from "../components/Charts";
import type { Stamped } from "../types";

type Series = { labels: Record<string, string>; points: [number, number][] };
const CHARTS: { metric: string; title: string; unit: string }[] = [
  { metric: "cpu_percent", title: "CPU %", unit: "%" }, { metric: "memory_percent", title: "Memory %", unit: "%" },
  { metric: "disk_percent", title: "Disk %", unit: "%" }, { metric: "net_rx_bytes", title: "Network RX (B/s)", unit: "" },
  { metric: "request_rate", title: "Request rate (rps)", unit: "" }, { metric: "error_rate_percent", title: "5xx error rate %", unit: "%" },
  { metric: "latency_p95_ms", title: "p95 latency (ms)", unit: "" }, { metric: "availability_percent", title: "Scrape target availability %", unit: "%" },
];

function MetricChart({ metric, title, unit, minutes }: { metric: string; title: string; unit: string; minutes: number }) {
  const s = useAsync(() => api<Stamped<Series[]>>(`/api/monitoring/series?metric=${metric}&minutes=${minutes}`), [metric, minutes], 30000);
  const { rows, keys } = promToRows(s.data?.data ?? []);
  return (
    <Card title={title} actions={<SourceStamp source={s.data?.source} at={s.data?.fetched_at} />}>
      {s.error ? <ErrorBox error={s.error} /> : <TimeChart data={rows} keys={keys} unit={unit} height={180} />}
    </Card>
  );
}

type Container = { name: string; cpu_cores: number; memory_mb: number; seconds_since_seen: number; health: string };
type SLO = { id: number; name: string; sli_type: string; target: number; window_days: number; job: string; sli: number | null; error_budget_remaining_percent: number | null; status: string; error: string | null };
type Rule = { id: number; name: string; rule_type: string; expr: string; comparator: string; threshold: number; severity: string; enabled: boolean; last_evaluated_at: string | null; last_value: number | null; last_error: string };
type Alert = { id: number; title: string; severity: string; status: string; source: string; value: number | null; starts_at: string; ends_at: string | null; incident_id: number | null };

export default function Monitoring() {
  const { can } = useAuth();
  const [tab, setTab] = useState("metrics");
  const [minutes, setMinutes] = useState(60);
  const containers = useAsync(() => (tab === "containers" ? api<Stamped<Container[]>>("/api/monitoring/containers") : Promise.resolve(null)), [tab], 20000);
  const slos = useAsync(() => (tab === "slos" ? api<SLO[]>("/api/slos") : Promise.resolve(null)), [tab]);
  const rules = useAsync(() => (tab === "alert rules" ? api<Rule[]>("/api/alert-rules") : Promise.resolve(null)), [tab]);
  const alerts = useAsync(() => (tab === "alerts" ? api<Alert[]>("/api/alerts") : Promise.resolve(null)), [tab], 15000);
  const targets = useAsync(() => (tab === "targets" ? api<Stamped<{ job: string; instance: string; health: string; lastScrape: string; lastError: string }[]>>("/api/monitoring/targets") : Promise.resolve(null)), [tab]);
  const [err, setErr] = useState<unknown>(null);
  const [sloOpen, setSloOpen] = useState(false);
  const [ruleOpen, setRuleOpen] = useState(false);
  const sf = useForm({ name: "", sli_type: "availability", target: "99.5", window_days: "7", job: "demo-app", latency_threshold_ms: "300" });
  const rf = useForm({ name: "", rule_type: "high_cpu", expr: "", comparator: ">", threshold: "", severity: "" });

  const createSlo = async () => {
    try { await api("/api/slos", { body: { ...sf.values, target: Number(sf.values.target), window_days: Number(sf.values.window_days), latency_threshold_ms: Number(sf.values.latency_threshold_ms) } }); setSloOpen(false); slos.reload(); } catch (e) { setErr(e); }
  };
  const createRule = async () => {
    const v = rf.values;
    try {
      await api("/api/alert-rules", { body: { name: v.name, rule_type: v.rule_type, expr: v.expr || null, comparator: v.comparator || null, threshold: v.threshold === "" ? null : Number(v.threshold), severity: v.severity || null } });
      setRuleOpen(false); rules.reload();
    } catch (e) { setErr(e); }
  };

  return (
    <>
      <PageHeader title="Monitoring" subtitle="Prometheus metrics, SLOs and alert rules. Values are queried live; nothing is cached or simulated."
        actions={tab === "metrics" && <select className="input w-36" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>{[15, 60, 360, 1440].map((m) => <option key={m} value={m}>last {m >= 60 ? `${m / 60}h` : `${m}m`}</option>)}</select>} />
      <ErrorBox error={err} />
      <Tabs tabs={["metrics", "containers", "slos", "alert rules", "alerts", "targets"]} value={tab} onChange={setTab} />
      {tab === "metrics" && <div className="grid gap-4 md:grid-cols-2">{CHARTS.map((c) => <MetricChart key={c.metric} {...c} minutes={minutes} />)}</div>}
      {tab === "containers" && <Card title="Container health (cAdvisor)" actions={<SourceStamp source={containers.data?.source} at={containers.data?.fetched_at} />}>
        <ErrorBox error={containers.error} />
        <Table rows={containers.data?.data} cols={[
          { key: "name", label: "Container" }, { key: "cpu_cores", label: "CPU cores", render: (c) => c.cpu_cores.toFixed(3) },
          { key: "memory_mb", label: "Memory MiB" }, { key: "seconds_since_seen", label: "Last seen", render: (c) => `${c.seconds_since_seen}s ago` },
          { key: "health", label: "Health", render: (c) => <Badge>{c.health}</Badge> },
        ]} /></Card>}
      {tab === "slos" && <Card title="Service level objectives" actions={can("devops") && <Button small onClick={() => setSloOpen(true)}><Plus size={12} /> SLO</Button>}>
        <ErrorBox error={slos.error} />
        <Table rows={slos.data} cols={[
          { key: "name", label: "SLO" }, { key: "sli_type", label: "SLI" }, { key: "target", label: "Target", render: (s) => `${s.target}% / ${s.window_days}d` },
          { key: "sli", label: "Current", render: (s) => s.sli === null ? <span className="text-slate-500">no data</span> : `${num(s.sli, 3)}%` },
          { key: "budget", label: "Error budget left", render: (s) => s.error_budget_remaining_percent === null ? "—" : <span className={s.error_budget_remaining_percent < 0 ? "text-rose-400" : ""}>{num(s.error_budget_remaining_percent)}%</span> },
          { key: "status", label: "Status", render: (s) => <Badge>{s.status}</Badge> },
          { key: "del", label: "", render: (s) => can("devops") && <button className="text-slate-500 hover:text-rose-400" onClick={async () => { await api(`/api/slos/${s.id}`, { method: "DELETE" }); slos.reload(); }}><Trash2 size={14} /></button> },
        ]} /></Card>}
      {tab === "alert rules" && <Card title="Alert rules (evaluated every 30s against Prometheus)" actions={can("devops") && <Button small onClick={() => setRuleOpen(true)}><Plus size={12} /> Rule</Button>}>
        <ErrorBox error={rules.error} />
        <Table rows={rules.data} cols={[
          { key: "name", label: "Rule", render: (r) => <div><div className="font-medium">{r.name}</div><div className="font-mono text-xs text-slate-500">{r.expr} {r.comparator} {r.threshold}</div></div> },
          { key: "severity", label: "Severity", render: (r) => <Badge>{r.severity}</Badge> },
          { key: "last_value", label: "Last value", render: (r) => r.last_error ? <span className="text-xs text-amber-300">{r.last_error}</span> : num(r.last_value, 2) },
          { key: "last", label: "Evaluated", render: (r) => timeAgo(r.last_evaluated_at) },
          { key: "act", label: "", render: (r) => can("devops") && <div className="flex gap-1">
            <Button small variant="secondary" onClick={async () => { try { await api(`/api/alert-rules/${r.id}/evaluate`, { method: "POST" }); rules.reload(); } catch (e) { setErr(e); } }}><Play size={12} /></Button>
            <Button small variant="ghost" onClick={async () => { await api(`/api/alert-rules/${r.id}`, { method: "DELETE" }); rules.reload(); }}><Trash2 size={12} /></Button></div> },
        ]} /></Card>}
      {tab === "alerts" && <Card title="Alerts"><ErrorBox error={alerts.error} />
        <Table rows={alerts.data} cols={[
          { key: "title", label: "Alert" }, { key: "severity", label: "Sev", render: (a) => <Badge>{a.severity}</Badge> },
          { key: "status", label: "Status", render: (a) => <Badge>{a.status}</Badge> }, { key: "source", label: "Source" },
          { key: "value", label: "Value", render: (a) => num(a.value, 2) },
          { key: "starts_at", label: "Started", render: (a) => fmtDate(a.starts_at) },
          { key: "incident", label: "Incident", render: (a) => a.incident_id ? <a className="text-sky-400" href={`/incidents/${a.incident_id}`}>#{a.incident_id}</a> : "—" },
        ]} /></Card>}
      {tab === "targets" && <Card title="Prometheus scrape targets" actions={<SourceStamp source={targets.data?.source} at={targets.data?.fetched_at} />}><ErrorBox error={targets.error} />
        <Table rows={targets.data?.data} cols={[
          { key: "job", label: "Job" }, { key: "instance", label: "Instance" }, { key: "health", label: "Health", render: (t) => <Badge>{t.health === "up" ? "healthy" : "unhealthy"}</Badge> },
          { key: "lastScrape", label: "Last scrape", render: (t) => timeAgo(t.lastScrape) }, { key: "lastError", label: "Error" },
        ]} /></Card>}

      <Modal open={sloOpen} title="New SLO" onClose={() => setSloOpen(false)}>
        <Field label="Name"><input className="input" {...sf.bind("name")} /></Field>
        <Field label="SLI type"><select className="input" {...sf.bind("sli_type")}><option>availability</option><option>latency</option></select></Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Target %"><input className="input" {...sf.bind("target")} /></Field>
          <Field label="Window (days)"><input className="input" {...sf.bind("window_days")} /></Field>
          <Field label="Prometheus job"><input className="input" {...sf.bind("job")} /></Field>
          <Field label="Latency threshold (ms)" hint="must match a histogram bucket"><input className="input" {...sf.bind("latency_threshold_ms")} /></Field>
        </div>
        <Button onClick={createSlo}>Create</Button>
      </Modal>
      <Modal open={ruleOpen} title="New alert rule" onClose={() => setRuleOpen(false)}>
        <Field label="Name"><input className="input" {...rf.bind("name")} /></Field>
        <Field label="Type" hint="Templates fill the expression, comparator, threshold and severity unless you override them">
          <select className="input" {...rf.bind("rule_type")}>{["high_cpu", "memory_pressure", "error_rate", "service_down", "high_latency", "custom"].map((t) => <option key={t}>{t}</option>)}</select></Field>
        <Field label="PromQL (optional for templates)"><textarea className="input font-mono" rows={2} {...rf.bind("expr")} /></Field>
        <div className="grid grid-cols-3 gap-3">
          <Field label="Comparator"><select className="input" {...rf.bind("comparator")}>{[">", ">=", "<", "<=", "=="].map((c) => <option key={c}>{c}</option>)}</select></Field>
          <Field label="Threshold"><input className="input" {...rf.bind("threshold")} /></Field>
          <Field label="Severity"><select className="input" {...rf.bind("severity")}><option value="">default</option>{["sev1", "sev2", "sev3", "sev4"].map((s) => <option key={s}>{s}</option>)}</select></Field>
        </div>
        <Button onClick={createRule}>Create</Button>
      </Modal>
    </>
  );
}
