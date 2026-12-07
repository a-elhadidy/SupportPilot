import { auth } from "@/auth";
import ChatWidget from "@/components/chat-widget";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { backendGet } from "@/lib/backend";
import { money } from "@/lib/utils";

type Order = {
  order_id: number;
  status: string;
  total: number;
  refunded_amount: number;
  created_at: string;
  delivered_at: string | null;
  items: { product: string; qty: number; price: number }[];
  shipment: { carrier: string; tracking_no: string; status: string; tracking_url: string; eta: string | null } | null;
};

const STATUS_VARIANT: Record<string, BadgeVariant> = {
  processing: "blue",
  shipped: "amber",
  delivered: "green",
  cancelled: "default",
  refunded: "purple",
  partially_refunded: "purple",
};

export const dynamic = "force-dynamic";

export default async function OrdersPage() {
  const session = await auth();
  const orders = await backendGet<Order[]>("/api/orders");
  return (
    <main className="mx-auto max-w-5xl px-4 py-8">
      <h1 className="text-2xl font-semibold">My orders</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        {orders.length} orders · ask the support assistant about any of them.
      </p>
      <div className="mt-6 grid gap-3">
        {orders.map((o) => (
          <Card key={o.order_id} className="p-4" data-testid={`order-${o.order_id}`}>
            <div className="flex flex-wrap items-center gap-3">
              <span className="font-mono text-sm font-semibold">#{o.order_id}</span>
              <Badge variant={STATUS_VARIANT[o.status] ?? "default"}>{o.status.replace("_", " ")}</Badge>
              <span className="text-xs text-muted-foreground">placed {o.created_at}</span>
              {o.delivered_at && <span className="text-xs text-muted-foreground">· delivered {o.delivered_at}</span>}
              <span className="ml-auto text-sm font-semibold">{money(o.total)}</span>
            </div>
            <ul className="mt-2 text-sm text-muted-foreground">
              {o.items.map((i) => (
                <li key={i.product}>
                  {i.qty} × {i.product} <span className="text-xs">({money(i.price)})</span>
                </li>
              ))}
            </ul>
            <div className="mt-2 flex flex-wrap gap-4 text-xs text-muted-foreground">
              {o.shipment && (
                <span>
                  {o.shipment.carrier} · {o.shipment.status.replaceAll("_", " ")} ·{" "}
                  <a className="text-primary underline" href={o.shipment.tracking_url} target="_blank" rel="noreferrer">
                    {o.shipment.tracking_no}
                  </a>
                  {o.shipment.eta && ` · ETA ${o.shipment.eta}`}
                </span>
              )}
              {o.refunded_amount > 0 && <span className="text-violet-700">Refunded {money(o.refunded_amount)}</span>}
            </div>
          </Card>
        ))}
      </div>
      <ChatWidget signedIn name={session?.user?.name ?? null} isAdmin={false} />
    </main>
  );
}
