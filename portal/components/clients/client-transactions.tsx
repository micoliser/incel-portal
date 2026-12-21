"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ListChecks, Loader2 } from "lucide-react";

import { formatWhen } from "@/components/clients/client-history";
import { RequestStatusBadge } from "@/components/service-requests/status-badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { fetchClientTransactions, formatMoney, type ClientKind } from "@/lib/api/clients";
import { SERVICES, type ServiceRequestSummary } from "@/lib/api/service-requests";
import { hasNextPage } from "@/lib/api/types";

/** The client's requests the viewer can see, newest first, each linking to its page. */
export function ClientTransactions({ id, kind }: { id: string; kind: ClientKind }) {
  const [rows, setRows] = useState<ServiceRequestSummary[]>([]);
  const [page, setPage] = useState(1);
  const [more, setMore] = useState(false);
  const [count, setCount] = useState(0);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    async function run() {
      setLoading(true);
      try {
        const data = await fetchClientTransactions(id, page, kind);
        if (cancelled) return;
        setRows((current) => (page === 1 ? data.results : [...current, ...data.results]));
        setMore(hasNextPage(data));
        setCount(data.count);
      } catch {
        // Secondary: the client itself still shows.
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void run();
    return () => {
      cancelled = true;
    };
  }, [id, kind, page]);

  return (
    <Card className="gap-0 rounded-xl border border-border bg-card p-5 shadow-xs">
      <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
        <ListChecks className="size-4 text-muted-foreground" aria-hidden="true" />
        Requests{count ? <span className="font-normal text-muted-foreground"> · {count.toLocaleString("en-GB")}</span> : null}
      </h2>
      {loading && rows.length === 0 ? (
        <div className="mt-4 space-y-3">
          <Skeleton className="h-10" />
          <Skeleton className="h-10" />
        </div>
      ) : rows.length === 0 ? (
        <p className="mt-4 text-sm text-muted-foreground">No requests you can see for this client.</p>
      ) : (
        <ul className="mt-3 divide-y divide-border">
          {rows.map((row) => (
            <li key={row.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2.5 text-sm">
              <Link href={`/service-requests/requests/${row.id}`} className="font-mono font-medium text-foreground hover:underline">
                {row.reference}
              </Link>
              <span className="text-muted-foreground">{SERVICES[row.service]?.label ?? row.service}</span>
              <span className="min-w-0 flex-1 truncate text-foreground">{row.title}</span>
              <span className="tabular-nums text-foreground">{formatMoney(row.selling_price)}</span>
              <RequestStatusBadge status={row.status} stage={row.approval_stage} />
              <span className="w-full text-xs text-muted-foreground sm:w-auto">{formatWhen(row.created_at)}</span>
            </li>
          ))}
        </ul>
      )}
      {more ? (
        <Button variant="ghost" size="sm" className="mt-3" disabled={loading} onClick={() => setPage((current) => current + 1)}>
          {loading ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
          Show older requests
        </Button>
      ) : null}
    </Card>
  );
}
