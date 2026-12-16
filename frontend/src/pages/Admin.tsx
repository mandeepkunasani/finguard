import { useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate, useApi } from "../lib/hooks";
import { Async, Badge, Button, Card, ErrorBox, Field, inputCls, PageHeader, Table } from "../components/ui";

export default function Admin() {
  const { hasRole, user } = useAuth();
  const isAdmin = hasRole("admin");
  const [action, setAction] = useState("");
  const logs = useApi<any[]>(`/audit-logs?limit=300${action ? `&action=${action}` : ""}`);
  const users = useApi<any[]>(isAdmin ? "/users" : null);
  const settings = useApi<any[]>(isAdmin ? "/settings" : null);
  const [nu, setNu] = useState({ email: "", full_name: "", role: "analyst", password: "" });
  const [st, setSt] = useState({ key: "", value: "", secret: true });
  const [days, setDays] = useState(365);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const run = async (fn: () => Promise<any>, ok: string) => {
    setErr(null); setMsg(null);
    try { const r = await fn(); setMsg(typeof r === "object" && r?.affected !== undefined ? `${ok}: ${r.affected} transactions ${r.dry_run ? "would be" : "were"} purged` : ok); users.reload(true); settings.reload(true); logs.reload(true); }
    catch (e: any) { setErr(e.message); }
  };

  return (
    <div className="space-y-4">
      <PageHeader title="Admin & audit" subtitle={isAdmin ? "Users, encrypted settings, data retention and the audit log." : "Read-only audit access."} />
      {err && <ErrorBox error={err} />}
      {msg && <div className="rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{msg}</div>}
      {isAdmin && (
        <div className="grid gap-4 lg:grid-cols-3">
          <Card title="Users" className="lg:col-span-2">
            <Async loading={users.loading} error={users.error} data={users.data}>
              {(rows) => (
                <Table rows={rows} columns={[
                  { key: "full_name", label: "Name" }, { key: "email", label: "Email" },
                  { key: "role", label: "Role", render: (u) => (
                    <select aria-label={`Role for ${u.email}`} disabled={u.id === user?.id} className="rounded border px-1 py-0.5 text-xs" value={u.role} onChange={(e) => run(() => api(`/users/${u.id}`, { method: "PATCH", json: { role: e.target.value } }), "Role updated")}>
                      {["admin", "analyst", "risk_manager", "auditor"].map((r) => <option key={r}>{r}</option>)}
                    </select>) },
                  { key: "is_active", label: "Active", render: (u) => <button disabled={u.id === user?.id} onClick={() => run(() => api(`/users/${u.id}`, { method: "PATCH", json: { is_active: !u.is_active } }), "User updated")}><Badge tone={u.is_active ? "green" : "slate"}>{u.is_active ? "active" : "disabled"}</Badge></button> },
                ]} />
              )}
            </Async>
            <div className="mt-4 grid gap-2 md:grid-cols-5">
              <input aria-label="New email" className={inputCls} placeholder="email" value={nu.email} onChange={(e) => setNu({ ...nu, email: e.target.value })} />
              <input aria-label="New name" className={inputCls} placeholder="full name" value={nu.full_name} onChange={(e) => setNu({ ...nu, full_name: e.target.value })} />
              <select className={inputCls} value={nu.role} onChange={(e) => setNu({ ...nu, role: e.target.value })}>{["admin", "analyst", "risk_manager", "auditor"].map((r) => <option key={r}>{r}</option>)}</select>
              <input aria-label="New password" className={inputCls} type="password" placeholder="password (10+)" value={nu.password} onChange={(e) => setNu({ ...nu, password: e.target.value })} />
              <Button onClick={() => run(() => api("/users", { method: "POST", json: nu }), "User created")}>Add user</Button>
            </div>
          </Card>
          <div className="space-y-4">
            <Card title="Encrypted settings">
              <ul className="mb-3 space-y-1 text-xs">{(settings.data || []).map((s) => <li key={s.key} className="flex justify-between"><code>{s.key}</code><span>{s.value}</span></li>)}</ul>
              <div className="space-y-2">
                <input className={inputCls} placeholder="key e.g. alerts.webhook_url" value={st.key} onChange={(e) => setSt({ ...st, key: e.target.value })} />
                <input className={inputCls} placeholder="value" type={st.secret ? "password" : "text"} value={st.value} onChange={(e) => setSt({ ...st, value: e.target.value })} />
                <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={st.secret} onChange={(e) => setSt({ ...st, secret: e.target.checked })} /> Encrypt at rest (Fernet)</label>
                <Button size="sm" onClick={() => run(() => api("/settings", { method: "PUT", json: st }), "Setting saved")}>Save</Button>
              </div>
            </Card>
            <Card title="Data retention">
              <Field label="Purge transactions older than (days)"><input type="number" className={inputCls} value={days} min={1} onChange={(e) => setDays(Number(e.target.value))} /></Field>
              <p className="my-2 text-[11px] text-slate-500">Transactions linked to a case are always kept.</p>
              <div className="flex gap-2">
                <Button size="sm" variant="secondary" onClick={() => run(() => api("/retention/purge", { method: "POST", json: { days, dry_run: true } }), "Dry run")}>Dry run</Button>
                <Button size="sm" variant="danger" onClick={() => { if (confirm(`Permanently purge transactions older than ${days} days?`)) run(() => api("/retention/purge", { method: "POST", json: { days, dry_run: false } }), "Purged"); }}>Purge</Button>
              </div>
            </Card>
          </div>
        </div>
      )}
      <Card title="Audit log" actions={<input aria-label="Filter action" className={inputCls + " w-56"} placeholder="filter action prefix e.g. case." value={action} onChange={(e) => setAction(e.target.value)} />}>
        <Async loading={logs.loading} error={logs.error} data={logs.data} onRetry={logs.reload}>
          {(rows) => (
            <Table rows={rows} columns={[
              { key: "created_at", label: "Time", render: (r) => fmtDate(r.created_at) },
              { key: "user", label: "User", render: (r) => r.user || "anonymous" },
              { key: "action", label: "Action", render: (r) => <code className="text-xs">{r.action}</code> },
              { key: "entity", label: "Entity", render: (r) => r.entity_type ? `${r.entity_type} ${r.entity_id ?? ""}` : "—" },
              { key: "ip", label: "IP (masked)" },
              { key: "details", label: "Details", render: (r) => <code className="block max-w-md truncate text-[11px]">{r.details ? JSON.stringify(r.details) : ""}</code> },
            ]} />
          )}
        </Async>
      </Card>
    </div>
  );
}
