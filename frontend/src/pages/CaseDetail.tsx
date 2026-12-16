import { useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Download, Paperclip } from "lucide-react";
import { api, download, upload } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate, useApi } from "../lib/hooks";
import { Async, Badge, Button, Card, ErrorBox, Field, inputCls, PageHeader, statusTone } from "../components/ui";
import { money, RiskBadge } from "../components/risk";

export default function CaseDetail() {
  const { id } = useParams();
  const { data, loading, error, reload } = useApi<any>(`/cases/${id}`);
  const users = useApi<any[]>("/users");
  const { hasRole } = useAuth();
  const canEdit = hasRole("admin", "analyst");
  const [note, setNote] = useState("");
  const [target, setTarget] = useState("");
  const [resolution, setResolution] = useState("confirmed_fraud");
  const [resNotes, setResNotes] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const act = async (fn: () => Promise<any>) => {
    setBusy(true); setErr(null);
    try { await fn(); await reload(true); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const transition = () => act(async () => {
    const closing = target === "resolved" || target === "false_positive";
    await api(`/cases/${id}`, { method: "PATCH", json: { status: target, ...(closing ? { resolution: target === "false_positive" ? "not_fraud" : resolution, resolution_notes: resNotes } : {}) } });
    setTarget(""); setResNotes("");
  });

  return (
    <Async loading={loading} error={error} data={data} onRetry={reload}>
      {(c) => {
        const closing = target === "resolved" || target === "false_positive";
        return (
          <div className="space-y-4">
            <PageHeader title={`Case #${c.id}`} subtitle={c.title} actions={<><Badge tone={statusTone(c.status)}>{c.status.replace("_", " ")}</Badge><Badge>{c.priority}</Badge></>} />
            {err && <ErrorBox error={err} />}
            <div className="grid gap-4 lg:grid-cols-3">
              <div className="space-y-4 lg:col-span-2">
                <Card title={`Linked alerts (${c.alerts.length})`}>
                  <ul className="divide-y">
                    {c.alerts.map((a: any) => (
                      <li key={a.id} className="py-2 text-sm">
                        <div className="flex items-center justify-between">
                          <Link className="font-medium text-brand-700 hover:underline" to={`/transactions/${a.transaction.transaction_id}`}>{a.transaction.merchant} · {money(a.transaction.amount, a.transaction.currency)}</Link>
                          <RiskBadge category={a.risk_category} score={a.risk_score} />
                        </div>
                        <div className="text-xs text-slate-500">{fmtDate(a.transaction.timestamp)} · {a.transaction.channel} · {a.transaction.country}</div>
                        <ul className="mt-1 text-xs text-slate-600">{a.reasons.map((r: any) => <li key={r.code}>• {r.detail}</li>)}</ul>
                      </li>
                    ))}
                  </ul>
                </Card>
                <Card title="Investigation notes">
                  <ul className="space-y-3">
                    {c.notes.map((n: any) => (
                      <li key={n.id} className="rounded-lg bg-slate-50 p-3 text-sm">
                        <div className="mb-1 text-xs text-slate-500">{n.author} · {fmtDate(n.created_at)}</div>
                        <div className="whitespace-pre-wrap">{n.body}</div>
                      </li>
                    ))}
                    {c.notes.length === 0 && <li className="text-sm text-slate-500">No notes yet.</li>}
                  </ul>
                  {canEdit && (
                    <div className="mt-3 flex gap-2">
                      <textarea aria-label="New note" className={inputCls} rows={2} placeholder="Add a note…" value={note} onChange={(e) => setNote(e.target.value)} />
                      <Button disabled={!note.trim()} loading={busy} onClick={() => act(async () => { await api(`/cases/${id}/notes`, { method: "POST", json: { body: note } }); setNote(""); })}>Add</Button>
                    </div>
                  )}
                </Card>
                <Card title="Evidence attachments" actions={canEdit && <>
                  <input ref={fileRef} type="file" className="hidden" accept=".pdf,.png,.jpg,.jpeg,.txt,.csv" onChange={(e) => { const f = e.target.files?.[0]; if (f) act(() => upload(`/cases/${id}/attachments`, f)); e.target.value = ""; }} />
                  <Button size="sm" variant="secondary" onClick={() => fileRef.current?.click()}><Paperclip className="h-3 w-3" /> Upload</Button>
                </>}>
                  {c.attachments.length === 0 ? <p className="text-sm text-slate-500">No evidence attached. Allowed: PDF, PNG, JPG, TXT, CSV (max 10 MB, content-checked).</p> : (
                    <ul className="divide-y text-sm">
                      {c.attachments.map((a: any) => (
                        <li key={a.id} className="flex items-center justify-between py-2">
                          <div><div className="font-medium">{a.filename}</div><div className="text-xs text-slate-500">{(a.size_bytes / 1024).toFixed(1)} KB · {a.uploaded_by} · sha256 {a.sha256.slice(0, 12)}…</div></div>
                          <Button size="sm" variant="ghost" onClick={() => download(`/attachments/${a.id}`, a.filename)}><Download className="h-4 w-4" /></Button>
                        </li>
                      ))}
                    </ul>
                  )}
                </Card>
              </div>
              <div className="space-y-4">
                <Card title="Case details">
                  <dl className="space-y-2 text-sm">
                    <div className="flex justify-between"><dt className="text-slate-500">Customer</dt><dd>{c.customer_id}</dd></div>
                    <div className="flex justify-between"><dt className="text-slate-500">Created by</dt><dd>{c.created_by_name}</dd></div>
                    <div className="flex justify-between"><dt className="text-slate-500">Opened</dt><dd>{fmtDate(c.created_at)}</dd></div>
                    {c.resolution && <div className="flex justify-between"><dt className="text-slate-500">Resolution</dt><dd>{c.resolution.replace("_", " ")} ({c.decided_by_name})</dd></div>}
                    {c.resolution_notes && <div className="rounded bg-slate-50 p-2 text-xs">{c.resolution_notes}</div>}
                  </dl>
                  {canEdit && (
                    <div className="mt-4 space-y-3 border-t pt-4">
                      <Field label="Assignee">
                        <select className={inputCls} value={c.assigned_to || ""} onChange={(e) => act(() => api(`/cases/${id}`, { method: "PATCH", json: { assigned_to: Number(e.target.value) } }))}>
                          {(users.data || []).filter((u) => ["analyst", "admin"].includes(u.role)).map((u) => <option key={u.id} value={u.id}>{u.full_name}</option>)}
                        </select>
                      </Field>
                      <Field label="Priority">
                        <select className={inputCls} value={c.priority} onChange={(e) => act(() => api(`/cases/${id}`, { method: "PATCH", json: { priority: e.target.value } }))}>
                          {["low", "medium", "high", "critical"].map((p) => <option key={p}>{p}</option>)}
                        </select>
                      </Field>
                      <Field label="Move to">
                        <select aria-label="Next status" className={inputCls} value={target} onChange={(e) => setTarget(e.target.value)}>
                          <option value="">Choose…</option>
                          {c.allowed_transitions.map((s: string) => <option key={s} value={s}>{s.replace("_", " ")}</option>)}
                        </select>
                      </Field>
                      {closing && (
                        <div className="space-y-2 rounded-lg border border-amber-200 bg-amber-50 p-3">
                          <p className="text-xs text-amber-800">This is a human decision. Record the outcome and your rationale; it is kept in the audit trail.</p>
                          {target === "resolved" && (
                            <select aria-label="Resolution" className={inputCls} value={resolution} onChange={(e) => setResolution(e.target.value)}>
                              <option value="confirmed_fraud">Confirmed fraud</option><option value="not_fraud">Not fraud</option><option value="inconclusive">Inconclusive</option>
                            </select>
                          )}
                          <textarea aria-label="Resolution notes" className={inputCls} rows={3} placeholder="Rationale (required)" value={resNotes} onChange={(e) => setResNotes(e.target.value)} />
                        </div>
                      )}
                      <Button className="w-full" disabled={!target || (closing && !resNotes.trim())} loading={busy} onClick={transition}>Update status</Button>
                    </div>
                  )}
                </Card>
                <Card title="Audit trail">
                  <ol className="space-y-2 text-xs">
                    {c.audit_trail.map((e: any, i: number) => (
                      <li key={i} className="border-l-2 border-slate-200 pl-2">
                        <div className="font-medium">{e.action} · {e.user || "system"}</div>
                        <div className="text-slate-500">{fmtDate(e.created_at)}</div>
                        {e.details && <code className="block truncate text-[10px] text-slate-400">{JSON.stringify(e.details)}</code>}
                      </li>
                    ))}
                  </ol>
                </Card>
              </div>
            </div>
          </div>
        );
      }}
    </Async>
  );
}
