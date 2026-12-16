import { useState } from "react";
import { Search } from "lucide-react";
import { api } from "../lib/api";
import { Button, Card, ErrorBox, PageHeader, SourceStamp } from "../components/ui";
import type { Stamped } from "../types";

type Line = { timestamp: string; labels: Record<string, string>; line: string };

export default function Logs() {
  const [query, setQuery] = useState('{service="demo-app"}');
  const [contains, setContains] = useState("");
  const [minutes, setMinutes] = useState(60);
  const [res, setRes] = useState<Stamped<Line[]> | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true); setErr(null);
    try { setRes(await api<Stamped<Line[]>>("/api/logs/query", { body: { query, contains: contains || null, minutes, limit: 500 } })); } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const level = (l: string) => /"level":"(error|critical)"|\b(ERROR|Exception|Traceback)\b/.test(l) ? "text-rose-300" : /"level":"warn/.test(l) ? "text-amber-300" : "text-slate-300";
  return (
    <>
      <PageHeader title="Logs explorer" subtitle="LogQL queries against Loki. Container logs are shipped by Grafana Alloy." />
      <Card className="mb-4">
        <div className="flex flex-wrap items-end gap-2">
          <div className="min-w-80 flex-1"><span className="label">LogQL stream selector</span><input className="input font-mono" value={query} onChange={(e) => setQuery(e.target.value)} /></div>
          <div><span className="label">Contains</span><input className="input" value={contains} onChange={(e) => setContains(e.target.value)} placeholder="error" /></div>
          <div><span className="label">Range</span><select className="input" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>{[15, 60, 360, 1440].map((m) => <option key={m} value={m}>{m}m</option>)}</select></div>
          <Button onClick={run} disabled={busy}><Search size={14} /> Run</Button>
        </div>
        <div className="mt-2 flex flex-wrap gap-2 text-xs text-slate-500">
          Examples: {['{service="demo-app"}', '{service="backend"}', '{job="docker"}', '{service="demo-app"} | json | status >= 500'].map((x) => <button key={x} className="font-mono text-sky-400" onClick={() => setQuery(x)}>{x}</button>)}
        </div>
      </Card>
      <ErrorBox error={err} />
      {res && <Card title={`${res.data.length} lines`} actions={<SourceStamp source={res.source} at={res.fetched_at} />}>
        <div className="max-h-[60vh] overflow-auto font-mono text-xs">
          {res.data.length === 0 && <p className="text-slate-500">No log lines matched.</p>}
          {res.data.map((l, i) => (
            <div key={i} className="flex gap-3 border-b border-slate-800/50 py-1">
              <span className="shrink-0 text-slate-500">{new Date(l.timestamp).toLocaleTimeString()}</span>
              <span className="shrink-0 text-violet-300">{l.labels.service ?? l.labels.container ?? ""}</span>
              <span className={`whitespace-pre-wrap break-all ${level(l.line)}`}>{l.line}</span>
            </div>
          ))}
        </div>
      </Card>}
    </>
  );
}
