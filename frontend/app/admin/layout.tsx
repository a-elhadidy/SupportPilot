import Link from "next/link";
import { BarChart3, BookOpen, Inbox } from "lucide-react";

const NAV = [
  { href: "/admin/inbox", label: "Inbox", icon: Inbox },
  { href: "/admin/articles", label: "Help center", icon: BookOpen },
  { href: "/admin/analytics", label: "Analytics", icon: BarChart3 },
];

export default function AdminLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="mx-auto flex max-w-7xl gap-6 px-4 py-6">
      <aside className="hidden w-44 shrink-0 md:block">
        <p className="mb-2 px-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Support</p>
        <nav className="grid gap-1">
          {NAV.map(({ href, label, icon: Icon }) => (
            <Link key={href} href={href} className="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-muted">
              <Icon className="h-4 w-4 text-muted-foreground" /> {label}
            </Link>
          ))}
        </nav>
      </aside>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}
