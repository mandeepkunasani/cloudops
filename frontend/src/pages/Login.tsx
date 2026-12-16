import { useState, type FormEvent } from "react";
import { useAuth } from "../lib/auth";
import { Button, ErrorBox } from "../components/ui";

export default function Login({ brand, tagline, demoAccounts }: { brand: string; tagline: string; demoAccounts: { label: string; email: string; password: string }[] }) {
  const { login } = useAuth();
  const [email, setEmail] = useState(demoAccounts[0]?.email ?? "");
  const [password, setPassword] = useState(demoAccounts[0]?.password ?? "");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email, password);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-full items-center justify-center p-6">
      <div className="w-full max-w-sm">
        <div className="mb-8 text-center">
          <div className="text-3xl font-bold text-white">{brand}</div>
          <div className="mt-1 text-sm text-slate-400">{tagline}</div>
        </div>
        <form onSubmit={submit} className="rounded-xl border border-slate-800 bg-slate-900/70 p-6">
          <ErrorBox error={error} />
          <label className="label">Email</label>
          <input className="input mb-3" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="username" />
          <label className="label">Password</label>
          <input className="input mb-5" type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
          <Button type="submit" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</Button>
        </form>
        {demoAccounts.length > 0 && (
          <div className="mt-4 rounded-lg border border-slate-800 p-3 text-xs text-slate-400">
            <div className="mb-1 font-medium text-slate-300">Local demo accounts</div>
            {demoAccounts.map((a) => (
              <button key={a.email} className="block w-full py-0.5 text-left hover:text-sky-300" onClick={() => { setEmail(a.email); setPassword(a.password); }}>
                {a.label}: <span className="font-mono">{a.email}</span>
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
