import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis, Bar, BarChart, Legend } from "recharts";

const COLORS = ["#38bdf8", "#a78bfa", "#34d399", "#fbbf24", "#f87171", "#f472b6", "#22d3ee", "#facc15"];

export function TimeChart({ data, keys, height = 220, unit = "", xKey = "t" }: { data: Record<string, number | string | null>[]; keys: string[]; height?: number; unit?: string; xKey?: string }) {
  if (!data.length) return <div className="flex items-center justify-center text-sm text-slate-500" style={{ height }}>No data points</div>;
  return (
    <ResponsiveContainer width="100%" height={height}>
      <LineChart data={data} margin={{ top: 5, right: 10, left: 0, bottom: 0 }}>
        <CartesianGrid stroke="#1e293b" vertical={false} />
        <XAxis dataKey={xKey} stroke="#64748b" fontSize={11} tickLine={false} minTickGap={30} />
        <YAxis stroke="#64748b" fontSize={11} tickLine={false} width={50} unit={unit} />
        <Tooltip contentStyle={{ background: "#0f172a", border: "1px solid #334155", fontSize: 12 }} />
        {keys.length > 1 && <Legend wrapperStyle={{ fontSize: 11 }} />}
        {keys.map((k, i) => <Line key={k} type="monotone" dataKey={k} stroke={COLORS[i % COLORS.length]} dot={false} strokeWidth={2} isAnimationActive={false} connectNulls />)}
      </LineChart>
    </ResponsiveContainer>
  );
}

export function Bars({ data, xKey, keys, height = 220, unit = "" }: { data: Record<string, unknown>[]; xKey: string; keys: string[]; height?: number; unit?: string }) {
  if (!data.length) return <div className="flex items-center justify-center text-sm text-slate-500" style={{ height }}>No data</div>;
  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart data={data} margin={{ top: 5, right: 10, left: 0, bottom: 0 }}>
        <CartesianGrid stroke="#1e293b" vertical={false} />
        <XAxis dataKey={xKey} stroke="#64748b" fontSize={11} tickLine={false} />
        <YAxis stroke="#64748b" fontSize={11} tickLine={false} width={50} unit={unit} />
        <Tooltip contentStyle={{ background: "#0f172a", border: "1px solid #334155", fontSize: 12 }} cursor={{ fill: "#1e293b" }} />
        {keys.length > 1 && <Legend wrapperStyle={{ fontSize: 11 }} />}
        {keys.map((k, i) => <Bar key={k} dataKey={k} fill={COLORS[i % COLORS.length]} radius={[3, 3, 0, 0]} isAnimationActive={false} />)}
      </BarChart>
    </ResponsiveContainer>
  );
}

/** Convert Prometheus range results to chart rows keyed by a label. */
export function promToRows(series: { labels: Record<string, string>; points: [number, number][] }[], labelKey?: string, scale = 1) {
  const rows = new Map<number, Record<string, number | string>>();
  const keys: string[] = [];
  series.forEach((s, i) => {
    const k = (labelKey && s.labels[labelKey]) || (series.length === 1 ? "value" : `series ${i + 1}`);
    keys.push(k);
    for (const [ts, v] of s.points) {
      const row = rows.get(ts) ?? { t: new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) };
      row[k] = Number.isFinite(v) ? +(v * scale).toFixed(3) : 0;
      rows.set(ts, row);
    }
  });
  return { rows: [...rows.entries()].sort((a, b) => a[0] - b[0]).map(([, r]) => r), keys };
}
