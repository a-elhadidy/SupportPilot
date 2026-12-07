import "server-only";

import { getToken } from "next-auth/jwt";
import { cookies, headers } from "next/headers";
import { API_URL } from "@/auth";

const SECRET = process.env.AUTH_SECRET ?? "local-dev-auth-secret-0123456789abcdef0123456789";

/** The FastAPI token stored inside the Auth.js session cookie (server-side only). */
export async function backendToken(): Promise<string | null> {
  const h = await headers();
  const c = await cookies();
  const secure = c.has("__Secure-authjs.session-token");
  const token = await getToken({
    req: { headers: Object.fromEntries(h.entries()) },
    secret: SECRET,
    secureCookie: secure,
  });
  return (token?.accessToken as string | undefined) ?? null;
}

/** Fetch JSON from the backend as the logged-in user (for server components). */
export async function backendGet<T>(path: string): Promise<T> {
  const token = await backendToken();
  const res = await fetch(`${API_URL}${path}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`Backend ${path} failed: ${res.status}`);
  return res.json() as Promise<T>;
}
