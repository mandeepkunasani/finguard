import { useEffect, useRef, useState } from "react";
import { tokens } from "./api";

export type LiveAlert = {
  id: number; risk_score: number; risk_category: string; transaction_id: string; customer_id: string;
  amount: number; currency: string; merchant: string; is_synthetic: boolean; reasons: string[]; created_at: string;
};

/** Subscribe to server-sent alert events. Reconnects with backoff. */
export function useLiveAlerts(max = 30) {
  const [alerts, setAlerts] = useState<LiveAlert[]>([]);
  const [connected, setConnected] = useState(false);
  const retry = useRef(0);

  useEffect(() => {
    let es: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let closed = false;
    const connect = () => {
      if (!tokens.access || closed) return;
      es = new EventSource(`/api/stream/alerts?token=${encodeURIComponent(tokens.access)}`);
      es.addEventListener("hello", () => { setConnected(true); retry.current = 0; });
      es.addEventListener("alert", (e) => {
        const a = JSON.parse((e as MessageEvent).data) as LiveAlert;
        setAlerts((prev) => [a, ...prev.filter((p) => p.id !== a.id)].slice(0, max));
      });
      es.onerror = () => {
        setConnected(false);
        es?.close();
        retry.current = Math.min(retry.current + 1, 6);
        timer = setTimeout(connect, 1000 * 2 ** retry.current);
      };
    };
    connect();
    return () => { closed = true; es?.close(); if (timer) clearTimeout(timer); };
  }, [max]);

  return { alerts, connected };
}
