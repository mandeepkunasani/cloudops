import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Plus } from "lucide-react";
import { api, fmtDate } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { useAuth } from "../lib/auth";
import { Badge, Button, Card, ErrorBox, Field, Modal, PageHeader, Stat, Table, Tabs, useForm } from "../components/ui";

export type Incident = { id: number; title: string; severity: string; status: string; service: string; assignee: { id: number; email: string } | null; created_at: string; acknowledged_at: string | null; resolved_at: string | null; summary: string; root_cause: string; resolution: string; action_items: string[]; time_to_ack_minutes: number | null; time_to_resolve_minutes: number | null };

export default function Incidents() {
  const { can } = useAuth();
  const nav = useNavigate();
  const [tab, setTab] = useState("active");
  const list = useAsync(() => api<Incident[]>("/api/incidents"), [], 15000);
  const [open, setOpen] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const f = useForm({ title: "", severity: "sev3", service: "", summary: "" });
  const rows = list.data?.filter((i) => (tab === "active" ? i.status !== "resolved" : tab === "resolved" ? i.status === "resolved" : true));
  const create = async () => {
    try { const i = await api<Incident>("/api/incidents", { body: f.values }); nav(`/incidents/${i.id}`); } catch (e) { setErr(e); }
  };
  const resolved = list.data?.filter((i) => i.time_to_resolve_minutes !== null) ?? [];
  const mttr = resolved.length ? resolved.reduce((s, i) => s + (i.time_to_resolve_minutes ?? 0), 0) / resolved.length : null;
  return (
    <>
      <PageHeader title="Incident centre" subtitle="Incidents open automatically from firing alert rules and Alertmanager, or can be declared manually."
        actions={can("devops", "developer") && <Button onClick={() => setOpen(true)}><Plus size={14} /> Declare incident</Button>} />
      <div className="mb-6 grid grid-cols-2 gap-4 md:grid-cols-4">
        <Stat label="Open" value={list.data?.filter((i) => i.status === "open").length ?? "—"} tone="bad" />
        <Stat label="In progress" value={list.data?.filter((i) => ["acknowledged", "investigating"].includes(i.status)).length ?? "—"} tone="warn" />
        <Stat label="Resolved" value={resolved.length} tone="good" />
        <Stat label="Mean time to resolve" value={mttr === null ? "—" : `${mttr.toFixed(0)} min`} />
      </div>
      <ErrorBox error={list.error} />
      <Card>
        <Tabs tabs={["active", "resolved", "all"]} value={tab} onChange={setTab} />
        <Table rows={rows} onRow={(i) => nav(`/incidents/${i.id}`)} empty="No incidents." cols={[
          { key: "id", label: "#", render: (i) => `#${i.id}` },
          { key: "severity", label: "Sev", render: (i) => <Badge>{i.severity}</Badge> },
          { key: "title", label: "Title", render: (i) => <span className="font-medium text-white">{i.title}</span> },
          { key: "service", label: "Service" },
          { key: "status", label: "Status", render: (i) => <Badge>{i.status}</Badge> },
          { key: "assignee", label: "Owner", render: (i) => i.assignee?.email ?? "unassigned" },
          { key: "created_at", label: "Opened", render: (i) => fmtDate(i.created_at) },
        ]} />
      </Card>
      <Modal open={open} title="Declare incident" onClose={() => setOpen(false)}>
        <ErrorBox error={err} />
        <Field label="Title"><input className="input" {...f.bind("title")} /></Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Severity"><select className="input" {...f.bind("severity")}>{["sev1", "sev2", "sev3", "sev4"].map((s) => <option key={s}>{s}</option>)}</select></Field>
          <Field label="Service"><input className="input" {...f.bind("service")} /></Field>
        </div>
        <Field label="Summary"><textarea className="input" rows={3} {...f.bind("summary")} /></Field>
        <Button onClick={create}>Declare</Button>
      </Modal>
    </>
  );
}
