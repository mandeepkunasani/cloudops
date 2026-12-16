import { useState, type ReactNode } from "react";
import { X, AlertTriangle, PlugZap, Loader2 } from "lucide-react";
import { ApiError } from "../lib/api";

export function Card({ title, actions, children, className = "" }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`rounded-xl border border-slate-800 bg-slate-900/60 ${className}`}>
      {(title || actions) && (
        <header className="flex items-center justify-between gap-2 border-b border-slate-800 px-4 py-3">
          <h2 className="text-sm font-semibold text-slate-100">{title}</h2>
          <div className="flex items-center gap-2">{actions}</div>
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-2xl font-semibold text-white">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-slate-400">{subtitle}</p>}
      </div>
      <div className="flex flex-wrap items-center gap-2">{actions}</div>
    </div>
  );
}

export function Stat({ label, value, hint, tone = "default" }: { label: string; value: ReactNode; hint?: ReactNode; tone?: "default" | "good" | "warn" | "bad" }) {
  const color = { default: "text-white", good: "text-emerald-400", warn: "text-amber-400", bad: "text-rose-400" }[tone];
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
      <div className="text-xs uppercase tracking-wide text-slate-400">{label}</div>
      <div className={`mt-1 text-2xl font-semibold ${color}`}>{value}</div>
      {hint && <div className="mt-1 text-xs text-slate-500">{hint}</div>}
    </div>
  );
}

const TONES: Record<string, string> = {
  good: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30",
  warn: "bg-amber-500/15 text-amber-300 ring-amber-500/30",
  bad: "bg-rose-500/15 text-rose-300 ring-rose-500/30",
  info: "bg-sky-500/15 text-sky-300 ring-sky-500/30",
  muted: "bg-slate-500/15 text-slate-300 ring-slate-500/30",
  purple: "bg-violet-500/15 text-violet-300 ring-violet-500/30",
};

const AUTO: Record<string, string> = {
  healthy: "good", success: "good", running: "good", resolved: "good", ok: "good", applied: "good", meeting: "good", online: "good",
  completed: "good", done: "good", passed: "good", approved: "info", ready: "good", active: "good", normal: "good",
  degraded: "warn", pending_approval: "warn", acknowledged: "warn", investigating: "warn", at_risk: "warn", warning: "warn",
  queued: "info", dispatched: "info", in_progress: "info", planning: "info", planned: "info", validated: "info", open: "bad",
  stale: "warn", pending: "info", scheduled: "info", training: "info", assigned: "info",
  unhealthy: "bad", failure: "bad", failed: "bad", firing: "bad", exceeded: "bad", breaching: "bad", rejected: "bad",
  dispatch_failed: "bad", error: "bad", plan_failed: "bad", validation_failed: "bad", apply_failed: "bad", offline: "bad", critical: "bad",
  sev1: "bad", sev2: "warn", sev3: "info", sev4: "muted", high: "bad", medium: "warn", low: "info", info_level: "info",
  synthetic: "purple", estimate: "info", simulated: "purple",
};

export function Badge({ children, tone }: { children: ReactNode; tone?: keyof typeof TONES }) {
  const t = tone ?? (typeof children === "string" ? (AUTO[children.toLowerCase()] as keyof typeof TONES) : undefined) ?? "muted";
  return <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${TONES[t]}`}>{children}</span>;
}

export function Button({ children, onClick, variant = "primary", disabled, type = "button", small, title }: {
  children: ReactNode; onClick?: () => void; variant?: "primary" | "secondary" | "danger" | "ghost"; disabled?: boolean; type?: "button" | "submit"; small?: boolean; title?: string;
}) {
  const v = {
    primary: "bg-sky-600 hover:bg-sky-500 text-white",
    secondary: "bg-slate-800 hover:bg-slate-700 text-slate-100 border border-slate-700",
    danger: "bg-rose-600 hover:bg-rose-500 text-white",
    ghost: "hover:bg-slate-800 text-slate-300",
  }[variant];
  return (
    <button type={type} title={title} onClick={onClick} disabled={disabled}
      className={`inline-flex items-center gap-1.5 rounded-md font-medium transition disabled:cursor-not-allowed disabled:opacity-50 ${small ? "px-2 py-1 text-xs" : "px-3 py-2 text-sm"} ${v}`}>
      {children}
    </button>
  );
}

export type Col<T> = { key: string; label: string; render?: (row: T) => ReactNode; className?: string };

export function Table<T>({ rows, cols, empty = "Nothing here yet.", onRow, rowKey }: { rows: T[] | null | undefined; cols: Col<T>[]; empty?: ReactNode; onRow?: (r: T) => void; rowKey?: (r: T, i: number) => string | number }) {
  if (!rows || rows.length === 0) return <div className="py-8 text-center text-sm text-slate-500">{empty}</div>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-slate-800 text-xs uppercase tracking-wide text-slate-400">
            {cols.map((c) => <th key={c.key} className={`px-3 py-2 font-medium ${c.className ?? ""}`}>{c.label}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={rowKey ? rowKey(r, i) : i} onClick={onRow ? () => onRow(r) : undefined}
              className={`border-b border-slate-800/60 ${onRow ? "cursor-pointer hover:bg-slate-800/40" : ""}`}>
              {cols.map((c) => (
                <td key={c.key} className={`px-3 py-2 align-top ${c.className ?? ""}`}>
                  {c.render ? c.render(r) : String((r as Record<string, unknown>)[c.key] ?? "—")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Modal({ open, title, onClose, children, wide }: { open: boolean; title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/60 p-4 pt-16" onClick={onClose}>
      <div className={`w-full ${wide ? "max-w-4xl" : "max-w-lg"} rounded-xl border border-slate-700 bg-slate-900 shadow-2xl`} onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3">
          <h3 className="font-semibold text-white">{title}</h3>
          <button onClick={onClose} className="text-slate-400 hover:text-white" aria-label="Close"><X size={18} /></button>
        </div>
        <div className="p-5">{children}</div>
      </div>
    </div>
  );
}

export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: ReactNode }) {
  return (
    <label className="mb-3 block">
      <span className="label">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-xs text-slate-500">{hint}</span>}
    </label>
  );
}

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null;
  const e = error as ApiError;
  if (e instanceof ApiError && e.notConfigured) return <NotConfigured message={e.message} />;
  return (
    <div className="mb-4 flex items-start gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 p-3 text-sm text-rose-200">
      <AlertTriangle size={16} className="mt-0.5 shrink-0" />
      <span>{e.message ?? String(error)}</span>
    </div>
  );
}

export function NotConfigured({ message }: { message: string }) {
  return (
    <div className="mb-4 flex items-start gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-amber-100">
      <PlugZap size={16} className="mt-0.5 shrink-0" />
      <div>
        <div className="font-medium">Integration not configured</div>
        <div className="text-amber-200/80">{message}. No data is shown rather than invented data.</div>
      </div>
    </div>
  );
}

export function Notice({ children, tone = "info" }: { children: ReactNode; tone?: "info" | "warn" | "purple" }) {
  const c = { info: "border-sky-500/30 bg-sky-500/10 text-sky-100", warn: "border-amber-500/30 bg-amber-500/10 text-amber-100", purple: "border-violet-500/30 bg-violet-500/10 text-violet-100" }[tone];
  return <div className={`mb-4 rounded-lg border p-3 text-sm ${c}`}>{children}</div>;
}

export function Loading() {
  return <div className="flex items-center gap-2 py-8 text-sm text-slate-400"><Loader2 className="animate-spin" size={16} /> Loading…</div>;
}

export function SourceStamp({ source, at }: { source?: string; at?: string }) {
  if (!source) return null;
  return <span className="text-xs text-slate-500">source: <span className="font-mono">{source}</span>{at && <> · {new Date(at).toLocaleTimeString()}</>}</span>;
}

export function Tabs({ tabs, value, onChange }: { tabs: string[]; value: string; onChange: (t: string) => void }) {
  return (
    <div className="mb-4 flex flex-wrap gap-1 border-b border-slate-800">
      {tabs.map((t) => (
        <button key={t} onClick={() => onChange(t)}
          className={`-mb-px border-b-2 px-3 py-2 text-sm capitalize ${value === t ? "border-sky-500 text-white" : "border-transparent text-slate-400 hover:text-slate-200"}`}>{t}</button>
      ))}
    </div>
  );
}

export function Pre({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <pre className={`max-h-[28rem] overflow-auto whitespace-pre-wrap rounded-lg bg-black/50 p-3 font-mono text-xs text-slate-300 ${className}`}>{children}</pre>;
}

export function useForm<T extends Record<string, unknown>>(initial: T) {
  const [values, setValues] = useState<T>(initial);
  const bind = (k: keyof T) => ({
    value: (values[k] ?? "") as string | number,
    onChange: (e: { target: { value: string } }) => setValues((v) => ({ ...v, [k]: e.target.value })),
  });
  return { values, setValues, bind };
}

export function ConfirmText({ expected, value, onChange }: { expected: string; value: string; onChange: (v: string) => void }) {
  return (
    <Field label={`Type "${expected}" to confirm`}>
      <input className="input font-mono" value={value} onChange={(e) => onChange(e.target.value)} placeholder={expected} />
    </Field>
  );
}
