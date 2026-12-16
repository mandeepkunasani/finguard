import { Link, useParams } from "react-router-dom";
import { fmtDate, useApi } from "../lib/hooks";
import { Async, Badge, Card, PageHeader, Table, statusTone } from "../components/ui";
import { money, RiskBadge, ScoreBar, SyntheticTag } from "../components/risk";

export default function TransactionDetail() {
  const { id } = useParams();
  const { data, loading, error, reload } = useApi<any>(`/transactions/${id}`);
  const rel = useApi<any>(`/transactions/${id}/related`);
  return (
    <Async loading={loading} error={error} data={data} onRetry={reload}>
      {(t) => (
        <div className="space-y-4">
          <PageHeader
            title={`${t.merchant} — ${money(t.amount, t.currency)}`}
            subtitle={<span className="flex flex-wrap items-center gap-2"><code className="text-xs">{t.transaction_id}</code><SyntheticTag synthetic={t.is_synthetic} /><Badge>{t.source}</Badge>{t.scenario && <Badge tone="violet">scenario: {t.scenario}</Badge>}</span>}
            actions={<RiskBadge category={t.risk_category} score={t.risk_score} />}
          />
          <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-600">
            The risk score is an automated indicator to prioritise review. It is not evidence or proof that anyone committed fraud.
          </div>
          <div className="grid gap-4 lg:grid-cols-3">
            <Card title="Risk assessment" className="lg:col-span-2">
              <div className="grid gap-4 md:grid-cols-2">
                <div className="space-y-3">
                  <ScoreBar label="Final risk score" value={t.risk_score} />
                  <ScoreBar label="Calibrated ML probability" value={t.ml_probability} />
                  <ScoreBar label="Rule score" value={t.rule_score} />
                  <ScoreBar label="Anomaly score" value={t.anomaly_score} />
                  <div className="text-xs text-slate-500">Model: {t.model_version} · processed in {t.processing_ms} ms</div>
                </div>
                <div>
                  <h4 className="mb-2 text-xs font-semibold uppercase text-slate-500">Score composition</h4>
                  <ul className="space-y-1 text-sm">
                    {Object.entries(t.score_components || {}).filter(([k]) => k !== "note").map(([k, v]: any) => (
                      <li key={k} className="flex justify-between"><span className="capitalize">{k}</span><span className="tabular-nums text-slate-600">weight {v.weight} × {v.value}</span></li>
                    ))}
                  </ul>
                  {t.score_components?.note && <p className="mt-2 text-xs text-amber-700">{t.score_components.note}</p>}
                  {t.top_features?.length > 0 && (
                    <>
                      <h4 className="mb-1 mt-4 text-xs font-semibold uppercase text-slate-500">Most unusual features vs. training data</h4>
                      <ul className="text-xs text-slate-600">{t.top_features.map((f: any) => <li key={f.feature}>• {f.label}: {f.value} ({f.deviation}σ above typical)</li>)}</ul>
                    </>
                  )}
                </div>
              </div>
              <h4 className="mb-2 mt-5 text-xs font-semibold uppercase text-slate-500">Reasons</h4>
              {t.reasons.length === 0 ? <p className="text-sm text-slate-500">No rule or model signals fired.</p> : (
                <ul className="space-y-2">
                  {t.reasons.map((r: any, i: number) => (
                    <li key={i} className="rounded-lg border border-slate-100 p-2 text-sm">
                      <div className="flex items-center gap-2"><Badge tone={r.source === "rule" ? "amber" : r.source === "model" ? "blue" : "violet"}>{r.source}</Badge><span className="font-medium">{r.title}</span><span className="text-xs text-slate-400">{r.code} · w={r.weight}</span></div>
                      <div className="mt-1 text-xs text-slate-600">{r.detail}</div>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
            <Card title="Details">
              <dl className="grid grid-cols-2 gap-x-3 gap-y-2 text-xs">
                {[["Customer", t.customer_id], ["Account", t.account_id], ["Timestamp", fmtDate(t.timestamp)], ["Channel", t.channel], ["Category", t.merchant_category], ["Status", t.status], ["Country / city", `${t.country || "—"} / ${t.city || "—"}`], ["Device", t.device_id], ["IP (masked)", t.ip_address], ["Payment token", t.payment_token], ["Ground-truth label", t.label === null ? "unknown" : t.label ? "fraud (synthetic)" : "legit (synthetic)"]].map(([k, v]) => (
                  <div key={k as string} className="col-span-2 flex justify-between gap-2 border-b border-slate-50 pb-1"><dt className="text-slate-500">{k}</dt><dd className="truncate text-right font-medium text-slate-700">{v ?? "—"}</dd></div>
                ))}
              </dl>
              {t.alerts.length > 0 && <div className="mt-3 text-xs">Alerts: {t.alerts.map((a: any) => <span key={a.id} className="mr-2"><Badge tone={statusTone(a.status)}>#{a.id} {a.status}</Badge>{a.case_id && <Link to={`/cases/${a.case_id}`} className="ml-1 text-brand-700">case #{a.case_id}</Link>}</span>)}</div>}
            </Card>
          </div>
          <Card title="Engineered features">
            <div className="grid grid-cols-2 gap-2 text-xs md:grid-cols-4">
              {Object.entries(t.features || {}).map(([k, v]: any) => <div key={k} className="flex justify-between rounded bg-slate-50 px-2 py-1"><span className="text-slate-500">{k}</span><span className="tabular-nums">{typeof v === "number" ? Number(v.toFixed(3)) : String(v)}</span></div>)}
            </div>
          </Card>
          <Card title="Related activity on this account">
            <Async loading={rel.loading} error={rel.error} data={rel.data}>
              {(r) => (
                <>
                  <Table rows={r.account_history} empty="No prior history" columns={[
                    { key: "timestamp", label: "Time", render: (x) => fmtDate(x.timestamp) },
                    { key: "merchant", label: "Merchant", render: (x) => <Link className="text-brand-700 hover:underline" to={`/transactions/${x.transaction_id}`}>{x.merchant}</Link> },
                    { key: "amount", label: "Amount", render: (x) => money(x.amount, x.currency) },
                    { key: "channel", label: "Channel" }, { key: "country", label: "Country" }, { key: "status", label: "Status" },
                    { key: "risk", label: "Risk", render: (x) => <RiskBadge category={x.risk_category} score={x.risk_score} /> },
                  ]} />
                  {r.shared_device.length > 0 && <p className="mt-3 text-xs text-amber-700">This device was also used by {new Set(r.shared_device.map((x: any) => x.account_id)).size} other account(s).</p>}
                </>
              )}
            </Async>
          </Card>
        </div>
      )}
    </Async>
  );
}
