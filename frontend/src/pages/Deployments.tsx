import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, fmtDate, timeAgo } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { Badge, Card, ErrorBox, Notice, PageHeader, Table, Tabs } from "../components/ui";
import type { App, Deployment } from "../types";
import { useState } from "react";

export default function Deployments() {
  const [params] = useSearchParams();
  const nav = useNavigate();
  const appFilter = params.get("app") ?? "";
  const [tab, setTab] = useState("all");
  const apps = useAsync(() => api<App[]>("/api/applications"), []);
  const list = useAsync(() => api<Deployment[]>(`/api/deployments?${new URLSearchParams({ ...(appFilter && { application_id: appFilter }), ...(tab === "pending approval" && { status: "pending_approval" }) })}`), [appFilter, tab], 10000);
  return (
    <>
      <PageHeader title="Deployment centre" subtitle="Every deployment runs through GitHub Actions. Status is only marked successful when the workflow run concludes with success." />
      <Notice>Start a deployment from <Link className="underline" to="/applications">Applications</Link>. Production requires approval by a different DevOps engineer (four-eyes).</Notice>
      <ErrorBox error={list.error} />
      <Card>
        <div className="flex items-center justify-between">
          <Tabs tabs={["all", "pending approval"]} value={tab} onChange={setTab} />
          <select className="input max-w-56" value={appFilter} onChange={(e) => nav(e.target.value ? `/deployments?app=${e.target.value}` : "/deployments")}>
            <option value="">All applications</option>
            {apps.data?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
        </div>
        <Table rows={list.data} onRow={(d) => nav(`/deployments/${d.id}`)} empty="No deployments." cols={[
          { key: "id", label: "#", render: (d) => <span className="text-sky-400">#{d.id}</span> },
          { key: "application", label: "Application" },
          { key: "environment", label: "Env", render: (d) => <Badge tone="muted">{d.environment}</Badge> },
          { key: "version", label: "Version", render: (d) => <span className="font-mono">{d.version}{d.is_rollback && <Badge tone="purple">rollback</Badge>}</span> },
          { key: "status", label: "Status", render: (d) => <Badge>{d.status}</Badge> },
          { key: "sha", label: "Commit", render: (d) => <span className="font-mono text-xs">{d.commit_sha?.slice(0, 7) || "—"}</span> },
          { key: "dur", label: "Duration", render: (d) => d.duration_seconds ? `${Math.round(d.duration_seconds)}s` : "—" },
          { key: "created_at", label: "Requested", render: (d) => <span title={fmtDate(d.created_at)}>{timeAgo(d.created_at)}</span> },
        ]} />
      </Card>
    </>
  );
}
