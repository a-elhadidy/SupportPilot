import type { Metadata } from "next";
import Link from "next/link";
import { auth, signOut } from "@/auth";
import { Button } from "@/components/ui/button";
import "./globals.css";

export const metadata: Metadata = {
  title: "Nile Gear · SupportPilot demo",
  description: "Multi-agent customer support demo for a fictional sports store",
};

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const session = await auth();
  const user = session?.user;
  return (
    <html lang="en">
      <body className="min-h-screen">
        <header className="sticky top-0 z-30 border-b border-border bg-white/90 backdrop-blur">
          <div className="mx-auto flex h-14 max-w-6xl items-center gap-6 px-4">
            <Link href="/" className="flex items-center gap-2 font-semibold tracking-tight">
              <span className="grid h-7 w-7 place-items-center rounded-md bg-primary text-xs font-bold text-white">NG</span>
              Nile Gear
            </Link>
            <nav className="flex items-center gap-4 text-sm text-muted-foreground">
              <Link href="/" className="hover:text-foreground">Shop</Link>
              {user?.role === "customer" && <Link href="/orders" className="hover:text-foreground">My orders</Link>}
              {user?.role === "admin" && (
                <>
                  <Link href="/admin/inbox" className="hover:text-foreground">Inbox</Link>
                  <Link href="/admin/articles" className="hover:text-foreground">Help center</Link>
                  <Link href="/admin/analytics" className="hover:text-foreground">Analytics</Link>
                </>
              )}
            </nav>
            <div className="ml-auto flex items-center gap-3 text-sm">
              {user ? (
                <>
                  <span className="hidden text-muted-foreground sm:inline">
                    {user.name} {user.role === "admin" && <span className="text-xs">(support)</span>}
                  </span>
                  <form
                    action={async () => {
                      "use server";
                      await signOut({ redirectTo: "/" });
                    }}
                  >
                    <Button variant="outline" size="sm" type="submit">Sign out</Button>
                  </form>
                </>
              ) : (
                <Button asChild size="sm"><Link href="/login">Sign in</Link></Button>
              )}
            </div>
          </div>
        </header>
        {children}
      </body>
    </html>
  );
}
