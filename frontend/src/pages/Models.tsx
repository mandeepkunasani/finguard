import { useRef, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, upload } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate, useApi } from "../lib/hooks";
import { Async, Badge, Button, Card, DemoBanner, ErrorBox, PageHeader, Table, statusTone } from "../components/ui";

const ALGOS = ["logistic_regression", "random_forest", "xgboost", "isolation_forest"];
const f = (v: any) => (v === null || v === undefined ? "—" : Number(v).toFixed(3));

export default function Models() {
  const models = useApi<any[]>("/ml/models");
  const datasets = useApi<any[]>("/ml/datasets");
  const jobs = useApi<any[]>("/ml/jobs", 4000);
  const drift = useApi<any>("/ml/monitoring?hours=48");
  const { hasRole } = useAuth();
  const canManage = hasRole("admin", "risk_manager");
  const [sel, setSel] = useState<any>(null);
  const [dsId, setDsId] = useState<string>("");
  const [algos, setAlgos] = useState<string[]>(ALGOS);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const act = async (fn: () => Promise<any>) => {
    setErr(null); setBusy(true);
    try { await fn(); models.reload(true); datasets.reload(true); jobs.reload(true); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const classifiers = (models.data || []).filter((m) => m.kind === "classifier");
  const latest: Record<string, any> = {};
  (models.data || []).forEach((m) => { if (!latest[m.algorithm] || m.stage === "production") latest[m.algorithm] = m; });
  const chart = Object.values(latest).map((m: any) => ({ name: m.name, "PR-AUC": m.metrics.pr_auc, Precision: m.metrics.precision, Recall: m.metrics.recall, F1: m.metrics.f1 }));

  return (
    <div className="space-y-4">
      <PageHeader title="ML model management" subtitle="Training, evaluation, versioning, promotion and drift monitoring. Experiments are tracked in MLflow when configured." />
      <DemoBanner>Bundled models are trained on synthetic transactions. Synthetic fraud patterns are cleaner than real fraud, so these metrics are optimistic; expect lower precision/recall on real data. Fraud is rare, so read precision-recall metrics (PR-AUC) rather than accuracy.</DemoBanner>
      {err && <ErrorBox error={err} />}
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Model comparison (latest / production per algorithm)" className="lg:col-span-2">
          <div className="h-64">
            <ResponsiveContainer>
              <BarChart data={chart}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="name" fontSize={11} />
                <YAxis domain={[0, 1]} fontSize={11} />
                <Tooltip />
                <Legend />
                <Bar dataKey="PR-AUC" fill="#059669" />
                <Bar dataKey="Precision" fill="#0ea5e9" />
                <Bar dataKey="Recall" fill="#f59e0b" />
                <Bar dataKey="F1" fill="#8b5cf6" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Card>
        <Card title="Train new models">
          {canManage ? (
            <div className="space-y-3 text-sm">
              <select aria-label="Dataset" className="w-full rounded-lg border border-slate-300 px-3 py-2" value={dsId} onChange={(e) => setDsId(e.target.value)}>
                <option value="">Choose dataset…</option>
                {(datasets.data || []).map((d) => <option key={d.id} value={d.id}>#{d.id} {d.name}</option>)}
              </select>
              <div className="grid grid-cols-2 gap-1">
                {ALGOS.map((a) => <label key={a} className="flex items-center gap-1 text-xs"><input type="checkbox" checked={algos.includes(a)} onChange={() => setAlgos((s) => (s.includes(a) ? s.filter((x) => x !== a) : [...s, a]))} />{a}</label>)}
              </div>
              <Button className="w-full" disabled={!dsId || !algos.length} loading={busy} onClick={() => act(() => api("/ml/train", { method: "POST", json: { dataset_id: Number(dsId), algorithms: algos } }))}>Start training job</Button>
              <div className="flex gap-2">
                <Button size="sm" variant="secondary" onClick={() => act(() => api("/ml/datasets/synthetic", { method: "POST", json: { rows: 20000, fraud_ratio: 0.02 } }))}>+ Synthetic dataset</Button>
                <input ref={fileRef} type="file" accept=".csv" className="hidden" onChange={(e) => { const fl = e.target.files?.[0]; if (fl) act(() => upload("/ml/datasets/upload", fl)); e.target.value = ""; }} />
                <Button size="sm" variant="secondary" onClick={() => fileRef.current?.click()}>Upload labelled CSV</Button>
              </div>
              <p className="text-[11px] text-slate-500">CSV needs: transaction_id, account_id, amount, timestamp, merchant, channel, label. Data is split chronologically (70/10/20) to avoid leakage.</p>
            </div>
          ) : <p className="text-sm text-slate-500">Risk managers and admins can train and promote models.</p>}
          <h4 className="mb-1 mt-4 text-xs font-semibold uppercase text-slate-500">Recent jobs</h4>
          <ul className="space-y-1 text-xs">
            {(jobs.data || []).slice(0, 5).map((j) => <li key={j.id} className="flex justify-between"><span>#{j.id} {j.algorithms.join(", ")}</span><Badge tone={statusTone(j.status)}>{j.status}</Badge></li>)}
          </ul>
        </Card>
      </div>

      <Card title="Model registry">
        <Async loading={models.loading} error={models.error} data={models.data} onRetry={models.reload}>
          {(rows) => (
            <Table rows={rows} onRowClick={setSel} columns={[
              { key: "name", label: "Version", render: (m) => <span className="font-medium">{m.name}</span> },
              { key: "kind", label: "Kind" },
              { key: "stage", label: "Stage", render: (m) => <Badge tone={statusTone(m.stage)}>{m.stage}</Badge> },
              { key: "pr", label: "PR-AUC", render: (m) => f(m.metrics.pr_auc) },
              { key: "roc", label: "ROC-AUC", render: (m) => f(m.metrics.roc_auc) },
              { key: "p", label: "Precision", render: (m) => f(m.metrics.precision) },
              { key: "r", label: "Recall", render: (m) => f(m.metrics.recall) },
              { key: "b", label: "Brier", render: (m) => f(m.metrics.brier) },
              { key: "trained_at", label: "Trained", render: (m) => fmtDate(m.trained_at) },
              { key: "a", label: "", render: (m) => canManage && m.stage !== "production" ? <Button size="sm" variant="secondary" onClick={(e) => { e.stopPropagation(); act(() => api(`/ml/models/${m.id}/promote`, { method: "POST" })); }}>Promote</Button> : null },
            ]} />
          )}
        </Async>
        {canManage && (
          <div className="mt-3 flex gap-2">
            <Button size="sm" variant="secondary" onClick={() => act(() => api("/ml/models/rollback?kind=classifier", { method: "POST" }))}>Roll back classifier</Button>
            <Button size="sm" variant="secondary" onClick={() => act(() => api("/ml/models/rollback?kind=anomaly", { method: "POST" }))}>Roll back anomaly model</Button>
          </div>
        )}
        {classifiers.length === 0 && <p className="text-xs text-slate-500">No classifiers yet.</p>}
      </Card>

      {sel && (
        <Card title={`Evaluation report — ${sel.name}`} actions={<Button size="sm" variant="ghost" onClick={() => setSel(null)}>Close</Button>}>
          <div className="grid gap-4 md:grid-cols-3">
            <div>
              <h4 className="mb-2 text-xs font-semibold uppercase text-slate-500">Confusion matrix (test set, threshold {sel.metrics.threshold})</h4>
              <table className="text-sm">
                <tbody>
                  <tr><td /><td className="px-3 text-xs text-slate-500">Pred legit</td><td className="px-3 text-xs text-slate-500">Pred fraud</td></tr>
                  <tr><td className="pr-2 text-xs text-slate-500">Actual legit</td><td className="bg-emerald-50 px-3 py-2 text-center">{sel.metrics.confusion_matrix.tn}</td><td className="bg-amber-50 px-3 py-2 text-center">{sel.metrics.confusion_matrix.fp}</td></tr>
                  <tr><td className="pr-2 text-xs text-slate-500">Actual fraud</td><td className="bg-rose-50 px-3 py-2 text-center">{sel.metrics.confusion_matrix.fn}</td><td className="bg-emerald-50 px-3 py-2 text-center">{sel.metrics.confusion_matrix.tp}</td></tr>
                </tbody>
              </table>
              <p className="mt-2 text-xs text-slate-500">Base fraud rate in test: {(sel.metrics.base_rate * 100).toFixed(2)}% of {sel.metrics.test_rows} rows</p>
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold uppercase text-slate-500">Business impact</h4>
              <ul className="space-y-1 text-sm">
                <li>False positives: {sel.metrics.business_impact.false_positives} → review cost {sel.metrics.business_impact.false_positive_review_cost}</li>
                <li>Missed fraud: {sel.metrics.business_impact.false_negatives} txns, amount {sel.metrics.business_impact.missed_fraud_amount}</li>
              </ul>
              <p className="mt-2 text-[11px] text-slate-500">{sel.metrics.business_impact.note}</p>
              <h4 className="mb-1 mt-3 text-xs font-semibold uppercase text-slate-500">Split</h4>
              <p className="text-xs text-slate-600">{sel.metrics.split?.strategy}: train {sel.metrics.split?.train_rows}, test {sel.metrics.split?.test_rows}. Test period starts {sel.metrics.split?.test_period?.[0]?.slice(0, 16)}</p>
              {sel.mlflow_run_id && <p className="mt-1 text-xs">MLflow run: <code>{sel.mlflow_run_id}</code></p>}
              {sel.metrics.note && <p className="mt-1 text-xs text-slate-500">{sel.metrics.note}</p>}
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold uppercase text-slate-500">Top features</h4>
              <ul className="space-y-1 text-xs">
                {(sel.metrics.top_features || []).map((t: any) => <li key={t.feature} className="flex justify-between"><span>{t.feature}</span><span className="tabular-nums">{t.importance ?? t.coefficient}</span></li>)}
              </ul>
            </div>
          </div>
        </Card>
      )}

      <Card title="Data & prediction drift (last 48h vs. training)">
        <Async loading={drift.loading} error={drift.error} data={drift.data} onRetry={drift.reload}>
          {(d) => !d.available ? <p className="text-sm text-slate-500">{d.reason}</p> : (
            <div className="grid gap-4 md:grid-cols-3">
              <div className="md:col-span-2">
                <Table rows={d.features.slice(0, 10)} columns={[
                  { key: "feature", label: "Feature" }, { key: "psi", label: "PSI" },
                  { key: "reference_mean", label: "Train mean" }, { key: "recent_mean", label: "Recent mean" },
                  { key: "status", label: "Status", render: (r) => <Badge tone={r.status === "significant" ? "red" : r.status === "moderate" ? "amber" : "green"}>{r.status}</Badge> },
                ]} />
                <p className="mt-2 text-[11px] text-slate-500">{d.method}</p>
              </div>
              <div className="space-y-2 text-sm">
                <div><span className="text-slate-500">Model:</span> {d.model}</div>
                <div><span className="text-slate-500">Sample:</span> {d.sample_size} transactions</div>
                <div><span className="text-slate-500">Mean predicted probability:</span> {f(d.prediction.recent_mean_probability)}</div>
                <div><span className="text-slate-500">Training base rate:</span> {f(d.prediction.training_base_rate)}</div>
                <div><span className="text-slate-500">Flag rate at threshold:</span> {f(d.prediction.flag_rate_at_threshold)}</div>
              </div>
            </div>
          )}
        </Async>
      </Card>
    </div>
  );
}
