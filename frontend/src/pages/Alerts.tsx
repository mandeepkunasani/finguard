import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate, useApi } from "../lib/hooks";
import { useLiveAlerts } from "../lib/live";
import { Async, Badge, Button, Card, Empty, ErrorBox, Field, inputCls, Modal, PageHeader, statusTone } from "../components/ui";
import { money, RiskBadge, SyntheticTag } from "../components/risk";

export default function Alerts() {
  const [status, setStatus] = useState("open");
  const [category, setCategory] = useState("");
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const params = new URLSearchParams({ status, size: "100" });
  if (category) params.set("category", category);
  if (query) params.set("q", query);
  const { data, loading, error, reload } = useApi<any>(`/alerts?${params}`);
  const users = useApi<any[]>("/users");
  const live = useLiveAlerts(1);
  const { hasRole } = useAuth();
  const canAct = hasRole("admin", "analyst");
  const [sel, setSel] = useState<number[]>([]);
  const [modal, setModal] = useState(false);
  const [form, setForm] = useState({ priority: "medium", assigned_to: "", note: "" });
  const [err, setErr] = useState<string | null>(null);
  const nav = useNavigate();

  useEffect(() => { if (live.alerts.length) reload(true); }, [live.alerts, reload]);

  const toggle = (id: number) => setSel((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  const ack = async (id: number, st: string) => { await api(`/alerts/${id}`, { method: "PATCH", json: { status: st } }); reload(true); };
  const createCase = async () => {
    setErr(null);
    try {
      const c = await api<any>("/cases", { method: "POST", json: { alert_ids: sel, priority: form.priority, assigned_to: form.assigned_to ? Number(form.assigned_to) : null, note: form.note || null } });
      nav(`/cases/${c.id}`);
    } catch (e: any) { setErr(e.message); }
  };

  return (
    <div>
      <PageHeader
        title="Alert queue"
        subtitle={<>Live queue of transactions the scoring engine flagged for human review. <Badge tone={live.connected ? "green" : "slate"}>{live.connected ? "live" : "offline"}</Badge></>}
        actions={canAct && <Button disabled={!sel.length} onClick={() => setModal(true)}>Create case ({sel.length})</Button>}
      />
      <Card>
        <form className="mb-4 flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); setQuery(q); }}>
          <select aria-label="Status" className={inputCls + " w-40"} value={status} onChange={(e) => setStatus(e.target.value)}>
            {["open", "acknowledged", "in_case", "closed", "all"].map((s) => <option key={s}>{s}</option>)}
          </select>
          <select aria-label="Risk" className={inputCls + " w-40"} value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="">All risk levels</option>
            <option value="critical">Critical</option>
            <option value="high,critical">High + critical</option>
            <option value="high">High</option>
            <option value="medium">Medium</option>
          </select>
          <input aria-label="Search alerts" className={inputCls + " w-64"} placeholder="Transaction, customer or merchant" value={q} onChange={(e) => setQ(e.target.value)} />
          <Button type="submit" variant="secondary">Filter</Button>
        </form>
        <Async loading={loading} error={error} data={data} onRetry={reload}>
          {(d) => d.items.length === 0 ? <Empty title="No alerts match" hint="Try another status, or start the simulator on the Overview page." /> : (
            <div className="overflow-x-auto">
              <div className="mb-2 text-xs text-slate-500">{d.total} alerts</div>
              <table className="min-w-full text-sm">
                <thead><tr className="border-b text-left text-xs uppercase text-slate-500">
                  {canAct && <th className="px-2 py-2" />}<th className="px-2 py-2">Risk</th><th className="px-2 py-2">Transaction</th><th className="px-2 py-2">Customer</th><th className="px-2 py-2">Amount</th><th className="px-2 py-2">Why flagged</th><th className="px-2 py-2">Status</th><th className="px-2 py-2">Raised</th>{canAct && <th />}
                </tr></thead>
                <tbody>
                  {d.items.map((a: any) => (
                    <tr key={a.id} className="border-b border-slate-100 align-top hover:bg-slate-50">
                      {canAct && <td className="px-2 py-2"><input aria-label={`Select alert ${a.id}`} type="checkbox" disabled={!!a.case_id} checked={sel.includes(a.id)} onChange={() => toggle(a.id)} /></td>}
                      <td className="px-2 py-2"><RiskBadge category={a.risk_category} score={a.risk_score} /></td>
                      <td className="px-2 py-2">
                        <Link className="font-medium text-brand-700 hover:underline" to={`/transactions/${a.transaction.transaction_id}`}>{a.transaction.merchant}</Link>
                        <div className="text-xs text-slate-400">{a.transaction.transaction_id.slice(0, 18)}… <SyntheticTag synthetic={a.transaction.is_synthetic} /></div>
                      </td>
                      <td className="px-2 py-2 text-xs">{a.transaction.customer_id}<div className="text-slate-400">{a.transaction.channel} · {a.transaction.country}</div></td>
                      <td className="whitespace-nowrap px-2 py-2 tabular-nums">{money(a.transaction.amount, a.transaction.currency)}</td>
                      <td className="max-w-sm px-2 py-2 text-xs text-slate-600">{a.reasons.slice(0, 3).map((r: any) => <div key={r.code}>• {r.title}</div>)}</td>
                      <td className="px-2 py-2"><Badge tone={statusTone(a.status)}>{a.status}</Badge>{a.case_id && <Link to={`/cases/${a.case_id}`} className="ml-1 text-xs text-brand-700">#{a.case_id}</Link>}</td>
                      <td className="whitespace-nowrap px-2 py-2 text-xs text-slate-500">{fmtDate(a.created_at)}</td>
                      {canAct && <td className="px-2 py-2">{a.status === "open" && <Button size="sm" variant="ghost" onClick={() => ack(a.id, "acknowledged")}>Ack</Button>}</td>}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Async>
      </Card>
      <Modal open={modal} onClose={() => setModal(false)} title={`Create case from ${sel.length} alert(s)`}>
        <div className="space-y-3">
          <Field label="Priority"><select className={inputCls} value={form.priority} onChange={(e) => setForm({ ...form, priority: e.target.value })}>{["low", "medium", "high", "critical"].map((p) => <option key={p}>{p}</option>)}</select></Field>
          <Field label="Assign to"><select className={inputCls} value={form.assigned_to} onChange={(e) => setForm({ ...form, assigned_to: e.target.value })}>
            <option value="">Me</option>{(users.data || []).filter((u) => ["analyst", "admin"].includes(u.role)).map((u) => <option key={u.id} value={u.id}>{u.full_name}</option>)}
          </select></Field>
          <Field label="Opening note"><textarea className={inputCls} rows={3} value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} /></Field>
          {err && <ErrorBox error={err} />}
          <p className="text-xs text-slate-500">A case records an investigation. Any decision about fraud must be made by an authorised analyst after review.</p>
          <Button onClick={createCase} className="w-full">Create case</Button>
        </div>
      </Modal>
    </div>
  );
}
