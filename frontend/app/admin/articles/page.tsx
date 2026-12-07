"use client";

import { useCallback, useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Eye, Loader2, Pencil, Plus, Save } from "lucide-react";
import { api } from "@/components/admin/status";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Textarea } from "@/components/ui/input";
import { cn, timeAgo } from "@/lib/utils";

type Summary = { id: number; title: string; category: string; index_status: string; chunks: number; updated_at: string };
type Article = Summary & { body: string };

const INDEX_VARIANT: Record<string, BadgeVariant> = { indexed: "green", queued: "amber", indexing: "blue", failed: "red" };
const EMPTY = { id: undefined as number | undefined, title: "", category: "general", body: "## Section\nWrite the policy here." };

export default function ArticlesPage() {
  const [list, setList] = useState<Summary[]>([]);
  const [draft, setDraft] = useState(EMPTY);
  const [preview, setPreview] = useState(false);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const refresh = useCallback(() => api<Summary[]>("articles").then(setList), []);
  useEffect(() => {
    refresh();
  }, [refresh]);
  // Poll while any article is being (re)indexed.
  useEffect(() => {
    if (!list.some((a) => a.index_status === "queued" || a.index_status === "indexing")) return;
    const t = setInterval(refresh, 1500);
    return () => clearInterval(t);
  }, [list, refresh]);

  async function open(id: number) {
    const a = await api<Article>(`articles/${id}`);
    setDraft({ id: a.id, title: a.title, category: a.category, body: a.body });
    setPreview(false);
    setMessage(null);
  }

  async function save() {
    setSaving(true);
    setMessage(null);
    try {
      const a = await api<Article & { job: string }>("articles", { method: "POST", body: JSON.stringify(draft) });
      setDraft({ id: a.id, title: a.title, category: a.category, body: a.body });
      setMessage(`Saved. Re-index job: ${a.job}.`);
      await refresh();
    } catch (e) {
      setMessage(`Save failed: ${(e as Error).message}`);
    } finally {
      setSaving(false);
    }
  }

  const categories = [...new Set(list.map((a) => a.category))];
  const current = list.find((a) => a.id === draft.id);

  return (
    <div>
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">Help center</h1>
        <Button size="sm" variant="outline" onClick={() => (setDraft(EMPTY), setPreview(false), setMessage(null))}>
          <Plus /> New article
        </Button>
      </div>
      <p className="mt-1 text-sm text-muted-foreground">
        Articles are split by <code>##</code> heading, embedded and indexed for hybrid search. Saving re-indexes in the background.
      </p>
      <div className="mt-4 grid gap-4 lg:grid-cols-[300px_1fr]">
        <Card className="max-h-[70vh] overflow-y-auto p-2">
          {categories.map((cat) => (
            <div key={cat} className="mb-2">
              <p className="px-2 py-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">{cat}</p>
              {list.filter((a) => a.category === cat).map((a) => (
                <button
                  key={a.id}
                  onClick={() => open(a.id)}
                  className={cn("flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-muted", draft.id === a.id && "bg-muted")}
                >
                  <span className="flex-1 truncate">{a.title}</span>
                  <Badge variant={INDEX_VARIANT[a.index_status] ?? "default"}>{a.index_status}</Badge>
                </button>
              ))}
            </div>
          ))}
        </Card>
        <Card className="grid gap-3 p-4">
          <div className="grid gap-3 sm:grid-cols-[1fr_180px]">
            <Input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} placeholder="Title" aria-label="Title" />
            <Input value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value })} placeholder="Category" aria-label="Category" />
          </div>
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <button onClick={() => setPreview(false)} className={cn("flex items-center gap-1 rounded px-2 py-1", !preview && "bg-muted text-foreground")}>
              <Pencil className="h-3 w-3" /> Markdown
            </button>
            <button onClick={() => setPreview(true)} className={cn("flex items-center gap-1 rounded px-2 py-1", preview && "bg-muted text-foreground")}>
              <Eye className="h-3 w-3" /> Preview
            </button>
            {current && (
              <span className="ml-auto">
                {current.chunks} chunks · updated {timeAgo(current.updated_at)} ·{" "}
                <Badge variant={INDEX_VARIANT[current.index_status] ?? "default"}>{current.index_status}</Badge>
              </span>
            )}
          </div>
          {preview ? (
            <div className="prose-article min-h-[420px] rounded-md border border-border p-4 text-sm">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{draft.body}</ReactMarkdown>
            </div>
          ) : (
            <Textarea
              value={draft.body}
              onChange={(e) => setDraft({ ...draft, body: e.target.value })}
              className="min-h-[420px] font-mono text-xs"
              aria-label="Article body (Markdown)"
            />
          )}
          <div className="flex items-center gap-3">
            <Button onClick={save} disabled={saving || draft.title.length < 3 || draft.body.length < 10}>
              {saving ? <Loader2 className="animate-spin" /> : <Save />} {draft.id ? "Save & re-index" : "Create & index"}
            </Button>
            {message && <span className="text-sm text-muted-foreground">{message}</span>}
          </div>
        </Card>
      </div>
    </div>
  );
}
