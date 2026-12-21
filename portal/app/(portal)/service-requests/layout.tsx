"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Banknote, Briefcase, CalendarCheck2, ClipboardCheck, ClipboardList, Settings2, type LucideIcon } from "lucide-react";

import { fetchAwaitingCount } from "@/lib/api/service-requests";
import { useMe, type Me } from "@/lib/use-me";
import { cn } from "@/lib/utils";

type Waiting = { count: number; payments: number };
type Tab = { href: string; label: string | ((me: Me) => string); icon: LucideIcon; shown: (me: Me) => boolean; badge?: "count" | "payments" };

// Every part of the service request feature is a tab of this section; each
// person sees only the parts they take part in.
const TABS: Tab[] = [
  { href: "/service-requests/requests", label: "Requests", icon: ClipboardList, shown: (me) => Boolean(me.can_view_requests) },
  {
    href: "/service-requests/approvals",
    label: "Approvals",
    icon: ClipboardCheck,
    shown: (me) => Boolean(me.can_approve_requests),
    badge: "count",
  },
  {
    href: "/service-requests/payments",
    label: "Payments to confirm",
    icon: Banknote,
    shown: (me) => Boolean(me.can_confirm_payments),
    badge: "payments",
  },
  {
    href: "/service-requests/review",
    label: (me) => (me.reviewed_tab_only ? "Reviewed" : "Daily review"),
    icon: CalendarCheck2,
    shown: (me) => Boolean(me.can_see_review),
  },
  { href: "/service-requests/clients", label: "Clients", icon: Briefcase, shown: (me) => Boolean(me.can_view_clients || me.can_view_cash_clients) },
  { href: "/service-requests/setup", label: "Approval setup", icon: Settings2, shown: (me) => Boolean(me.can_set_up_requests) },
];

/**
 * Switches between the parts of Service Requests, in the same segmented style
 * as the portal's other view switchers (Users, Summary files). It only appears
 * when the person has more than one part: a single tab would just repeat the
 * page heading.
 */
function SectionNav({ pathname, tabs, me, awaiting }: { pathname: string; tabs: Tab[]; me: Me | null; awaiting: Waiting }) {
  if (!me || tabs.length < 2) return null;
  return (
    <nav aria-label="Service Requests" className="flex">
      <div className="inline-flex max-w-full items-center gap-1 overflow-x-auto rounded-lg border border-border bg-muted/60 p-1">
        {tabs.map(({ href, label, icon: Icon, badge }) => {
          const active = pathname === href || pathname.startsWith(`${href}/`);
          return (
            <Link
              key={href}
              href={href}
              aria-current={active ? "page" : undefined}
              className={cn(
                "inline-flex shrink-0 items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition-colors",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1 focus-visible:ring-offset-background",
                active
                  ? "bg-[#0d47a1] text-white shadow-xs hover:bg-[#0a3880]"
                  : "text-muted-foreground hover:bg-background/60 hover:text-foreground",
              )}
            >
              <Icon className="size-3.5" aria-hidden="true" />
              {typeof label === "string" ? label : label(me)}
              {badge && awaiting[badge] > 0 ? (
                <span
                  className={cn(
                    "ml-0.5 min-w-5 rounded-full px-1.5 py-px text-center text-[11px] tabular-nums leading-4",
                    active ? "bg-white/20 text-white" : "bg-[#0d47a1] text-white",
                  )}
                  aria-label={`${awaiting[badge]} waiting`}
                >
                  {awaiting[badge]}
                </span>
              ) : null}
            </Link>
          );
        })}
      </div>
    </nav>
  );
}

export default function ServiceRequestsLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const me = useMe();
  const [awaiting, setAwaiting] = useState<Waiting>({ count: 0, payments: 0 });
  const tabs = me ? TABS.filter((tab) => tab.shown(me)) : [];
  const decides = Boolean(me?.can_approve_requests || me?.can_confirm_payments);

  useEffect(() => {
    if (!decides) return;
    let cancelled = false;
    fetchAwaitingCount()
      .then((waiting) => !cancelled && setAwaiting(waiting))
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [decides, pathname]);

  return (
    <div className="space-y-5">
      <SectionNav pathname={pathname} tabs={tabs} me={me} awaiting={awaiting} />
      {children}
    </div>
  );
}
