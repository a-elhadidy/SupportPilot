import { Badge, type BadgeVariant } from "@/components/ui/badge";

export const STATUS_META: Record<string, { label: string; variant: BadgeVariant }> = {
  ai: { label: "AI handling", variant: "blue" },
  waiting_approval: { label: "Waiting approval", variant: "amber" },
  handed_off: { label: "Handed off", variant: "red" },
  human: { label: "Human", variant: "purple" },
  resolved: { label: "Resolved", variant: "green" },
};

export function StatusBadge({ status }: { status: string }) {
  const m = STATUS_META[status] ?? { label: status, variant: "default" as BadgeVariant };
  return <Badge variant={m.variant}>{m.label}</Badge>;
}

export function SentimentDot({ sentiment }: { sentiment?: string | null }) {
  if (!sentiment) return null;
  const color = { angry: "bg-red-500", negative: "bg-amber-500", neutral: "bg-slate-300", positive: "bg-emerald-500" }[
    sentiment
  ];
  return <span title={`Sentiment: ${sentiment}`} className={`inline-block h-2 w-2 rounded-full ${color ?? "bg-slate-300"}`} />;
}

export async function api<T = unknown>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api/backend/${path}`, {
    cache: "no-store",
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {}
    throw new Error(String(detail));
  }
  return res.json() as Promise<T>;
}
