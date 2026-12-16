import { useState } from "react";
import { Link } from "react-router-dom";
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Legend, Line, ComposedChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Play, Radio, Square } from "lucide-react";
import { api } from "../lib/api";
import { fmtNum, useApi } from "../lib/hooks";
import { useAuth } from "../lib/auth";
import { useLiveAlerts } from "../lib/live";
import { Async, Badge, Button, Card, DemoBanner, Field, inputCls, PageHeader, Stat } from "../components/ui";
import { money, RISK_COLORS, RiskBadge } from "../components/risk";

const pct = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(1)}%`);

export default function Overview() {
  const [hours, setHours] = useState(48);
  const { data, loading, error, reload } = useApi<any>(`/dashboard/overview?hours=${hours}`, 10000);
  const sim = useApi<any>("/simulator", 5000);
  const live = useLiveAlerts(15);
  const { hasRole } = useAuth();
  const [rate, setRate] = useState(3);
  const [fraud, setFraud] = useState(0.08);
  const [busy, setBusy] = useState(false);

  const toggleSim = async () => {
    setBusy(true);
    try {
      if (sim.data?.running) await api("/simulator/stop", { method: "POST" });
      else await api("/simulator/start", { method: "POST", json: { rate_per_sec: rate, fraud_ratio: fraud } });
      await sim.reload();
    } finally { setBusy(false); }
  };

  return (
    <div>
      <PageHeader
        title="Risk overview"
        subtitle="Live transaction monitoring, detection performance and case outcomes"
        actions={
          <select aria-label="Window" className={inputCls + " w-36"} value={hours} onChange={(e) => setHours(Number(e.target.value))}>
            {[6, 24, 48, 168].map((h) => <option key={h} value={h}>Last {h < 48 ? `${h}h` : `${h / 24}d`}</option>)}
          </select>
        }
      />
      <Async loading={loading} error={error} data={data} onRetry={reload}>
        {(d) => (
          <div className="space-y-6">
            <DemoBanner>
              Data provenance: {pct(d.data_provenance.synthetic_share)} of transactions in this window are <b>synthetic</b>. {d.data_provenance.note} Scores are decision support, never proof of fraud.
            </DemoBanner>
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
              <Stat label="Transactions" value={fmtNum(d.kpis.transactions)} />
              <Stat label="Volume" value={fmtNum(d.kpis.volume)} hint="mixed currencies" />
              <Stat label="Alerts" value={fmtNum(d.kpis.alerts)} tone="warn" />
              <Stat label="Open alerts" value={fmtNum(d.kpis.open_alerts)} tone={d.kpis.open_alerts ? "bad" : "good"} />
              <Stat label="High risk" value={fmtNum(d.kpis.high_risk)} tone="bad" />
              <Stat label="Latency p50" value={d.kpis.latency_p50_ms ? `${d.kpis.latency_p50_ms} ms` : "—"} />
              <Stat label="Latency p95" value={d.kpis.latency_p95_ms ? `${d.kpis.latency_p95_ms} ms` : "—"} />
              <Stat label="Dead letters" value={fmtNum(d.kpis.dead_letters)} tone={d.kpis.dead_letters ? "warn" : "good"} />
            </div>

            <div className="grid gap-4 lg:grid-cols-3">
              <Card title="Transaction volume & alerts per hour" className="lg:col-span-2">
                <div className="h-64">
                  <ResponsiveContainer>
                    <ComposedChart data={d.trend.map((t: any) => ({ ...t, hour: t.hour.slice(5, 13).replace("T", " ") + "h" }))}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis dataKey="hour" fontSize={11} minTickGap={24} />
                      <YAxis yAxisId="l" fontSize={11} />
                      <YAxis yAxisId="r" orientation="right" fontSize={11} />
                      <Tooltip />
                      <Legend />
                      <Area yAxisId="l" type="monotone" dataKey="transactions" fill="#d1fae5" stroke="#059669" name="Transactions" />
                      <Line yAxisId="r" type="monotone" dataKey="alerts" stroke="#e11d48" dot={false} name="Alerts" />
                    </ComposedChart>
                  </ResponsiveContainer>
                </div>
              </Card>
              <Card title={<span className="flex items-center gap-2"><Radio className={`h-4 w-4 ${live.connected ? "text-emerald-500" : "text-slate-300"}`} />Live alerts</span>} actions={<Badge tone={live.connected ? "green" : "slate"}>{live.connected ? "streaming" : "connecting"}</Badge>}>
                {live.alerts.length === 0 ? (
                  <p className="py-8 text-center text-xs text-slate-500">New alerts appear here in real time (Server-Sent Events). Start the simulator to see them arrive.</p>
                ) : (
                  <ul className="max-h-64 space-y-2 overflow-y-auto">
                    {live.alerts.map((a) => (
                      <li key={a.id} className="rounded-lg border border-slate-100 p-2 text-xs">
                        <div className="flex items-center justify-between gap-2">
                          <Link to={`/transactions/${a.transaction_id}`} className="truncate font-medium text-brand-700 hover:underline">{a.merchant} · {money(a.amount, a.currency)}</Link>
                          <RiskBadge category={a.risk_category} score={a.risk_score} />
                        </div>
                        <div className="mt-1 truncate text-slate-500">{a.customer_id} — {a.reasons.join(", ")}</div>
                      </li>
                    ))}
                  </ul>
                )}
              </Card>
            </div>

            <div className="grid gap-4 lg:grid-cols-3">
              <Card title="Detection performance">
                <p className="mb-3 text-xs text-slate-500">Based on: {d.detection.source} ({fmtNum(d.detection.labelled_transactions)} labelled)</p>
                <div className="grid grid-cols-2 gap-3 text-sm">
                  <div><div className="text-xs text-slate-500">Detection rate (recall)</div><div className="text-xl font-semibold">{pct(d.detection.detection_rate)}</div></div>
                  <div><div className="text-xs text-slate-500">False-positive rate</div><div className="text-xl font-semibold">{pct(d.detection.false_positive_rate)}</div></div>
                  <div><div className="text-xs text-slate-500">Alert precision</div><div className="text-xl font-semibold">{pct(d.detection.alert_precision)}</div></div>
                  <div><div className="text-xs text-slate-500">Missed (FN)</div><div className="text-xl font-semibold">{d.detection.confusion.fn}</div></div>
                </div>
                <h4 className="mb-1 mt-4 text-xs font-semibold text-slate-700">Analyst-confirmed outcomes</h4>
                <div className="text-xs text-slate-600">
                  {d.cases.confirmed_fraud} confirmed fraud · {d.cases.false_positive} false positives · precision {pct(d.cases.analyst_precision)} · avg resolution {d.cases.avg_resolution_hours ?? "—"} h
                </div>
              </Card>
              <Card title="Risk score distribution">
                <div className="h-56">
                  <ResponsiveContainer>
                    <BarChart data={d.risk_distribution}>
                      <XAxis dataKey="bucket" fontSize={10} />
                      <YAxis scale="sqrt" fontSize={11} />
                      <Tooltip />
                      <Bar dataKey="count" name="Transactions">
                        {d.risk_distribution.map((_: any, i: number) => <Cell key={i} fill={i >= 8 ? RISK_COLORS.critical : i >= 6 ? RISK_COLORS.high : i >= 3 ? RISK_COLORS.medium : RISK_COLORS.low} />)}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </div>
                <p className="text-[11px] text-slate-400">Square-root scale so the rare high-risk tail stays visible.</p>
              </Card>
              <Card title="Channels">
                <div className="h-56">
                  <ResponsiveContainer>
                    <BarChart data={d.channels} layout="vertical">
                      <XAxis type="number" fontSize={11} />
                      <YAxis type="category" dataKey="channel" fontSize={11} width={60} />
                      <Tooltip />
                      <Bar dataKey="count" fill="#059669" name="Transactions" />
                      <Bar dataKey="alerts" fill="#e11d48" name="Alerts" />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </Card>
            </div>

            <div className="grid gap-4 lg:grid-cols-3">
              <Card title="Merchant categories by alert rate" className="lg:col-span-2">
                <div className="h-64">
                  <ResponsiveContainer>
                    <BarChart data={d.merchant_categories.slice(0, 12)}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis dataKey="category" fontSize={10} interval={0} angle={-25} textAnchor="end" height={60} />
                      <YAxis fontSize={11} tickFormatter={(v) => `${(v * 100).toFixed(0)}%`} />
                      <Tooltip formatter={(v: any, n: any) => (n === "Alert rate" ? `${(v * 100).toFixed(1)}%` : v)} />
                      <Bar dataKey="alert_rate" fill="#f97316" name="Alert rate" />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </Card>
              <Card title="Synthetic stream simulator">
                <p className="mb-3 text-xs text-slate-500">Generates labelled synthetic transactions ({sim.data?.target === "kafka" ? "published to Kafka" : "scored inline"}). Use this to demo the live pipeline.</p>
                <div className="space-y-3">
                  <Field label={`Rate: ${rate}/sec`}><input aria-label="Rate" type="range" min={0.5} max={20} step={0.5} value={rate} onChange={(e) => setRate(Number(e.target.value))} className="w-full" /></Field>
                  <Field label={`Fraud scenario ratio: ${(fraud * 100).toFixed(0)}%`}><input aria-label="Fraud ratio" type="range" min={0} max={0.3} step={0.01} value={fraud} onChange={(e) => setFraud(Number(e.target.value))} className="w-full" /></Field>
                  <Button onClick={toggleSim} loading={busy} disabled={!hasRole("admin", "analyst")} variant={sim.data?.running ? "danger" : "primary"} className="w-full">
                    {sim.data?.running ? <><Square className="h-4 w-4" /> Stop simulator</> : <><Play className="h-4 w-4" /> Start simulator</>}
                  </Button>
                  {sim.data && <div className="text-xs text-slate-500">Status: {sim.data.running ? "running" : "stopped"} · sent {fmtNum(sim.data.sent)}</div>}
                </div>
              </Card>
            </div>
          </div>
        )}
      </Async>
    </div>
  );
}
