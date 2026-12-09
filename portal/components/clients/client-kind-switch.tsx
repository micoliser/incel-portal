"use client";

import Link from "next/link";

import type { ClientKind } from "@/lib/api/clients";
import { useMe } from "@/lib/use-me";
import { cn } from "@/lib/utils";

const KINDS: { kind: ClientKind; label: string; href: string }[] = [
  { kind: "credit", label: "Credit clients", href: "/service-requests/clients" },
  { kind: "cash", label: "Cash clients", href: "/service-requests/clients/cash" },
];

/** Switches between the credit and the cash client lists, for whoever sees both. */
export function ClientKindSwitch({ current }: { current: ClientKind }) {
  const me = useMe();
  if (!me?.can_view_clients || !me.can_view_cash_clients) return null;
  return (
    <nav aria-label="Kind of client" className="inline-flex rounded-lg border border-border bg-muted/60 p-0.5">
      {KINDS.map(({ kind, label, href }) => (
        <Link
          key={kind}
          href={href}
          aria-current={kind === current ? "page" : undefined}
          className={cn(
            "rounded-md px-3 py-1 text-xs font-medium transition-colors",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            kind === current
              ? "bg-background text-foreground shadow-xs"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {label}
        </Link>
      ))}
    </nav>
  );
}
