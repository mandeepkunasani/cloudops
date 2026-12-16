import { useState } from "react";
import { useParams } from "react-router-dom";
import { Download } from "lucide-react";
import { api, fmtDate } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { useAuth } from "../lib/auth";
import { Badge, Button, Card, ErrorBox, Field, PageHeader, Table } from "../components/ui";
import type { Incident } from "./Incidents";

type Full = Incident & { timeline: { id: number; kind: string; message: string; user: string | null; at: string }[]; alerts: { id: number; title: string; status: string; value: number | null; starts_at: string; ends_at: string | null; source: string }[] };
type Member = { user_id: number; email: string; role: string };

export default function IncidentDetail() {
  const { id } = useParams();
  const { can } = useAuth();
  const inc = useAsync(() => api<Full>(`/api/incidents/${id}`), [id], 15000);
  const team = useAsync(() => api<Member[]>("/api/team"), []);
  const [note, setNote] = useState("");
  const [resolution, setResolution] = useState("");
  const [rootCause, setRootCause] = useState("");
  const [pm, setPm] = useState<{ summary?: string; root_cause?: string; action_items?: string } | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const write = can("devops", "developer");
  const call = async (path: string, body?: unknown, method = "POST") => {
    setErr(null);
    try { inc.setData(await api<Full>(`/api/incidents/${id}${path}`, { method, body: body ?? {} })); } catch (e) { setErr(e); }
  };
  const download = async () => {
    const md = await api<string>(`/api/incidents/${id}/report`, { raw: true });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([md], { type: "text/markdown" }));
    a.download = `incident-${id}-postmortem.md`;
    a.click();
  };
  const i = inc.data;
  if (!i) return <ErrorBox error={inc.error} />;
  const p = pm ?? { summary: i.summary, root_cause: i.root_cause, action_items: i.action_items.join("\n") };
  return (
    <>
      <PageHeader title={`#${i.id} ${i.title}`} subtitle={<>opened {fmtDate(i.created_at)} · service {i.service || "n/a"}</>}
        actions={<><Badge>{i.severity}</Badge><Badge>{i.status}</Badge><Button variant="secondary" onClick={download}><Download size={14} /> Post-incident report</Button></>} />
      <ErrorBox error={err} />
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card title="Timeline">
            <ol className="space-y-3">
              {i.timeline.map((e) => (
                <li key={e.id} className="flex gap-3 text-sm">
                  <span className="w-40 shrink-0 text-xs text-slate-500">{fmtDate(e.at)}</span>
                  <Badge tone={e.kind === "note" ? "purple" : e.kind === "alert" ? "bad" : "info"}>{e.kind}</Badge>
                  <span className="whitespace-pre-wrap">{e.user && <span className="text-slate-400">{e.user}: </span>}{e.message}</span>
                </li>
              ))}
            </ol>
            {write && <div className="mt-4 flex gap-2">
              <input className="input" placeholder="Add investigation note…" value={note} onChange={(e) => setNote(e.target.value)} />
              <Button onClick={() => { call("/notes", { message: note }); setNote(""); }} disabled={!note}>Add</Button>
            </div>}
          </Card>
          <Card title="Related alerts">
            <Table rows={i.alerts} empty="No alerts linked." cols={[
              { key: "title", label: "Alert" }, { key: "status", label: "Status", render: (a) => <Badge>{a.status}</Badge> },
              { key: "value", label: "Value" }, { key: "source", label: "Source" }, { key: "starts_at", label: "Start", render: (a) => fmtDate(a.starts_at) },
            ]} />
          </Card>
          <Card title="Post-incident review">
            <Field label="Summary"><textarea className="input" rows={3} value={p.summary} onChange={(e) => setPm({ ...p, summary: e.target.value })} disabled={!write} /></Field>
            <Field label="Root cause"><textarea className="input" rows={3} value={p.root_cause} onChange={(e) => setPm({ ...p, root_cause: e.target.value })} disabled={!write} /></Field>
            <Field label="Action items (one per line)"><textarea className="input" rows={3} value={p.action_items} onChange={(e) => setPm({ ...p, action_items: e.target.value })} disabled={!write} /></Field>
            {write && <Button onClick={() => { call("", { summary: p.summary, root_cause: p.root_cause, action_items: (p.action_items ?? "").split("\n").map((s) => s.trim()).filter(Boolean) }, "PATCH"); setPm(null); }}>Save review</Button>}
          </Card>
        </div>
        <div className="space-y-6">
          <Card title="Response">
            <div className="mb-3 text-sm">Owner: <span className="text-white">{i.assignee?.email ?? "unassigned"}</span></div>
            <div className="mb-3 text-xs text-slate-400">Time to acknowledge: {i.time_to_ack_minutes ?? "—"} min · Time to resolve: {i.time_to_resolve_minutes ?? "—"} min</div>
            {write && <div className="space-y-3">
              {i.status === "open" && <Button onClick={() => call("/acknowledge")}>Acknowledge</Button>}
              {["open", "acknowledged"].includes(i.status) && <Button variant="secondary" onClick={() => call("/status", { status: "investigating" })}>Start investigating</Button>}
              {i.status === "resolved" && <Button variant="secondary" onClick={() => call("/status", { status: "investigating" })}>Reopen</Button>}
              <Field label="Assign to">
                <select className="input" value={i.assignee?.id ?? ""} onChange={(e) => call("/assign", { user_id: Number(e.target.value) })}>
                  <option value="" disabled>choose…</option>
                  {team.data?.filter((m) => m.role !== "viewer").map((m) => <option key={m.user_id} value={m.user_id}>{m.email}</option>)}
                </select>
              </Field>
              <Field label="Severity">
                <select className="input" value={i.severity} onChange={(e) => call("/severity", { status: e.target.value }, "PATCH")}>{["sev1", "sev2", "sev3", "sev4"].map((s) => <option key={s}>{s}</option>)}</select>
              </Field>
            </div>}
          </Card>
          {write && i.status !== "resolved" && <Card title="Resolve">
            <Field label="Resolution"><textarea className="input" rows={3} value={resolution} onChange={(e) => setResolution(e.target.value)} /></Field>
            <Field label="Root cause (optional)"><textarea className="input" rows={2} value={rootCause} onChange={(e) => setRootCause(e.target.value)} /></Field>
            <Button onClick={() => call("/resolve", { resolution, root_cause: rootCause })} disabled={resolution.length < 3}>Mark resolved</Button>
          </Card>}
        </div>
      </div>
    </>
  );
}
