/**
 * Auth.js (NextAuth v5): credentials login against the FastAPI backend.
 * The backend's JWT is kept inside the encrypted Auth.js cookie and never sent to the
 * browser; server routes read it with getToken() and forward it as a Bearer header.
 */
import NextAuth, { type DefaultSession } from "next-auth";
import Credentials from "next-auth/providers/credentials";

export const API_URL = process.env.API_URL ?? "http://localhost:8000";

declare module "next-auth" {
  interface Session {
    user: { role: "customer" | "admin"; customerId: number | null } & DefaultSession["user"];
  }
  interface User {
    role?: "customer" | "admin";
    customerId?: number | null;
    accessToken?: string;
  }
}

export const { handlers, auth, signIn, signOut } = NextAuth({
  secret: process.env.AUTH_SECRET ?? "local-dev-auth-secret-0123456789abcdef0123456789",
  trustHost: true,
  session: { strategy: "jwt", maxAge: 60 * 60 * 12 },
  pages: { signIn: "/login" },
  providers: [
    Credentials({
      credentials: { email: { label: "Email" }, password: { label: "Password", type: "password" } },
      async authorize(credentials) {
        const res = await fetch(`${API_URL}/api/auth/login`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email: credentials?.email, password: credentials?.password }),
        });
        if (!res.ok) return null;
        const data = await res.json();
        return {
          id: String(data.user.id),
          name: data.user.name,
          email: data.user.email,
          role: data.user.role,
          customerId: data.user.customer_id,
          accessToken: data.access_token,
        };
      },
    }),
  ],
  callbacks: {
    jwt({ token, user }) {
      if (user) {
        token.role = user.role;
        token.customerId = user.customerId ?? null;
        token.accessToken = user.accessToken;
      }
      return token;
    },
    session({ session, token }) {
      session.user.role = (token.role as "customer" | "admin") ?? "customer";
      session.user.customerId = (token.customerId as number | null) ?? null;
      return session; // accessToken deliberately not exposed to the client
    },
    authorized({ auth, request }) {
      const path = request.nextUrl.pathname;
      if (path.startsWith("/admin")) return auth?.user?.role === "admin";
      if (path.startsWith("/orders")) return auth?.user?.role === "customer";
      return true;
    },
  },
});
