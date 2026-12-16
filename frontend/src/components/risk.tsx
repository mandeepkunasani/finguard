import { Badge } from "./ui";

export const RISK_COLORS: Record<string, string> = { low: "#10b981", medium: "#f59e0b", high: "#f97316", critical: "#e11d48" };

export function RiskBadge({ category, score }: { category?: string | null; score?: number | null }) {
  const tone = category === "critical" || category === "high" ? "red" : category === "medium" ? "amber" : "green";
  return (
    <Badge tone={tone as any}>
      {category || "unscored"}
      {score !== undefined && score !== null && <span className="ml-1 tabular-nums opacity-70">{score.toFixed(2)}</span>}
    </Badge>
  );
}

export function ScoreBar({ value, label }: { value: number | null | undefined; label: string }) {
  const v = value ?? 0;
  const color = v >= 0.8 ? "bg-rose-500" : v >= 0.6 ? "bg-orange-500" : v >= 0.35 ? "bg-amber-400" : "bg-emerald-500";
  return (
    <div>
      <div className="mb-1 flex justify-between text-xs"><span className="text-slate-600">{label}</span><span className="tabular-nums font-medium">{value === null || value === undefined ? "n/a" : v.toFixed(3)}</span></div>
      <div className="h-2 rounded-full bg-slate-100"><div className={`h-2 rounded-full ${color}`} style={{ width: `${Math.min(v, 1) * 100}%` }} /></div>
    </div>
  );
}

export function SyntheticTag({ synthetic }: { synthetic?: boolean }) {
  return synthetic ? <Badge tone="violet">synthetic</Badge> : <Badge tone="blue">real</Badge>;
}

export function money(n: number, cur = "") {
  return `${n.toLocaleString(undefined, { maximumFractionDigits: 2, minimumFractionDigits: 2 })}${cur ? " " + cur : ""}`;
}
