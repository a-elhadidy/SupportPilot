"use client";

import Link from "next/link";
import { use, useCallback, useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  ArrowLeft, Bot, Check, CircleDot, Hand, Loader2, ShieldCheck, Trash2, UserRound, Wrench, X,
} from "lucide-react";
import { api, SentimentDot, StatusBadge } from "@/components/admin/status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/input";
import { cn, money, parseUtc } from "@/lib/utils";

type Msg = {
  id: number; role: string; content: string; tokens: number; cost_usd: number; latency_ms: number;
  meta: Record<string, unknown>; created_at: string;
};
type Action = {
  id: number; type: string; status: string; order_id: number; requires_approval: boolean;
  payload: { amount?: number; reason?: string; new_address?: string; eligibility?: Record<string, unknown>; order_status?: string };
  decided_by: string | null; note: string | null; created_at: string;
};
type Ev = { id: number; kind: string; name: string; payload: Record<string, unknown>; created_at: string };
type Detail = {
  id: string; status: string; intent: string | null; sentiment: string | null; summary: string | null;
  assignee: string | null; customer: { id: number; name: string; email: string };
  messages: Msg[]; actions: Action[]; events: Ev[];
  tickets: { id: number; summary: string; priority: string; status: string }[];
  memories: { id: number; fact: string; source: string }[];
  feedback: { rating: number; message_id: number | null }[];
  cost_usd: number;
  state: Record<string, unknown>;
};

export default function ConversationPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [d, setD] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reply, setReply] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(() => api<Detail>(`conversations/${id}`).then(setD).catch((e) => setError(e.message)), [id]);
  useEffect(() => {
    load();
    const t = setInterval(load, 4000);
    return () => clearInterval(t);
  }, [load]);

  async function run(label: string, fn: () => Promise<unknown>) {
    setBusy(label);
    setError(null);
    try {
      await fn();
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  if (!d) return <p className="text-sm text-muted-foreground">{error ?? "Loading…"}</p>;
  const pending = d.actions.filter((a) => a.status === "pending");
  const ratings = Object.fromEntries(d.feedback.filter((f) => f.message_id).map((f) => [f.message_id, f.rating]));

  return (
    <div className="grid gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <Link href="/admin/inbox" className="rounded p-1 hover:bg-muted" aria-label="Back to inbox">
          <ArrowLeft className="h-4 w-4" />
        </Link>
        <h1 className="text-xl font-semibold">{d.customer.name}</h1>
        <span className="text-sm text-muted-foreground">{d.customer.email}</span>
        <StatusBadge status={d.status} />
        <SentimentDot sentiment={d.sentiment} />
        {d.intent && <Badge variant="outline">{d.intent.replace("_", " ")}</Badge>}
        <span className="ml-auto text-xs text-muted-foreground">LLM cost {money(d.cost_usd)}</span>
      </div>
      {error && <p className="text-sm text-destructive">{error}</p>}

      <div className="grid gap-4 lg:grid-cols-[1fr_360px]">
        {/* Transcript */}
        <Card className="flex min-h-[520px] flex-col">
          <CardHeader className="flex-row items-center justify-between border-b border-border pb-3">
            <CardTitle>Transcript</CardTitle>
            <div className="flex gap-2">
              {d.status !== "human" && d.status !== "resolved" && (
                <Button size="sm" variant="outline" disabled={!!busy} onClick={() => run("takeover", () => api(`conversations/${id}/takeover`, { method: "POST" }))}>
                  <Hand /> Take over
                </Button>
              )}
              {(d.status === "human" || d.status === "handed_off") && (
                <Button size="sm" variant="ghost" disabled={!!busy} onClick={() => run("release", () => api(`conversations/${id}/status`, { method: "POST", body: JSON.stringify({ status: "ai" }) }))}>
                  <Bot /> Hand back to AI
                </Button>
              )}
              {d.status !== "resolved" && (
                <Button size="sm" variant="ghost" disabled={!!busy} onClick={() => run("resolve", () => api(`conversations/${id}/status`, { method: "POST", body: JSON.stringify({ status: "resolved" }) }))}>
                  <Check /> Resolve
                </Button>
              )}
            </div>
          </CardHeader>
          <div className="flex-1 space-y-3 overflow-y-auto bg-slate-50 p-4" data-testid="admin-transcript">
            {d.messages.map((m) =>
              m.role === "system" ? (
                <p key={m.id} className="text-center text-xs text-muted-foreground">{m.content}</p>
              ) : (
                <div key={m.id} className={cn("flex flex-col", m.role === "user" ? "items-start" : "items-end")}>
                  <span className="mb-0.5 flex items-center gap-1 text-[11px] text-muted-foreground">
                    {m.role === "user" ? <UserRound className="h-3 w-3" /> : m.role === "agent" ? <Hand className="h-3 w-3" /> : <Bot className="h-3 w-3" />}
                    {m.role === "user" ? d.customer.name : m.role === "agent" ? String(m.meta?.author ?? "Agent") : "AI assistant"}
                    {" · "}
                    {parseUtc(m.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
                    {m.role === "assistant" && m.latency_ms > 0 && ` · ${m.latency_ms} ms · ${m.tokens} tok`}
                    {ratings[m.id] === 1 && " · 👍"}
                    {ratings[m.id] === 0 && " · 👎"}
                  </span>
                  <div
                    className={cn(
                      "prose-chat max-w-[85%] rounded-xl px-3 py-2 text-sm shadow-sm",
                      m.role === "user" ? "bg-white" : m.role === "agent" ? "border border-violet-200 bg-violet-50" : "bg-teal-50",
                    )}
                  >
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>{m.content}</ReactMarkdown>
                  </div>
                </div>
              ),
            )}
          </div>
          <form
            className="flex gap-2 border-t border-border p-3"
            onSubmit={(e) => {
              e.preventDefault();
              if (!reply.trim()) return;
              run("reply", () => api(`conversations/${id}/reply`, { method: "POST", body: JSON.stringify({ message: reply }) })).then(() => setReply(""));
            }}
          >
            <Textarea
              value={reply}
              onChange={(e) => setReply(e.target.value)}
              placeholder={d.status === "human" ? "Reply to the customer…" : "Replying takes over the conversation from the AI…"}
              className="min-h-10 flex-1"
              aria-label="Reply"
            />
            <Button type="submit" disabled={!!busy || !reply.trim()}>Send</Button>
          </form>
        </Card>

        {/* Side panel */}
        <div className="grid content-start gap-4">
          {pending.map((a) => (
            <Card key={a.id} className="border-amber-300 bg-amber-50/60" data-testid="pending-action">
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <ShieldCheck className="h-4 w-4 text-amber-700" /> Approval needed
                </CardTitle>
                <CardDescription>
                  {a.type === "refund" ? "Refund" : a.type === "cancel_order" ? "Cancellation" : "Address change"} on order #{a.order_id}
                </CardDescription>
              </CardHeader>
              <CardContent className="grid gap-2 text-sm">
                {a.payload.amount != null && <p className="text-2xl font-semibold">{money(a.payload.amount)}</p>}
                {a.payload.reason && <p className="text-muted-foreground">“{a.payload.reason}”</p>}
                {a.payload.eligibility && (
                  <div className="rounded-md border border-border bg-white p-2 text-xs">
                    <p className="font-medium">
                      Policy check: {a.payload.eligibility.eligible ? "✅ eligible" : "❌ not eligible"}
                    </p>
                    <p className="text-muted-foreground">{String(a.payload.eligibility.reason)}</p>
                    <p className="text-muted-foreground">
                      Max refundable {money(Number(a.payload.eligibility.max_amount))} · auto-approval limit{" "}
                      {money(Number(a.payload.eligibility.requires_approval_over))}
                    </p>
                  </div>
                )}
                {a.payload.order_status && <p className="text-xs text-muted-foreground">Order status when requested: {a.payload.order_status}</p>}
                <Textarea value={note} onChange={(e) => setNote(e.target.value)} placeholder="Note to the customer (optional, shown on reject)" className="min-h-14 bg-white" aria-label="Decision note" />
                <div className="flex gap-2">
                  <Button
                    variant="success"
                    className="flex-1"
                    disabled={!!busy}
                    onClick={() => run("approve", () => api(`actions/${a.id}/decision`, { method: "POST", body: JSON.stringify({ decision: "approve", note: note || null }) })).then(() => setNote(""))}
                  >
                    {busy === "approve" ? <Loader2 className="animate-spin" /> : <Check />} Approve
                  </Button>
                  <Button
                    variant="destructive"
                    className="flex-1"
                    disabled={!!busy}
                    onClick={() => run("reject", () => api(`actions/${a.id}/decision`, { method: "POST", body: JSON.stringify({ decision: "reject", note: note || null }) })).then(() => setNote(""))}
                  >
                    {busy === "reject" ? <Loader2 className="animate-spin" /> : <X />} Reject
                  </Button>
                </div>
              </CardContent>
            </Card>
          ))}

          {d.summary && (
            <Card>
              <CardHeader><CardTitle>AI handoff summary</CardTitle></CardHeader>
              <CardContent><pre className="whitespace-pre-wrap font-sans text-sm text-muted-foreground">{d.summary}</pre></CardContent>
            </Card>
          )}

          <Card>
            <CardHeader><CardTitle>Agent state</CardTitle></CardHeader>
            <CardContent className="grid gap-1 text-xs">
              <Row k="Intent" v={String(d.state.intent ?? "–")} />
              <Row k="Confidence" v={d.state.confidence != null ? Number(d.state.confidence).toFixed(2) : "–"} />
              <Row k="Sentiment" v={String(d.state.sentiment ?? "–")} />
              <Row k="Approval" v={String(d.state.approval_status ?? "–")} />
              <Row k="Waiting at" v={(d.state.next as string[] | undefined)?.join(", ") || "–"} />
              {d.state.handoff_reason ? <Row k="Handoff reason" v={String(d.state.handoff_reason)} /> : null}
              {Array.isArray(d.state.flags) && d.state.flags.length > 0 && <Row k="Flags" v={(d.state.flags as string[]).join(", ")} />}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Tool calls & steps</CardTitle>
              <CardDescription>{d.events.length} events</CardDescription>
            </CardHeader>
            <CardContent>
              <ol className="relative grid max-h-96 gap-2 overflow-y-auto border-l border-border pl-4 text-xs" data-testid="timeline">
                {d.events.filter((e) => e.name !== "load_context" && e.name !== "responder").map((e) => (
                  <li key={e.id} className="relative">
                    <span className="absolute -left-[21px] top-0.5 grid h-3 w-3 place-items-center rounded-full bg-white">
                      {e.kind === "tool" ? <Wrench className="h-3 w-3 text-teal-700" /> : <CircleDot className="h-3 w-3 text-slate-400" />}
                    </span>
                    <span className="font-medium">{e.name}</span>{" "}
                    <EventDetail e={e} />
                  </li>
                ))}
              </ol>
            </CardContent>
          </Card>

          {d.actions.filter((a) => a.status !== "pending").length > 0 && (
            <Card>
              <CardHeader><CardTitle>Actions</CardTitle></CardHeader>
              <CardContent className="grid gap-1 text-xs">
                {d.actions.filter((a) => a.status !== "pending").map((a) => (
                  <p key={a.id}>
                    #{a.id} {a.type} order #{a.order_id} {a.payload.amount != null && money(a.payload.amount)} ·{" "}
                    <b>{a.status}</b> by {a.decided_by}
                  </p>
                ))}
              </CardContent>
            </Card>
          )}

          <Card>
            <CardHeader>
              <CardTitle>Customer memory</CardTitle>
              <CardDescription>Loaded at the start of every chat</CardDescription>
            </CardHeader>
            <CardContent className="grid gap-1.5 text-sm">
              {d.memories.length === 0 && <p className="text-xs text-muted-foreground">Nothing remembered.</p>}
              {d.memories.map((m) => (
                <div key={m.id} className="flex items-center gap-2">
                  <span className="flex-1">{m.fact}</span>
                  <Badge variant="outline">{m.source}</Badge>
                  <button
                    aria-label={`Delete memory: ${m.fact}`}
                    className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-destructive"
                    onClick={() => run("mem", () => api(`customers/${d.customer.id}/memories/${m.id}`, { method: "DELETE" }))}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}

function Row({ k, v }: { k: string; v: string }) {
  return (
    <div className="flex gap-2">
      <span className="w-24 shrink-0 text-muted-foreground">{k}</span>
      <span className="break-words">{v}</span>
    </div>
  );
}

function EventDetail({ e }: { e: Ev }) {
  const p = e.payload;
  if (e.kind === "tool") {
    const args = p.args ? JSON.stringify(p.args) : "";
    return (
      <span className="text-muted-foreground">
        <code>{args}</code> {p.ok === false ? <span className="text-red-600">→ {String(p.error)}</span> : p.ticket_id ? `→ ticket #${p.ticket_id}` : "→ ok"}
      </span>
    );
  }
  if (e.name === "router") {
    return (
      <span className="text-muted-foreground">
        {String(p.intent)} ({Number(p.confidence).toFixed(2)}), {String(p.sentiment)} → {String(p.next)}
      </span>
    );
  }
  if (e.name === "critic") {
    const issues = (p.issues as string[]) ?? [];
    return (
      <span className={issues.length ? "text-amber-700" : "text-muted-foreground"}>
        {String(p.verdict)}{issues.length ? `: ${issues.join("; ")}` : ""}
      </span>
    );
  }
  if (e.kind === "approval") return <span className="text-muted-foreground">{p.approved ? "approved" : "rejected"} by {String(p.by)}</span>;
  return <span className="text-muted-foreground">{String(p.label ?? "")}</span>;
}
