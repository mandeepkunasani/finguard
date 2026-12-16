import { useRef, useState } from "react";
import { api, upload } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate, useApi } from "../lib/hooks";
import { Async, Button, Card, ErrorBox, Field, inputCls, PageHeader, Table } from "../components/ui";

const SCENARIOS = ["high_value", "rapid_repeat", "unusual_time", "account_takeover", "card_testing", "merchant_anomaly"];
const SAMPLE = {
  transaction_id: "DEMO-" + Math.random().toString(36).slice(2, 10).toUpperCase(),
  customer_id: "SYN-C00001", account_id: "SYN-A00001", amount: 2499.0, currency: "USD", timestamp: new Date().toISOString(),
  merchant: "GadgetHub", merchant_category: "electronics", channel: "online", device_id: "dev-new-laptop", ip_address: "203.0.113.7",
  country: "SG", city: "Singapore", status: "approved", payment_token: "tok_syn_demo", is_synthetic: true,
};

export default function Ingestion() {
  const { hasRole } = useAuth();
  const canIngest = hasRole("admin", "analyst");
  const dlq = useApi<any>("/dead-letters");
  const [json, setJson] = useState(JSON.stringify(SAMPLE, null, 2));
  const [result, setResult] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [gen, setGen] = useState({ count: 300, fraud_ratio: 0.08, scenarios: [] as string[] });
  const fileRef = useRef<HTMLInputElement>(null);

  const run = async (fn: () => Promise<any>) => {
    setBusy(true); setErr(null); setResult(null);
    try { setResult(await fn()); dlq.reload(true); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };

  return (
    <div className="space-y-4">
      <PageHeader title="Transaction ingestion" subtitle="REST, CSV bulk upload, synthetic generation and Kafka. Invalid events are dead-lettered for review and replay." />
      {!canIngest && <ErrorBox error="Your role can view the dead-letter queue but cannot ingest data." />}
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="REST API — single event">
          <textarea aria-label="Transaction JSON" className={inputCls + " h-64 font-mono text-[11px]"} value={json} onChange={(e) => setJson(e.target.value)} />
          <div className="mt-2 flex gap-2">
            <Button disabled={!canIngest} loading={busy} onClick={() => run(() => api("/transactions", { method: "POST", json: JSON.parse(json) }))}>Submit</Button>
            <Button variant="secondary" onClick={() => setJson(JSON.stringify({ ...SAMPLE, transaction_id: "DEMO-" + Math.random().toString(36).slice(2, 10).toUpperCase(), timestamp: new Date().toISOString() }, null, 2))}>New ID</Button>
          </div>
          <p className="mt-2 text-[11px] text-slate-500">Never send real card numbers — values that look like a PAN are rejected. Use synthetic <code>tok_</code> tokens.</p>
        </Card>
        <Card title="CSV bulk upload">
          <p className="mb-3 text-xs text-slate-500">Columns: transaction_id, customer_id, account_id, amount, currency, timestamp, merchant, merchant_category, channel, device_id, ip_address, country, status, payment_token. Max 10 MB / 50k rows. A sample file is in <code>sample_data/</code>.</p>
          <input ref={fileRef} type="file" accept=".csv" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) run(() => upload("/transactions/upload", f)); e.target.value = ""; }} />
          <Button disabled={!canIngest} loading={busy} variant="secondary" onClick={() => fileRef.current?.click()}>Choose CSV…</Button>
        </Card>
        <Card title="Synthetic generator">
          <div className="space-y-3">
            <Field label="Transactions"><input type="number" className={inputCls} value={gen.count} min={1} max={5000} onChange={(e) => setGen({ ...gen, count: Number(e.target.value) })} /></Field>
            <Field label={`Fraud ratio ${(gen.fraud_ratio * 100).toFixed(0)}%`}><input type="range" min={0} max={0.5} step={0.01} className="w-full" value={gen.fraud_ratio} onChange={(e) => setGen({ ...gen, fraud_ratio: Number(e.target.value) })} /></Field>
            <div className="grid grid-cols-2 gap-1">
              {SCENARIOS.map((s) => <label key={s} className="flex items-center gap-1 text-xs"><input type="checkbox" checked={gen.scenarios.includes(s)} onChange={() => setGen({ ...gen, scenarios: gen.scenarios.includes(s) ? gen.scenarios.filter((x) => x !== s) : [...gen.scenarios, s] })} />{s}</label>)}
            </div>
            <Button disabled={!canIngest} loading={busy} className="w-full" onClick={() => run(() => api("/transactions/generate", { method: "POST", json: { count: gen.count, fraud_ratio: gen.fraud_ratio, scenarios: gen.scenarios.length ? gen.scenarios : null } }))}>Generate & ingest</Button>
            <p className="text-[11px] text-slate-500">All generated records are labelled synthetic.</p>
          </div>
        </Card>
      </div>
      {err && <ErrorBox error={err} />}
      {result && <Card title="Result"><pre className="max-h-64 overflow-auto text-xs">{JSON.stringify(result, null, 2)}</pre></Card>}
      <Card title="Dead-letter queue" actions={hasRole("admin") && dlq.data?.items?.length > 0 && <Button size="sm" variant="secondary" onClick={() => run(() => api("/replay", { method: "POST", json: { dead_letter_ids: dlq.data.items.map((d: any) => d.id) } }))}>Replay all</Button>}>
        <Async loading={dlq.loading} error={dlq.error} data={dlq.data} onRetry={dlq.reload}>
          {(d) => (
            <>
              <div className="mb-2 text-xs text-slate-500">{d.pending} pending. Replaying re-validates each event; fix bad fields via the API's <code>patch</code> option.</div>
              <Table rows={d.items} empty="No dead-lettered events" columns={[
                { key: "id", label: "#" },
                { key: "created_at", label: "When", render: (r) => fmtDate(r.created_at) },
                { key: "source", label: "Source" },
                { key: "attempts", label: "Attempts" },
                { key: "error", label: "Error", render: (r) => <span className="block max-w-md truncate text-xs text-rose-700" title={r.error}>{r.error}</span> },
                { key: "tx", label: "Transaction", render: (r) => <code className="text-xs">{r.payload.transaction_id || "—"}</code> },
              ]} />
            </>
          )}
        </Async>
      </Card>
    </div>
  );
}
