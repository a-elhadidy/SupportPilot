/**
 * Same-origin proxy to the FastAPI backend: /api/backend/<path> -> API_URL/api/<path>.
 * Adds the user's backend token from the Auth.js cookie and streams responses through
 * unchanged, so Server-Sent Events from POST /api/chat reach the browser token by token.
 */
import { NextRequest } from "next/server";
import { API_URL } from "@/auth";
import { backendToken } from "@/lib/backend";

export const dynamic = "force-dynamic";

async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  const token = await backendToken();
  if (!token) return Response.json({ detail: "Not signed in" }, { status: 401 });
  const url = `${API_URL}/api/${path.map(encodeURIComponent).join("/")}${req.nextUrl.search}`;
  const init: RequestInit & { duplex?: string } = {
    method: req.method,
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": req.headers.get("content-type") ?? "application/json",
      "X-Forwarded-For": req.headers.get("x-forwarded-for") ?? "",
    },
    cache: "no-store",
  };
  if (!["GET", "HEAD"].includes(req.method)) init.body = await req.text();
  const res = await fetch(url, init);
  const headers = new Headers({ "Content-Type": res.headers.get("content-type") ?? "application/json" });
  if (res.headers.get("content-type")?.startsWith("text/event-stream")) {
    headers.set("Cache-Control", "no-cache, no-transform");
    headers.set("X-Accel-Buffering", "no");
  }
  return new Response(res.body, { status: res.status, headers });
}

export { proxy as GET, proxy as POST, proxy as DELETE, proxy as PUT };
