import { useState } from "react";
import { FlaskConical, RefreshCw, Plus, Trash2 } from "lucide-react";
import { api } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { useAuth } from "../lib/auth";
import { Badge, Button, Card, ErrorBox, Field, Modal, Notice, PageHeader, Stat, Table, useForm } from "../components/ui";
import { Bars, TimeChart } from "../components/Charts";

type Summary = { currency: string; rates: Record<string, number | string>; data_sources: string[]; is_estimate: boolean; is_synthetic: boolean; total: number; projected_monthly: number;
  cpu_core_hours: number; memory_gb_hours: number; by_project: { name: string; cost: number }[]; by_environment: { name: string; cost: number }[];
  trend: { date: string; cost: number }[]; anomalies: { date: string; cost: number; baseline: number; reason: string }[];
  budgets: { id: number; scope: string; scope_value: string; monthly_amount: number; spent: number; projected: number; status: string }[]; rows: number };

const SOURCES = [{ v: "", l: "All sources" }, { v: "estimate:prometheus", l: "Estimates from real usage" }, { v: "synthetic", l: "Synthetic demo data" }, { v: "aws:cost-explorer", l: "AWS billing" }];

export default function Costs() {
  const { can } = useAuth();
  const [source, setSource] = useState("");
  const [days, setDays] = useState(30);
  const s = useAsync(() => api<Summary>(`/api/costs/summary?days=${days}${source ? `&source=${source}` : ""}`), [days, source]);
  const [err, setErr] = useState<unknown>(null);
  const [msg, setMsg] = useState("");
  const [bOpen, setBOpen] = useState(false);
  const [rOpen, setROpen] = useState(false);
  const bf = useForm({ scope: "total", scope_value: "", monthly_amount: "100" });
  const rf = useForm({ cpu_core_hour: "0.0416", memory_gb_hour: "0.0052", storage_gb_month: "0.10", currency: "USD" });
  const act = async (fn: () => Promise<unknown>, m: string) => { setErr(null); try { await fn(); setMsg(m); s.reload(); } catch (e) { setErr(e); } };
  const d = s.data;
  const cur = d?.currency ?? "USD";
  const money = (v: number) => `${v.toFixed(2)} ${cur}`;
  return (
    <>
      <PageHeader title="Cost & resource analytics" subtitle="Estimated from measured CPU/memory usage × your rate card. Real AWS billing appears only when AWS is configured."
        actions={<>
          <select className="input w-56" value={source} onChange={(e) => setSource(e.target.value)}>{SOURCES.map((x) => <option key={x.v} value={x.v}>{x.l}</option>)}</select>
          <select className="input w-28" value={days} onChange={(e) => setDays(Number(e.target.value))}>{[7, 30, 90].map((x) => <option key={x} value={x}>{x} days</option>)}</select>
        </>} />
      <ErrorBox error={err || s.error} />
      {msg && <Notice>{msg}</Notice>}
      {d && (d.is_synthetic ? <Notice tone="purple"><Badge>synthetic</Badge> Includes generated demo history. These are NOT real costs. Filter by source to separate them.</Notice>
        : d.rows > 0 && <Notice><Badge>estimate</Badge> Estimated costs: real container usage from Prometheus multiplied by the configured rate card. Not a bill.</Notice>)}
      {can("devops") && <div className="mb-4 flex flex-wrap gap-2">
        <Button variant="secondary" onClick={() => act(() => api("/api/costs/collect", { method: "POST" }), "Collected a usage snapshot from Prometheus (also runs hourly).")}><RefreshCw size={14} /> Collect usage now</Button>
        <Button variant="secondary" onClick={() => act(() => api("/api/costs/synthetic", { method: "POST" }), "Generated 30 days of labelled synthetic history.")}><FlaskConical size={14} /> Generate synthetic demo history</Button>
        <Button variant="ghost" onClick={() => act(() => api("/api/costs/synthetic", { method: "DELETE" }), "Synthetic data removed.")}>Clear synthetic</Button>
        <Button variant="secondary" onClick={() => setROpen(true)}>Rate card</Button>
        <Button onClick={() => setBOpen(true)}><Plus size={14} /> Budget</Button>
      </div>}
      {d && d.rows === 0 && <Notice tone="warn">No cost data yet. Collect usage from Prometheus or generate labelled synthetic history.</Notice>}
      {d && <>
        <div className="mb-6 grid grid-cols-2 gap-4 md:grid-cols-4">
          <Stat label={`Total (${days}d)`} value={money(d.total)} hint={d.data_sources.join(", ") || "no data"} />
          <Stat label="Projected monthly" value={money(d.projected_monthly)} />
          <Stat label="CPU core-hours" value={d.cpu_core_hours} />
          <Stat label="Memory GB-hours" value={d.memory_gb_hours} />
        </div>
        <div className="mb-6 grid gap-6 lg:grid-cols-2">
          <Card title="Daily trend"><TimeChart data={d.trend.map((t) => ({ t: t.date.slice(5), cost: t.cost }))} keys={["cost"]} /></Card>
          <Card title="Anomalies (> 2.5σ over trailing 7 days)">
            <Table rows={d.anomalies} empty="No anomalies detected." cols={[{ key: "date", label: "Day" }, { key: "cost", label: "Cost", render: (a) => money(a.cost) }, { key: "reason", label: "Why" }]} />
          </Card>
          <Card title="Cost by project"><Bars data={d.by_project} xKey="name" keys={["cost"]} /></Card>
          <Card title="Cost by environment"><Bars data={d.by_environment} xKey="name" keys={["cost"]} /></Card>
        </div>
        <Card title="Budgets">
          <Table rows={d.budgets} empty="No budgets configured." cols={[
            { key: "scope", label: "Scope", render: (b) => `${b.scope}${b.scope_value ? `: ${b.scope_value}` : ""}` },
            { key: "monthly_amount", label: "Monthly budget", render: (b) => money(b.monthly_amount) },
            { key: "spent", label: "Spent (window)", render: (b) => money(b.spent) }, { key: "projected", label: "Projected", render: (b) => money(b.projected) },
            { key: "status", label: "Status", render: (b) => <Badge>{b.status}</Badge> },
            { key: "x", label: "", render: (b) => can("devops") && <button className="text-slate-500 hover:text-rose-400" onClick={() => act(() => api(`/api/costs/budgets/${b.id}`, { method: "DELETE" }), "Budget removed")}><Trash2 size={14} /></button> },
          ]} />
        </Card>
      </>}
      <Modal open={bOpen} title="New budget" onClose={() => setBOpen(false)}>
        <Field label="Scope"><select className="input" {...bf.bind("scope")}><option>total</option><option>project</option><option>environment</option></select></Field>
        <Field label="Project / environment name"><input className="input" {...bf.bind("scope_value")} /></Field>
        <Field label="Monthly amount"><input className="input" {...bf.bind("monthly_amount")} /></Field>
        <Button onClick={() => act(async () => { await api("/api/costs/budgets", { body: { ...bf.values, monthly_amount: Number(bf.values.monthly_amount) } }); setBOpen(false); }, "Budget created")}>Save</Button>
      </Modal>
      <Modal open={rOpen} title="Rate card" onClose={() => setROpen(false)}>
        <Field label="CPU core-hour"><input className="input" {...rf.bind("cpu_core_hour")} /></Field>
        <Field label="Memory GB-hour"><input className="input" {...rf.bind("memory_gb_hour")} /></Field>
        <Field label="Storage GB-month"><input className="input" {...rf.bind("storage_gb_month")} /></Field>
        <Field label="Currency"><input className="input" {...rf.bind("currency")} /></Field>
        <Button onClick={() => act(async () => { await api("/api/costs/rates", { method: "PUT", body: { cpu_core_hour: Number(rf.values.cpu_core_hour), memory_gb_hour: Number(rf.values.memory_gb_hour), storage_gb_month: Number(rf.values.storage_gb_month), currency: rf.values.currency } }); setROpen(false); }, "Rate card saved")}>Save</Button>
      </Modal>
    </>
  );
}
