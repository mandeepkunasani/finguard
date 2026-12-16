import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { fmtDate, useApi } from "../lib/hooks";
import { Async, Badge, Card, inputCls, PageHeader, Table, statusTone } from "../components/ui";

const STATUSES = ["", "new", "investigating", "escalated", "resolved", "false_positive"];

export default function Cases() {
  const [status, setStatus] = useState("");
  const [mine, setMine] = useState(false);
  const params = new URLSearchParams();
  if (status) params.set("status", status);
  if (mine) params.set("assigned_to_me", "true");
  const { data, loading, error, reload } = useApi<any[]>(`/cases?${params}`);
  const nav = useNavigate();
  const counts = (data || []).reduce((m: any, c) => ({ ...m, [c.status]: (m[c.status] || 0) + 1 }), {});
  return (
    <div>
      <PageHeader title="Cases" subtitle="Investigations opened from alerts. Closing a case requires an analyst's documented decision." />
      <div className="mb-4 flex flex-wrap gap-2">
        {STATUSES.slice(1).map((s) => <Badge key={s} tone={statusTone(s)}>{s.replace("_", " ")}: {counts[s] || 0}</Badge>)}
      </div>
      <Card actions={
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Assigned to me</label>
          <select aria-label="Status filter" className={inputCls + " w-44"} value={status} onChange={(e) => setStatus(e.target.value)}>{STATUSES.map((s) => <option key={s} value={s}>{s || "All statuses"}</option>)}</select>
        </div>
      } title="All cases">
        <Async loading={loading} error={error} data={data} onRetry={reload}>
          {(rows) => (
            <Table rows={rows} onRowClick={(r) => nav(`/cases/${r.id}`)} empty="No cases yet — create one from the alert queue" columns={[
              { key: "id", label: "#" },
              { key: "title", label: "Title", render: (r) => <span className="font-medium text-slate-800">{r.title}</span> },
              { key: "status", label: "Status", render: (r) => <Badge tone={statusTone(r.status)}>{r.status.replace("_", " ")}</Badge> },
              { key: "priority", label: "Priority", render: (r) => <Badge tone={r.priority === "critical" || r.priority === "high" ? "red" : "slate"}>{r.priority}</Badge> },
              { key: "alert_count", label: "Alerts" },
              { key: "assigned_name", label: "Assignee" },
              { key: "resolution", label: "Resolution", render: (r) => r.resolution?.replace("_", " ") || "—" },
              { key: "updated_at", label: "Updated", render: (r) => fmtDate(r.updated_at) },
            ]} />
          )}
        </Async>
      </Card>
    </div>
  );
}
