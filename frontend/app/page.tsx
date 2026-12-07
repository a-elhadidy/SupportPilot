import Link from "next/link";
import { auth } from "@/auth";
import ChatWidget from "@/components/chat-widget";
import { Button } from "@/components/ui/button";
import { money } from "@/lib/utils";

const PRODUCTS = [
  { name: "Velocity Road Running Shoe", category: "Footwear", price: 119.99, tone: "from-teal-200 to-teal-400" },
  { name: "TrailBlaze GTX Trail Shoe", category: "Footwear", price: 149.99, tone: "from-emerald-200 to-lime-300" },
  { name: "Nile Gear Pro Tennis Racket", category: "Equipment", price: 189.0, tone: "from-amber-200 to-orange-300" },
  { name: "StormShell Rain Jacket", category: "Apparel", price: 159.0, tone: "from-sky-200 to-indigo-300" },
  { name: "Hydration Vest 5L", category: "Accessories", price: 89.99, tone: "from-rose-200 to-pink-300" },
  { name: "GPS Sports Watch", category: "Accessories", price: 249.0, tone: "from-slate-200 to-slate-400" },
  { name: "Adjustable Dumbbells 24kg", category: "Equipment", price: 299.0, tone: "from-stone-200 to-stone-400" },
  { name: "Trail 29er Mountain Bike", category: "Bikes", price: 1249.0, tone: "from-lime-200 to-green-400" },
];

export default async function Home() {
  const session = await auth();
  const role = session?.user?.role;
  return (
    <main>
      <section className="border-b border-border bg-gradient-to-br from-teal-50 to-amber-50">
        <div className="mx-auto grid max-w-6xl gap-6 px-4 py-14 md:grid-cols-2 md:items-center">
          <div>
            <p className="text-sm font-medium text-primary">Winter sale · free standard shipping over $75</p>
            <h1 className="mt-2 text-4xl font-semibold tracking-tight">Gear up for every season.</h1>
            <p className="mt-3 max-w-md text-muted-foreground">
              Running, tennis, cycling and training gear. Questions about an order? Our support assistant can track
              parcels, explain policies and start refunds, and a person steps in when it matters.
            </p>
            <div className="mt-5 flex gap-3">
              {role === "customer" ? (
                <Button asChild><Link href="/orders">View my orders</Link></Button>
              ) : role === "admin" ? (
                <Button asChild><Link href="/admin/inbox">Open support inbox</Link></Button>
              ) : (
                <Button asChild><Link href="/login">Sign in to try the assistant</Link></Button>
              )}
            </div>
          </div>
          <div className="rounded-xl border border-border bg-white p-4 text-sm shadow-sm">
            <p className="font-medium">Try asking the assistant</p>
            <ul className="mt-2 grid gap-1.5 text-muted-foreground">
              <li>“Where is my order #1042?”</li>
              <li>“What&apos;s your return policy for shoes?”</li>
              <li>“Refund my order #1077, the racket arrived broken.”</li>
              <li>“Cancel order #1101”</li>
              <li>“I want to talk to a person”</li>
            </ul>
          </div>
        </div>
      </section>
      <section className="mx-auto max-w-6xl px-4 py-10">
        <h2 className="mb-4 text-lg font-semibold">Popular right now</h2>
        <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
          {PRODUCTS.map((p) => (
            <div key={p.name} className="overflow-hidden rounded-lg border border-border bg-white">
              <div className={`h-32 bg-gradient-to-br ${p.tone}`} />
              <div className="p-3">
                <p className="text-xs text-muted-foreground">{p.category}</p>
                <p className="text-sm font-medium leading-tight">{p.name}</p>
                <p className="mt-1 text-sm font-semibold">{money(p.price)}</p>
              </div>
            </div>
          ))}
        </div>
      </section>
      <ChatWidget signedIn={role === "customer"} name={session?.user?.name ?? null} isAdmin={role === "admin"} />
    </main>
  );
}
