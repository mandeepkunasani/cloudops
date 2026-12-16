import { useState } from "react";
import { Play, ShieldCheck, X, Zap } from "lucide-react";
import { api, fmtDate } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { useAuth } from "../lib/auth";
import { Badge, Button, Card, ErrorBox, Field, Notice, PageHeader, Pre, Table } from "../components/ui";

type Var = { name: string; type: string; description: string; default: string | null; required: boolean };
type Tpl = { name: string; description: string; variables: Var[] };
type Run = { id: number; template: string; variables: Record<string, unknown>; status: string; validate_output: string; plan_output: string;
  plan_summary: { counts?: Record<string, number>; changes?: { address: string; action: string }[]; destructive?: boolean; plan_sha256?: string };
  apply_output: string; created_by: number; approved_by: number | null; approved_at: string | null; created_at: string };

export default function Terraform() {
  const { can } = useAuth();
  const tpls = useAsync(() => api<{ templates: Tpl[]; terraform_available: boolean }>("/api/terraform/templates"), []);
  const runs = useAsync(() => api<Run[]>("/api/terraform/runs"), [], 5000);
  const [tpl, setTpl] = useState("");
  const [vars, setVars] = useState<Record<string, string>>({});
  const [sel, setSel] = useState<number | null>(null);
  const [confirm, setConfirm] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const t = tpls.data?.templates.find((x) => x.name === tpl);
  const run = runs.data?.find((r) => r.id === sel);

  const generate = async () => {
    setErr(null);
    const body: Record<string, unknown> = {};
    for (const v of t?.variables ?? []) {
      const val = vars[v.name];
      if (val === undefined || val === "") continue;
      body[v.name] = v.type === "list" ? val.split(",").map((s) => s.trim()).filter(Boolean) : val;
    }
    try {
      const r = await api<Run>("/api/terraform/runs", { body: { template: tpl, variables: body } });
      await api(`/api/terraform/runs/${r.id}/plan`, { method: "POST" });
      setSel(r.id); runs.reload();
    } catch (e) { setErr(e); }
  };
  const act = async (path: string, body?: unknown) => {
    setErr(null);
    try { await api(`/api/terraform/runs/${sel}/${path}`, { method: "POST", body }); runs.reload(); } catch (e) { setErr(e); }
  };

  return (
    <>
      <PageHeader title="Terraform workspace" subtitle="Generate → validate → plan → review & approve (different engineer) → apply. Nothing is applied automatically." />
      {tpls.data && !tpls.data.terraform_available && <Notice tone="warn">The terraform binary is not on the backend's PATH. The Docker image installs it; when running the backend natively, run <span className="font-mono">brew install terraform</span>.</Notice>}
      <ErrorBox error={err || tpls.error} />
      <div className="grid gap-6 lg:grid-cols-5">
        <Card title="New plan" className="lg:col-span-2">
          <Field label="Template">
            <select className="input" value={tpl} onChange={(e) => { setTpl(e.target.value); setVars({}); }}>
              <option value="">Choose…</option>{tpls.data?.templates.map((x) => <option key={x.name} value={x.name}>{x.name}</option>)}
            </select>
          </Field>
          {t && <p className="mb-3 text-xs text-slate-400">{t.description}</p>}
          {t?.variables.map((v) => (
            <Field key={v.name} label={`${v.name}${v.required ? " *" : ""}`} hint={`${v.description} (${v.type}${v.type === "list" ? ", comma separated" : ""})`}>
              <input className="input font-mono" placeholder={v.default ?? ""} value={vars[v.name] ?? ""} onChange={(e) => setVars({ ...vars, [v.name]: e.target.value })} />
            </Field>
          ))}
          {can("devops") && t && <Button onClick={generate}><Play size={14} /> Generate & plan</Button>}
        </Card>
        <Card title="Runs" className="lg:col-span-3">
          <Table rows={runs.data} onRow={(r) => { setSel(r.id); setConfirm(""); }} cols={[
            { key: "id", label: "#" }, { key: "template", label: "Template" }, { key: "status", label: "Status", render: (r) => <Badge>{r.status}</Badge> },
            { key: "plan", label: "Plan", render: (r) => r.plan_summary.counts ? `+${r.plan_summary.counts.create} ~${r.plan_summary.counts.update} -${r.plan_summary.counts.delete}` : "—" },
            { key: "created_at", label: "Created", render: (r) => fmtDate(r.created_at) },
          ]} />
        </Card>
      </div>
      {run && (
        <Card title={`Run #${run.id} · ${run.template}`} className="mt-6" actions={<Badge>{run.status}</Badge>}>
          <Pre className="mb-3">{JSON.stringify(run.variables, null, 2)}</Pre>
          {run.plan_summary.changes && <>
            {run.plan_summary.destructive && <Notice tone="warn">This plan deletes or replaces resources.</Notice>}
            <Table rows={run.plan_summary.changes} cols={[{ key: "action", label: "Action", render: (c) => <Badge tone={c.action === "create" ? "good" : c.action === "update" ? "warn" : "bad"}>{c.action}</Badge> }, { key: "address", label: "Resource", render: (c) => <span className="font-mono text-xs">{c.address}</span> }]} />
            <p className="mt-2 text-xs text-slate-500">plan sha256: <span className="font-mono">{run.plan_summary.plan_sha256}</span></p>
          </>}
          {run.status === "planned" && can("devops") && (
            <div className="mt-4 flex flex-wrap items-end gap-2 rounded-lg border border-slate-800 p-3">
              <Field label="Type the first 8 chars of the plan hash to approve"><input className="input font-mono" value={confirm} onChange={(e) => setConfirm(e.target.value)} /></Field>
              <Button onClick={() => act("approve", { confirm })}><ShieldCheck size={14} /> Approve plan</Button>
              <Button variant="danger" onClick={() => act("reject")}><X size={14} /> Reject</Button>
            </div>
          )}
          {run.status === "approved" && can("devops") && (
            <div className="mt-4"><Notice tone="warn">Approved {fmtDate(run.approved_at)}. Apply requires TERRAFORM_APPLY_ENABLED=true on the server and an unchanged plan file.</Notice>
              <Button variant="danger" onClick={() => act("apply")}><Zap size={14} /> Apply approved plan</Button></div>
          )}
          {run.validate_output && <><h4 className="label mt-4">init / validate</h4><Pre>{run.validate_output}</Pre></>}
          {run.plan_output && <><h4 className="label mt-4">plan</h4><Pre>{run.plan_output}</Pre></>}
          {run.apply_output && <><h4 className="label mt-4">apply</h4><Pre>{run.apply_output}</Pre></>}
        </Card>
      )}
    </>
  );
}
