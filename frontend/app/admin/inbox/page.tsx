"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { AlertTriangle } from "lucide-react";
import { api, SentimentDot, STATUS_META, StatusBadge } from "@/components/admin/status";
import { Card } from "@/components/ui/card";
import { cn, timeAgo } from "@/lib/utils";

type Item = {
  id: string;
  status: string;
  intent: string | null;
  sentiment: string | null;
  customer: { id: number; name: string; email: string };
  last_message: string;
  last_role: string | null;
  message_count: number;
  pending_actions: number;
  assignee: string | null;
  updated_at: string;
};
type Inbox = { counts: Record<string, number>; items: Item[] };

export default function InboxPage() {
  const [filter, setFilter] = useState<string>("");
  const [data, setData] = useState<Inbox | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    const load = () =>
      api<Inbox>(`conversations${filter ? `?status=${filter}` : ""}`)
        .then((d) => alive && (setData(d), setError(null)))
        .catch((e) => alive && setError(String(e.message)));
    load();
    const t = setInterval(load, 4000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [filter]);

  const total = data ? Object.values(data.counts).reduce((a, b) => a + b, 0) : 0;
  const tabs = [["", "All", total], ...Object.entries(STATUS_META).map(([k, v]) => [k, v.label, data?.counts[k] ?? 0])] as [
    string,
    string,
    number,
  ][];

  return (
    <div>
      <div className="flex items-baseline justify-between">
        <h1 className="text-xl font-semibold">Inbox</h1>
        <span className="text-xs text-muted-foreground">Live · refreshes every 4s</span>
      </div>
      <div className="mt-4 flex flex-wrap gap-1.5" role="tablist">
        {tabs.map(([key, label, count]) => (
          <button
            key={key}
            role="tab"
            aria-selected={filter === key}
            onClick={() => setFilter(key)}
            className={cn(
              "rounded-full border px-3 py-1 text-xs",
              filter === key ? "border-primary bg-primary text-white" : "border-border bg-white hover:bg-muted",
            )}
          >
            {label} <span className="ml-1 opacity-70">{count}</span>
          </button>
        ))}
      </div>
      {error && <p className="mt-4 text-sm text-destructive">Could not load conversations: {error}</p>}
      <Card className="mt-4 divide-y divide-border">
        {data?.items.length === 0 && <p className="p-6 text-center text-sm text-muted-foreground">No conversations here yet.</p>}
        {data?.items.map((c) => (
          <Link key={c.id} href={`/admin/conversations/${c.id}`} className="flex items-start gap-3 p-3 hover:bg-muted/60" data-testid="inbox-row">
            <div className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-muted text-xs font-semibold">
              {c.customer.name.split(" ").map((p) => p[0]).join("")}
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-medium">{c.customer.name}</span>
                <SentimentDot sentiment={c.sentiment} />
                <StatusBadge status={c.status} />
                {c.intent && <span className="text-xs text-muted-foreground">{c.intent.replace("_", " ")}</span>}
                {c.pending_actions > 0 && (
                  <span className="flex items-center gap-1 text-xs font-medium text-amber-700">
                    <AlertTriangle className="h-3 w-3" /> {c.pending_actions} pending approval
                  </span>
                )}
                <span className="ml-auto text-xs text-muted-foreground">{timeAgo(c.updated_at)}</span>
              </div>
              <p className="mt-0.5 truncate text-sm text-muted-foreground">
                {c.last_role === "user" ? "Customer: " : c.last_role === "agent" ? "You: " : ""}
                {c.last_message}
              </p>
            </div>
          </Link>
        ))}
      </Card>
    </div>
  );
}
