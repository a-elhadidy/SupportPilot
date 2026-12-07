"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Loader2, MessageCircle, RotateCcw, Send, ThumbsDown, ThumbsUp, UserRound, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

type Citation = { n: number; article_id: number; title: string; heading: string };
type ChatMessage = {
  key: string;
  id?: number;
  role: "user" | "assistant" | "agent" | "system" | "notice";
  content: string;
  citations?: Citation[];
  streaming?: boolean;
};
type ServerMessage = { id: number; role: ChatMessage["role"]; content: string; citations?: Citation[] };

const STORAGE_KEY = "supportpilot.conversation";
const LIVE_STATUSES = ["waiting_approval", "handed_off", "human"];

const STATUS_BANNER: Record<string, string> = {
  waiting_approval: "Waiting for a team member to approve your request. You'll see the answer here.",
  handed_off: "A member of our support team will join this chat shortly.",
  human: "You're chatting with a member of our support team.",
};

function toUi(m: ServerMessage): ChatMessage {
  return { key: `s${m.id}`, id: m.id, role: m.role, content: m.content, citations: m.citations };
}

async function* readSse(res: Response): AsyncGenerator<Record<string, unknown>> {
  const reader = res.body!.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      const data = chunk
        .split("\n")
        .filter((l) => l.startsWith("data: "))
        .map((l) => l.slice(6))
        .join("\n");
      if (data) yield JSON.parse(data);
    }
  }
}

export default function ChatWidget({
  signedIn,
  name,
  isAdmin,
}: {
  signedIn: boolean;
  name: string | null;
  isAdmin: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [status, setStatus] = useState<string>("ai");
  const [step, setStep] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [input, setInput] = useState("");
  const [rated, setRated] = useState<Record<number, number>>({});
  const scroller = useRef<HTMLDivElement>(null);

  const loadHistory = useCallback(async (id: string) => {
    const res = await fetch(`/api/backend/chat/${id}`, { cache: "no-store" });
    if (res.status === 404) {
      localStorage.removeItem(STORAGE_KEY);
      setConversationId(null);
      return;
    }
    if (!res.ok) return;
    const data = await res.json();
    setStatus(data.status);
    setMessages((prev) => {
      const next = (data.messages as ServerMessage[]).map(toUi);
      const same = prev.length === next.length && prev.every((m, i) => m.content === next[i].content);
      return same ? prev : next;
    });
  }, []);

  useEffect(() => {
    if (!signedIn) return;
    const id = localStorage.getItem(STORAGE_KEY);
    if (id) {
      setConversationId(id);
      loadHistory(id);
    }
  }, [signedIn, loadHistory]);

  // Pick up approval decisions and human replies while someone else owns the next step.
  useEffect(() => {
    if (!conversationId || !LIVE_STATUSES.includes(status) || busy) return;
    const t = setInterval(() => loadHistory(conversationId), 3000);
    return () => clearInterval(t);
  }, [conversationId, status, busy, loadHistory]);

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }, [messages, step, open]);

  async function send(text: string) {
    const msg = text.trim();
    if (!msg || busy) return;
    setInput("");
    setBusy(true);
    setStep("Reading your message");
    const streamKey = `a${Date.now()}`;
    setMessages((m) => [...m, { key: `u${Date.now()}`, role: "user", content: msg }]);
    try {
      const res = await fetch("/api/backend/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: msg, conversation_id: conversationId }),
      });
      if (!res.ok || !res.body) {
        const detail = res.status === 429 ? "You're sending messages too quickly. Please wait a moment." :
          res.status === 413 ? "That message is too long." : "Sorry, something went wrong. Please try again.";
        setMessages((m) => [...m, { key: streamKey, role: "notice", content: detail }]);
        return;
      }
      for await (const e of readSse(res)) {
        switch (e.type) {
          case "conversation":
            setConversationId(e.id as string);
            localStorage.setItem(STORAGE_KEY, e.id as string);
            break;
          case "step":
            setStep(e.label as string);
            break;
          case "token":
            setStep(null);
            setMessages((m) => {
              const last = m[m.length - 1];
              if (last?.key === streamKey) {
                return [...m.slice(0, -1), { ...last, content: last.content + (e.text as string) }];
              }
              return [...m, { key: streamKey, role: "assistant", content: e.text as string, streaming: true }];
            });
            break;
          case "message":
            setStatus(e.status as string);
            setMessages((m) => {
              const final: ChatMessage = {
                key: streamKey,
                id: e.id as number,
                role: "assistant",
                content: e.content as string,
                citations: e.citations as Citation[],
              };
              return m[m.length - 1]?.key === streamKey ? [...m.slice(0, -1), final] : [...m, final];
            });
            break;
          case "notice":
            setStatus(e.status as string);
            setMessages((m) => [...m, { key: streamKey, role: "notice", content: e.text as string }]);
            break;
          case "error":
            setMessages((m) => [...m, { key: streamKey, role: "notice", content: e.message as string }]);
            break;
        }
      }
    } catch {
      setMessages((m) => [...m, { key: streamKey, role: "notice", content: "Connection lost. Please try again." }]);
    } finally {
      setBusy(false);
      setStep(null);
    }
  }

  async function rate(id: number, rating: number) {
    if (!conversationId) return;
    setRated((r) => ({ ...r, [id]: rating }));
    await fetch("/api/backend/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ conversation_id: conversationId, message_id: id, rating }),
    });
  }

  function newChat() {
    localStorage.removeItem(STORAGE_KEY);
    setConversationId(null);
    setMessages([]);
    setStatus("ai");
  }

  return (
    <>
      <button
        onClick={() => setOpen((o) => !o)}
        aria-label={open ? "Close support chat" : "Open support chat"}
        className="fixed bottom-5 right-5 z-40 grid h-14 w-14 place-items-center rounded-full bg-primary text-white shadow-lg transition hover:scale-105"
      >
        {open ? <X className="h-6 w-6" /> : <MessageCircle className="h-6 w-6" />}
      </button>
      {open && (
        <div
          role="dialog"
          aria-label="Nile Gear support chat"
          className="fixed bottom-24 right-5 z-40 flex h-[min(620px,calc(100vh-8rem))] w-[min(400px,calc(100vw-2.5rem))] flex-col overflow-hidden rounded-xl border border-border bg-white shadow-2xl"
        >
          <div className="flex items-center gap-2 border-b border-border bg-primary px-4 py-3 text-white">
            <div className="grid h-8 w-8 place-items-center rounded-full bg-white/20 text-xs font-bold">NG</div>
            <div className="flex-1">
              <p className="text-sm font-semibold leading-tight">Nile Gear Support</p>
              <p className="text-xs text-white/80">AI assistant · a person can step in anytime</p>
            </div>
            {signedIn && (
              <button onClick={newChat} className="rounded p-1 hover:bg-white/15" aria-label="Start a new chat" title="New chat">
                <RotateCcw className="h-4 w-4" />
              </button>
            )}
          </div>

          {!signedIn ? (
            <div className="grid flex-1 place-items-center p-6 text-center text-sm text-muted-foreground">
              {isAdmin ? (
                <p>You&apos;re signed in as support staff. Open the <Link className="text-primary underline" href="/admin/inbox">inbox</Link> to handle conversations.</p>
              ) : (
                <div className="grid gap-3">
                  <p>Sign in to chat with support about your orders.</p>
                  <Button asChild><Link href="/login">Sign in</Link></Button>
                </div>
              )}
            </div>
          ) : (
            <>
              <div ref={scroller} className="flex-1 space-y-3 overflow-y-auto bg-slate-50 p-3" data-testid="chat-messages">
                {messages.length === 0 && (
                  <div className="rounded-lg bg-white p-3 text-sm text-muted-foreground shadow-sm">
                    Hi {name?.split(" ")[0] ?? "there"}! I can track orders, explain our policies, and help with returns,
                    refunds and cancellations. What can I do for you?
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {["Where is my order #1042?", "Return policy for shoes?", "Refund order #1077, it arrived broken"].map((s) => (
                        <button key={s} onClick={() => send(s)} className="rounded-full border border-border bg-white px-2.5 py-1 text-xs text-foreground hover:bg-muted">
                          {s}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                {messages.map((m) => (
                  <MessageBubble key={m.key} m={m} rated={m.id ? rated[m.id] : undefined} onRate={rate} />
                ))}
                {step && (
                  <div className="flex items-center gap-2 text-xs text-muted-foreground" data-testid="chat-step">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" /> {step}…
                  </div>
                )}
              </div>
              {STATUS_BANNER[status] && (
                <div className="border-t border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900" data-testid="chat-status">
                  {STATUS_BANNER[status]}
                </div>
              )}
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  send(input);
                }}
                className="flex gap-2 border-t border-border p-2"
              >
                <input
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  maxLength={2000}
                  placeholder="Type your message…"
                  aria-label="Message"
                  className="flex-1 rounded-md border border-border px-3 text-sm focus:outline-none focus:ring-2 focus:ring-ring"
                />
                <Button type="submit" size="icon" disabled={busy || !input.trim()} aria-label="Send">
                  {busy ? <Loader2 className="animate-spin" /> : <Send />}
                </Button>
              </form>
            </>
          )}
        </div>
      )}
    </>
  );
}

function MessageBubble({ m, rated, onRate }: { m: ChatMessage; rated?: number; onRate: (id: number, r: number) => void }) {
  if (m.role === "system" || m.role === "notice") {
    return <p className="px-4 text-center text-xs text-muted-foreground">{m.content}</p>;
  }
  const mine = m.role === "user";
  return (
    <div className={cn("flex flex-col", mine ? "items-end" : "items-start")} data-role={m.role}>
      {m.role === "agent" && (
        <span className="mb-0.5 flex items-center gap-1 text-[11px] font-medium text-violet-700">
          <UserRound className="h-3 w-3" /> Support team
        </span>
      )}
      <div
        className={cn(
          "prose-chat max-w-[85%] rounded-2xl px-3 py-2 text-sm shadow-sm",
          mine ? "rounded-br-sm bg-primary text-white [&_a]:text-white" : "rounded-bl-sm bg-white",
          m.role === "agent" && "border border-violet-200 bg-violet-50",
        )}
      >
        <ReactMarkdown remarkPlugins={[remarkGfm]} components={{ a: (p) => <a {...p} target="_blank" rel="noreferrer" /> }}>
          {m.content}
        </ReactMarkdown>
      </div>
      {!!m.citations?.length && (
        <div className="mt-1 flex max-w-[85%] flex-wrap gap-1">
          {m.citations.map((c) => (
            <span key={c.n} className="rounded border border-border bg-white px-1.5 py-0.5 text-[11px] text-muted-foreground" title={c.heading}>
              [{c.n}] {c.title}
            </span>
          ))}
        </div>
      )}
      {m.role === "assistant" && m.id && (
        <div className="mt-1 flex gap-1 text-muted-foreground">
          <button aria-label="Helpful" onClick={() => onRate(m.id!, 1)} className={cn("rounded p-0.5 hover:text-foreground", rated === 1 && "text-emerald-600")}>
            <ThumbsUp className="h-3.5 w-3.5" />
          </button>
          <button aria-label="Not helpful" onClick={() => onRate(m.id!, 0)} className={cn("rounded p-0.5 hover:text-foreground", rated === 0 && "text-red-600")}>
            <ThumbsDown className="h-3.5 w-3.5" />
          </button>
        </div>
      )}
    </div>
  );
}
