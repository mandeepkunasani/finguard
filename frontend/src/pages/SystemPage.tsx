import { useApi } from "../lib/hooks";
import { Async, Badge, Card, PageHeader, statusTone } from "../components/ui";

export default function SystemPage() {
  const { data, loading, error, reload } = useApi<any>("/system/health", 5000);
  return (
    <div>
      <PageHeader title="System health" subtitle="Service status, Kafka consumer health and lag. Prometheus metrics are exposed at /metrics; Grafana runs on port 3001." />
      <Async loading={loading} error={error} data={data} onRetry={reload}>
        {(h) => (
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {(["database", "redis", "opensearch", "mlflow"] as const).map((k) => (
              <Card key={k} title={k} actions={<Badge tone={statusTone(h[k].status)}>{h[k].status.replace("_", " ")}</Badge>}>
                <pre className="text-xs text-slate-600">{JSON.stringify(h[k], null, 2)}</pre>
              </Card>
            ))}
            <Card title="Kafka scoring worker" actions={<Badge tone={statusTone(h.kafka_worker.status)}>{h.kafka_worker.status}</Badge>}>
              <dl className="space-y-1 text-sm">
                <div className="flex justify-between"><dt className="text-slate-500">Mode</dt><dd>{h.kafka_worker.mode}</dd></div>
                {h.kafka_worker.lag !== undefined && <div className="flex justify-between"><dt className="text-slate-500">Consumer lag</dt><dd className="tabular-nums">{h.kafka_worker.lag ?? "n/a"}</dd></div>}
                {h.kafka_worker.processed !== undefined && <div className="flex justify-between"><dt className="text-slate-500">Processed / dup / DLQ</dt><dd className="tabular-nums">{h.kafka_worker.processed} / {h.kafka_worker.duplicate} / {h.kafka_worker.dead_letter}</dd></div>}
                {h.kafka_worker.heartbeat_age_s !== undefined && <div className="flex justify-between"><dt className="text-slate-500">Heartbeat age</dt><dd>{h.kafka_worker.heartbeat_age_s}s</dd></div>}
                {h.kafka_worker.detail && <p className="text-xs text-slate-500">{h.kafka_worker.detail}</p>}
              </dl>
            </Card>
            <Card title="Live streams">
              <div className="text-sm">Connected alert clients: <b>{h.live_clients}</b></div>
              <div className="mt-1 text-sm">Simulator: <Badge tone={h.simulator.running ? "blue" : "slate"}>{h.simulator.running ? "running" : "stopped"}</Badge> → {h.simulator.target}</div>
            </Card>
          </div>
        )}
      </Async>
    </div>
  );
}
