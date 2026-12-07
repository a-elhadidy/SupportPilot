import { AuthError } from "next-auth";
import { redirect } from "next/navigation";
import { signIn } from "@/auth";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";

const DEMO = [
  { label: "Customer: Alex Rivera", email: "alex@example.com", password: "customer123", to: "/" },
  { label: "Customer: Jordan Lee", email: "jordan@example.com", password: "customer123", to: "/" },
  { label: "Support agent (admin)", email: "admin@nilegear.example", password: "admin123", to: "/admin/inbox" },
];

async function login(formData: FormData) {
  "use server";
  const email = String(formData.get("email") ?? "");
  const to = email.endsWith("@nilegear.example") ? "/admin/inbox" : String(formData.get("to") || "/");
  try {
    await signIn("credentials", { email, password: formData.get("password"), redirectTo: to });
  } catch (err) {
    if (err instanceof AuthError) redirect("/login?error=1");
    throw err;
  }
}

export default async function LoginPage({ searchParams }: { searchParams: Promise<{ error?: string }> }) {
  const { error } = await searchParams;
  return (
    <main className="mx-auto grid max-w-md gap-4 px-4 py-12">
      <Card>
        <CardHeader>
          <CardTitle className="text-lg">Sign in</CardTitle>
          <CardDescription>Demo store: all data is fictional.</CardDescription>
        </CardHeader>
        <CardContent>
          <form action={login} className="grid gap-3">
            <Input name="email" type="email" placeholder="Email" required aria-label="Email" />
            <Input name="password" type="password" placeholder="Password" required aria-label="Password" />
            {error && <p className="text-sm text-destructive">Wrong email or password.</p>}
            <Button type="submit">Sign in</Button>
          </form>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>Demo accounts</CardTitle>
          <CardDescription>One click signs you in.</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-2">
          {DEMO.map((d) => (
            <form key={d.email} action={login}>
              <input type="hidden" name="email" value={d.email} />
              <input type="hidden" name="password" value={d.password} />
              <input type="hidden" name="to" value={d.to} />
              <Button variant="outline" className="w-full justify-between" type="submit">
                <span>{d.label}</span>
                <span className="text-xs text-muted-foreground">{d.email}</span>
              </Button>
            </form>
          ))}
        </CardContent>
      </Card>
    </main>
  );
}
