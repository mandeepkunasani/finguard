import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useApi } from "../lib/hooks";
import { Async, Badge, Button, Card, ErrorBox, Field, inputCls, Modal, PageHeader } from "../components/ui";

export default function Rules() {
  const rules = useApi<any>("/rules");
  const cfg = useApi<any>("/scoring-config");
  const { hasRole } = useAuth();
  const isAdmin = hasRole("admin");
  const [edit, setEdit] = useState<any>(null);
  const [params, setParams] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [c, setC] = useState<any>(null);
  const [cfgMsg, setCfgMsg] = useState<string | null>(null);
  useEffect(() => { if (cfg.data) setC(cfg.data); }, [cfg.data]);

  const openEdit = (r: any) => { setEdit({ ...r }); setParams(JSON.stringify(r.params, null, 2)); setErr(null); };
  const save = async () => {
    try {
      const p = JSON.parse(params);
      await api(`/rules/${edit.id}`, { method: "PATCH", json: { name: edit.name, description: edit.description, weight: Number(edit.weight), enabled: edit.enabled, params: p } });
      setEdit(null); rules.reload(true);
    } catch (e: any) { setErr(e instanceof SyntaxError ? "Params must be valid JSON" : e.message); }
  };
  const toggle = async (r: any) => { await api(`/rules/${r.id}`, { method: "PATCH", json: { enabled: !r.enabled } }); rules.reload(true); };
  const saveCfg = async () => {
    setCfgMsg(null);
    try {
      const body = Object.fromEntries(["w_ml", "w_rules", "w_anomaly", "medium_threshold", "high_threshold", "critical_threshold"].map((k) => [k, Number(c[k])]));
      await api("/scoring-config", { method: "PUT", json: { ...body, alert_min_category: c.alert_min_category } });
      setCfgMsg("Saved. New transactions use the updated scoring.");
      cfg.reload(true);
    } catch (e: any) { setCfgMsg(e.message); }
  };

  return (
    <div className="space-y-4">
      <PageHeader title="Rules & risk scoring" subtitle="Transparent, configurable detection. Changes are audited." />
      <Card title="Scoring formula">
        {c && (
          <div className="space-y-4">
            <code className="block rounded bg-slate-50 p-2 text-xs">{c.formula}</code>
            <div className="grid gap-3 md:grid-cols-4">
              {[["w_ml", "ML weight"], ["w_rules", "Rules weight"], ["w_anomaly", "Anomaly weight"]].map(([k, l]) => (
                <Field key={k} label={l}><input aria-label={l} type="number" step="0.05" min={0} max={1} disabled={!isAdmin} className={inputCls} value={c[k]} onChange={(e) => setC({ ...c, [k]: e.target.value })} /></Field>
              ))}
              <Field label="Raise alert at"><select disabled={!isAdmin} className={inputCls} value={c.alert_min_category} onChange={(e) => setC({ ...c, alert_min_category: e.target.value })}>{["medium", "high", "critical"].map((x) => <option key={x}>{x}</option>)}</select></Field>
              {[["medium_threshold", "Medium ≥"], ["high_threshold", "High ≥"], ["critical_threshold", "Critical ≥"]].map(([k, l]) => (
                <Field key={k} label={l}><input aria-label={l} type="number" step="0.05" min={0} max={1} disabled={!isAdmin} className={inputCls} value={c[k]} onChange={(e) => setC({ ...c, [k]: e.target.value })} /></Field>
              ))}
            </div>
            {isAdmin && <div className="flex items-center gap-3"><Button onClick={saveCfg}>Save scoring</Button>{cfgMsg && <span className="text-xs text-slate-600">{cfgMsg}</span>}</div>}
          </div>
        )}
      </Card>
      <Card title="Detection rules">
        <Async loading={rules.loading} error={rules.error} data={rules.data} onRetry={rules.reload}>
          {(d) => (
            <div className="overflow-x-auto">
              <table className="min-w-full text-sm">
                <thead><tr className="border-b text-left text-xs uppercase text-slate-500"><th className="px-2 py-2">Code</th><th className="px-2 py-2">Rule</th><th className="px-2 py-2">Type</th><th className="px-2 py-2">Parameters</th><th className="px-2 py-2">Weight</th><th className="px-2 py-2">Enabled</th>{isAdmin && <th />}</tr></thead>
                <tbody>
                  {d.items.map((r: any) => (
                    <tr key={r.id} className="border-b border-slate-100 align-top">
                      <td className="px-2 py-2 font-mono text-xs">{r.code}</td>
                      <td className="px-2 py-2"><div className="font-medium">{r.name}</div><div className="text-xs text-slate-500">{r.description}</div></td>
                      <td className="px-2 py-2 text-xs">{r.rule_type}</td>
                      <td className="px-2 py-2"><code className="text-[11px]">{JSON.stringify(r.params)}</code></td>
                      <td className="px-2 py-2 tabular-nums">{r.weight}</td>
                      <td className="px-2 py-2">{isAdmin ? <button onClick={() => toggle(r)}><Badge tone={r.enabled ? "green" : "slate"}>{r.enabled ? "on" : "off"}</Badge></button> : <Badge tone={r.enabled ? "green" : "slate"}>{r.enabled ? "on" : "off"}</Badge>}</td>
                      {isAdmin && <td className="px-2 py-2"><Button size="sm" variant="secondary" onClick={() => openEdit(r)}>Edit</Button></td>}
                    </tr>
                  ))}
                </tbody>
              </table>
              {!isAdmin && <p className="mt-3 text-xs text-slate-500">Only administrators can change rules.</p>}
            </div>
          )}
        </Async>
      </Card>
      <Modal open={!!edit} onClose={() => setEdit(null)} title={`Edit ${edit?.code}`}>
        {edit && (
          <div className="space-y-3">
            <Field label="Name"><input className={inputCls} value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></Field>
            <Field label="Description"><input className={inputCls} value={edit.description} onChange={(e) => setEdit({ ...edit, description: e.target.value })} /></Field>
            <Field label="Weight (0–1)"><input type="number" step="0.05" className={inputCls} value={edit.weight} onChange={(e) => setEdit({ ...edit, weight: e.target.value })} /></Field>
            <Field label="Parameters (JSON)"><textarea className={inputCls + " font-mono text-xs"} rows={5} value={params} onChange={(e) => setParams(e.target.value)} /></Field>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={edit.enabled} onChange={(e) => setEdit({ ...edit, enabled: e.target.checked })} /> Enabled</label>
            {err && <ErrorBox error={err} />}
            <Button onClick={save} className="w-full">Save rule</Button>
          </div>
        )}
      </Modal>
    </div>
  );
}
