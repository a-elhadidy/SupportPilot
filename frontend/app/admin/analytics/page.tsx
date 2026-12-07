"use client";

import { useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "@/components/admin/status";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/utils";

type Point = {
  date: string;
  conversations: number;
  resolution_rate: number | null;
  handoff_rate: number | null;
  avg_cost: number | null;
  avg_latency_ms: number | null;
  csat: number | null;
};
type Analytics = {
  window_days: number;
  totals: {
    conversations: number;
    messages: number;
    automated_resolution_rate: number | null;
    handoff_rate: number | null;
    avg_cost_per_conversation: number | null;
    avg_tokens_per_conversation: number | null;
    avg_latency_ms: number | null;
    csat: number | null;
    feedback_count: number;
    pending_approvals: number;
  };
  intents: Record<string, number>;
  statuses: Record<string, number>;
  actions: Record<string, number>;
  series: Point[];
};

// Chart roles (reference data-viz palette, light mode). One series per chart, so one hue.
const SERIES = "#257de0";
const GRID = "#e2e8f0";
const AXIS_TEXT = "#64748b";

const pct = (v: number | null | undefined) => (v == null ? "–" : `${(v * 100).toFixed(0)}%`);
const usd = (v: number | null | undefined) => (v == null ? "–" : v < 0.01 && v > 0 ? `$${v.toFixed(4)}` : `$${v.toFixed(3)}`);
const ms = (v: number | null | undefined) => (v == null ? "–" : v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`);
const shortDate = (d: string) => new Date(d + "T00:00:00Z").toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });

const METRICS: { key: keyof Point; title: string; fmt: (v: number | null) => string; domain?: [number, number] }[] = [
  { key: "resolution_rate", title: "Automated resolution rate", fmt: pct, domain: [0, 1] },
  { key: "handoff_rate", title: "Handoff rate", fmt: pct, domain: [0, 1] },
  { key: "csat", title: "CSAT (thumbs up share)", fmt: pct, domain: [0, 1] },
  { key: "avg_cost", title: "Avg LLM cost per conversation", fmt: usd },
  { key: "avg_latency_ms", title: "Avg reply latency", fmt: ms },
];

export default function AnalyticsPage() {
  const [days, setDays] = useState(14);
  const [data, setData] = useState<Analytics | null>(null);
  const [table, setTable] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Analytics>(`analytics?days=${days}`).then(setData).catch((e) => setError(e.message));
  }, [days]);

  if (!data) return <p className="text-sm text-muted-foreground">{error ?? "Loading…"}</p>;
  const t = data.totals;
  const intents = Object.entries(data.intents)
    .map(([intent, count]) => ({ intent: intent.replace("_", " "), count }))
    .sort((a, b) => b.count - a.count);

  return (
    <div className="grid gap-4">
      {/* Filters in one row above the charts */}
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="mr-auto text-xl font-semibold">Analytics</h1>
        {[7, 14, 30].map((d) => (
          <button
            key={d}
            onClick={() => setDays(d)}
            aria-pressed={days === d}
            className={cn("rounded-full border px-3 py-1 text-xs", days === d ? "border-primary bg-primary text-white" : "border-border bg-white hover:bg-muted")}
          >
            Last {d} days
          </button>
        ))}
        <button onClick={() => setTable((v) => !v)} className="rounded-full border border-border bg-white px-3 py-1 text-xs hover:bg-muted">
          {table ? "Show charts" : "Show table"}
        </button>
      </div>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Stat label="Conversations" value={String(t.conversations)} sub={`${t.messages} messages`} />
        <Stat label="Automated resolution" value={pct(t.automated_resolution_rate)} sub="no human ticket" />
        <Stat label="Handoff rate" value={pct(t.handoff_rate)} sub="sent to a person" />
        <Stat label="Avg cost / conversation" value={usd(t.avg_cost_per_conversation)} sub={`${t.avg_tokens_per_conversation ?? "–"} tokens`} />
        <Stat label="Avg latency" value={ms(t.avg_latency_ms)} sub="per AI reply" />
        <Stat label="CSAT" value={pct(t.csat)} sub={`${t.feedback_count} ratings · ${t.pending_approvals} pending approvals`} />
      </div>

      {table ? (
        <Card className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-muted-foreground">
              <tr>
                <th className="p-2">Date</th>
                <th className="p-2 text-right">Conversations</th>
                {METRICS.map((m) => <th key={m.key} className="p-2 text-right">{m.title}</th>)}
              </tr>
            </thead>
            <tbody>
              {data.series.map((p) => (
                <tr key={p.date} className="border-t border-border">
                  <td className="p-2">{shortDate(p.date)}</td>
                  <td className="p-2 text-right tabular-nums">{p.conversations}</td>
                  {METRICS.map((m) => <td key={m.key} className="p-2 text-right tabular-nums">{m.fmt(p[m.key] as number | null)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      ) : (
        <>
          <div className="grid gap-3 lg:grid-cols-2">
            <ChartCard title="Conversations per day" description={`${t.conversations} in the last ${days} days`}>
              <BarChart data={data.series} margin={{ top: 8, right: 8, left: -16, bottom: 0 }}>
                <CartesianGrid vertical={false} stroke={GRID} />
                <XAxis dataKey="date" tickFormatter={shortDate} tick={{ fontSize: 11, fill: AXIS_TEXT }} tickLine={false} axisLine={{ stroke: GRID }} minTickGap={16} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: AXIS_TEXT }} tickLine={false} axisLine={false} />
                <Tooltip cursor={{ fill: "#f1f5f9" }} labelFormatter={(d) => shortDate(String(d))} formatter={(v) => [String(v), "Conversations"]} />
                <Bar dataKey="conversations" fill={SERIES} radius={[4, 4, 0, 0]} maxBarSize={28} />
              </BarChart>
            </ChartCard>
            <ChartCard title="Conversations by intent" description="Router classification of the latest turn">
              <BarChart data={intents} layout="vertical" margin={{ top: 4, right: 16, left: 24, bottom: 0 }}>
                <CartesianGrid horizontal={false} stroke={GRID} />
                <XAxis type="number" allowDecimals={false} tick={{ fontSize: 11, fill: AXIS_TEXT }} tickLine={false} axisLine={false} />
                <YAxis type="category" dataKey="intent" tick={{ fontSize: 11, fill: AXIS_TEXT }} tickLine={false} axisLine={false} width={90} />
                <Tooltip cursor={{ fill: "#f1f5f9" }} formatter={(v) => [String(v), "Conversations"]} />
                <Bar dataKey="count" fill={SERIES} radius={[0, 4, 4, 0]} maxBarSize={18} />
              </BarChart>
            </ChartCard>
          </div>
          {/* Small multiples: each measure on its own axis, never a dual-axis chart. */}
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {METRICS.map((m) => (
              <ChartCard key={m.key} title={m.title} description="Daily" small>
                <LineChart data={data.series} margin={{ top: 8, right: 12, left: -8, bottom: 0 }}>
                  <CartesianGrid vertical={false} stroke={GRID} />
                  <XAxis dataKey="date" tickFormatter={shortDate} tick={{ fontSize: 10, fill: AXIS_TEXT }} tickLine={false} axisLine={{ stroke: GRID }} minTickGap={24} />
                  <YAxis domain={m.domain ?? [0, "auto"]} tickFormatter={(v) => m.fmt(v)} tick={{ fontSize: 10, fill: AXIS_TEXT }} tickLine={false} axisLine={false} width={52} />
                  <Tooltip cursor={{ stroke: AXIS_TEXT, strokeDasharray: "3 3" }} labelFormatter={(d) => shortDate(String(d))} formatter={(v) => [m.fmt(v as number), m.title]} />
                  <Line type="monotone" dataKey={m.key} stroke={SERIES} strokeWidth={2} connectNulls dot={{ r: 4, fill: SERIES, stroke: "#fff", strokeWidth: 2 }} activeDot={{ r: 5 }} isAnimationActive={false} />
                </LineChart>
              </ChartCard>
            ))}
          </div>
        </>
      )}
      <p className="text-xs text-muted-foreground">
        Automated resolution = conversations closed without a human ticket. Cost is the LLM spend recorded per reply
        (zero when the backend runs the offline model). CSAT = share of thumbs-up ratings.
      </p>
    </div>
  );
}

function Stat({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <Card className="p-3">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
      <p className="text-[11px] text-muted-foreground">{sub}</p>
    </Card>
  );
}

function ChartCard({ title, description, children, small }: { title: string; description: string; children: React.ReactElement; small?: boolean }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent className={small ? "h-44" : "h-60"}>
        <ResponsiveContainer width="100%" height="100%">{children}</ResponsiveContainer>
      </CardContent>
    </Card>
  );
}
