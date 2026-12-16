import { useState } from "react";
import { UserPlus } from "lucide-react";
import { api } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { useAuth } from "../lib/auth";
import { Badge, Button, Card, ErrorBox, Field, Modal, PageHeader, Table, useForm } from "../components/ui";

type Member = { user_id: number; email: string; full_name: string; role: string; is_active: boolean; is_super_admin: boolean };
const ROLES = ["devops", "developer", "viewer"];
const MATRIX: [string, string[]][] = [
  ["View monitoring, incidents, costs, inventory", ["super_admin", "devops", "developer", "viewer"]],
  ["View applications, deployments, logs", ["super_admin", "devops", "developer"]],
  ["Request deployments, work incidents", ["super_admin", "devops", "developer"]],
  ["Approve deployments, plan/approve Terraform", ["super_admin", "devops"]],
  ["Scale / restart Kubernetes workloads", ["super_admin", "devops"]],
  ["Manage users, roles and workspaces", ["super_admin"]],
];

export default function Team() {
  const { can, me } = useAuth();
  const team = useAsync(() => api<Member[]>("/api/team"), []);
  const [open, setOpen] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const f = useForm({ email: "", full_name: "", password: "", role: "developer" });
  const admin = can("__none__");
  const act = async (fn: () => Promise<unknown>) => { setErr(null); try { await fn(); team.reload(); } catch (e) { setErr(e); } };
  return (
    <>
      <PageHeader title="Team & access" subtitle="Workspace members and their roles. Every change is written to the audit log."
        actions={admin && <Button onClick={() => setOpen(true)}><UserPlus size={14} /> Add member</Button>} />
      <ErrorBox error={err || team.error} />
      <Card className="mb-6">
        <Table rows={team.data} cols={[
          { key: "email", label: "User", render: (m) => <div><div className="text-white">{m.full_name || m.email}</div><div className="text-xs text-slate-500">{m.email}</div></div> },
          { key: "role", label: "Role", render: (m) => admin && !m.is_super_admin && m.user_id !== me?.id
            ? <select className="input w-36 py-1" value={m.role} onChange={(e) => act(() => api(`/api/team/${m.user_id}`, { method: "PATCH", body: { role: e.target.value } }))}>{ROLES.map((r) => <option key={r}>{r}</option>)}</select>
            : <Badge tone="info">{m.is_super_admin ? "super_admin" : m.role}</Badge> },
          { key: "x", label: "", render: (m) => admin && !m.is_super_admin && <Button small variant="ghost" onClick={() => act(() => api(`/api/team/${m.user_id}`, { method: "DELETE" }))}>Remove</Button> },
        ]} />
      </Card>
      <Card title="Permission matrix">
        <table className="w-full text-sm">
          <thead><tr className="text-xs text-slate-400"><th className="py-2 text-left">Capability</th>{["super_admin", ...ROLES].map((r) => <th key={r}>{r}</th>)}</tr></thead>
          <tbody>{MATRIX.map(([cap, roles]) => <tr key={cap} className="border-t border-slate-800"><td className="py-2">{cap}</td>{["super_admin", ...ROLES].map((r) => <td key={r} className="text-center">{roles.includes(r) ? "✓" : ""}</td>)}</tr>)}</tbody>
        </table>
      </Card>
      <Modal open={open} title="Add member" onClose={() => setOpen(false)}>
        <Field label="Email"><input className="input" {...f.bind("email")} /></Field>
        <Field label="Full name"><input className="input" {...f.bind("full_name")} /></Field>
        <Field label="Initial password" hint="10+ chars, upper & lower case and a digit"><input className="input" type="password" {...f.bind("password")} /></Field>
        <Field label="Role"><select className="input" {...f.bind("role")}>{ROLES.map((r) => <option key={r}>{r}</option>)}</select></Field>
        <Button onClick={() => act(async () => { await api("/api/team", { body: f.values }); setOpen(false); })}>Add</Button>
      </Modal>
    </>
  );
}
