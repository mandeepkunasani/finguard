import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import { fmtDate } from "../lib/hooks";
import { Badge, Button, Card, Empty, ErrorBox, inputCls, PageHeader, Spinner, Table } from "../components/ui";
import { money, RiskBadge, SyntheticTag } from "../components/risk";

export default function SearchPage() {
  const [q, setQ] = useState("");
  const [res, setRes] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const run = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (q.trim().length < 2) return;
    setLoading(true); setErr(null);
    try { setRes(await api(`/search?q=${encodeURIComponent(q.trim())}`)); } catch (e: any) { setErr(e.message); } finally { setLoading(false); }
  };
  return (
    <div>
      <PageHeader title="Investigation search" subtitle="Find transactions by transaction ID, customer, account, merchant or flag reason." />
      <Card>
        <form onSubmit={run} className="flex gap-2">
          <input aria-label="Search query" className={inputCls} placeholder="e.g. SYN-C00042, GiftNow, SYN-T…" value={q} onChange={(e) => setQ(e.target.value)} />
          <Button type="submit">Search</Button>
        </form>
        <div className="mt-4">
          {loading && <Spinner />}
          {err && <ErrorBox error={err} />}
          {!loading && !res && <Empty title="Search across all scored transactions" hint="Uses OpenSearch full-text search when configured, otherwise a SQL fallback." />}
          {!loading && res && (
            <>
              <div className="mb-2 text-xs text-slate-500">{res.items.length} results · engine <Badge>{res.engine}</Badge></div>
              <Table rows={res.items} empty="No matches" columns={[
                { key: "transaction_id", label: "Transaction", render: (x) => <Link className="text-brand-700 hover:underline" to={`/transactions/${x.transaction_id}`}>{x.transaction_id.slice(0, 20)}…</Link> },
                { key: "customer_id", label: "Customer" },
                { key: "merchant", label: "Merchant" },
                { key: "amount", label: "Amount", render: (x) => money(x.amount, x.currency) },
                { key: "timestamp", label: "Time", render: (x) => fmtDate(x.timestamp) },
                { key: "risk", label: "Risk", render: (x) => <RiskBadge category={x.risk_category} score={x.risk_score} /> },
                { key: "syn", label: "Data", render: (x) => <SyntheticTag synthetic={x.is_synthetic} /> },
              ]} />
            </>
          )}
        </div>
      </Card>
    </div>
  );
}
